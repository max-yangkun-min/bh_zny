"""On-demand connectivity probe for resources.

驱动无关、零新依赖：config 里有 http(s) url 就用 httpx 打一发；否则从 url/uri/
host 等字段拆出 host:port 用 stdlib TCP 连一下。只回答「连得上吗」，不验账号、
不查询——账号级验证交给 agent 在 sandbox 里实跑。

ponytail: reachability only. 想要 per-driver 账号校验（如 MySQL 握手）再按
driver 加，别为了它把 pymysql 等驱动拖进 BH。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any
from urllib.parse import urlsplit

import httpx


# host:port 可能藏在这些 key 里。顺序=优先级。url/baseurl/endpoint 是 http 的；
# uri(mongo)/namenode_url(hdfs)/hosts(es)/namesrv_addr(rocketmq) 是各类带 scheme
# 或 host:port 列表的连接串——都交给 _host_port_from 拆。
_URL_KEYS = (
    "url", "baseurl", "base_url", "endpoint", "server_url", "api_base",
    "uri", "namenode_url", "hosts", "namesrv_addr", "brokers", "bootstrap_servers",
)
_HOST_KEYS = ("host", "hostname", "server", "address")
_TIMEOUT = 8.0  # 单次探活总时长硬上限（秒）


def _first(config: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for k in keys:
        v = config.get(k)
        if v not in (None, ""):
            return v
    return None


def _host_port_from(value: Any) -> tuple[str, int | None]:
    """从 'host:port' / 'scheme://host:port' / 'h1:p,h2:p' 拆出第一个 (host, port)。"""
    first = str(value).split(",")[0].strip()
    if "://" in first:
        u = urlsplit(first)
        return (u.hostname or ""), u.port
    # 裸 host:port（排除 IPv6 字面量 [::1]:port，少见，先不处理）
    if ":" in first and not first.startswith("["):
        host, _, port = first.rpartition(":")
        try:
            return host, int(port)
        except ValueError:
            return first, None
    return first, None


def _ms(start: float) -> float:
    return round((time.monotonic() - start) * 1000, 1)


# 文件/本地路径类资源：没有网络端点，"测试连接"无意义——回 skip 中性态而非红叉。
_NO_NET_DRIVERS = {"local"}

# 驱动 / scheme 缺省端口：连接串只给了主机没给端口时按这个补，再 TCP 探，
# 省得用户漏填端口就报「未解析出地址」。
_DEFAULT_PORTS = {
    "mysql": 3306, "postgresql": 5432, "redis": 6379, "mongodb": 27017,
    "clickhouse": 9000, "doris": 9030, "hive": 10000, "elasticsearch": 9200,
    "ftp": 21, "imap": 993, "pop3": 995, "kafka": 9092, "rabbitmq": 5672,
    "rocketmq": 9876, "hdfs": 8020,
    # 连接串带 scheme 但没端口时的兜底
    "http": 80, "https": 443, "redis": 6379, "mongodb+srv": 27017,
}


def _default_port(driver: str | None, scheme: str | None) -> int | None:
    for k in (driver, scheme):
        if k and k in _DEFAULT_PORTS:
            return _DEFAULT_PORTS[k]
    return None


async def probe(config: dict[str, Any], driver: str | None = None) -> dict[str, Any]:
    """Return ``{ok, level, message, latency_ms}``. Never raises。

    driver 用于：① 本地/文件路径类直接 skip；② 连接串缺端口时按驱动补默认端口。
    """
    if driver in _NO_NET_DRIVERS:
        return {"ok": None, "level": "skip", "message": "本地/文件路径资源，无需测试连通性", "latency_ms": 0.0}

    url = _first(config, _URL_KEYS)
    if isinstance(url, str) and url.startswith(("http://", "https://")):
        # 带上配置里的请求头和方法：需鉴权/仅 POST 的端点（如流式工具）才不会误报黄牌
        headers = config.get("headers")
        headers = (
            {str(k): str(v) for k, v in headers.items()} if isinstance(headers, dict) else None
        )
        method = str(config.get("method") or "GET").upper()
        return await _probe_http(url, method=method if method in ("GET", "POST") else "GET", headers=headers)

    # 显式 host(+port)；缺端口按驱动补默认端口。
    host = _first(config, _HOST_KEYS)
    port = config.get("port")
    if host and port in (None, ""):
        port = _default_port(driver, None)
    if host and port not in (None, ""):
        try:
            return await _probe_tcp(str(host), int(port))
        except (TypeError, ValueError):
            return {"ok": False, "level": "fail", "message": f"非法 port: {port!r}", "latency_ms": 0.0}

    # 从连接串（mongo:// / host:port / 列表）拆 host[:port]；缺端口按 driver/scheme 补。
    if url is not None:
        h, p = _host_port_from(url)
        if h and p is None:
            scheme = urlsplit(str(url).split(",")[0].strip()).scheme or None
            p = _default_port(driver, scheme)
        if h and p:
            return await _probe_tcp(h, int(p))

    # 连 host:port 都拆不出来：配置里压根没填可连接地址。明确提示用户补 URL，
    # 而不是含糊的「连不上」——这是「没 parse 出 URL」的主入口。
    return {
        "ok": False,
        "level": "fail",
        "message": "未解析出可连接地址：请检查 url（需 http(s)://）或 host+port 配置",
        "latency_ms": 0.0,
    }


async def _probe_http(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    start = time.monotonic()
    try:
        # verify=True：坏证书=连不上（与 agent/真实客户端一致，不谎报正常）。
        # 不跟随重定向：避免放大成多跳请求、也少触发目标副作用。total wait_for
        # 兜底——httpx 的分阶段 timeout 不是总时长上限。
        async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as c:
            # 只读响应头不读 body：流式端点（SSE）body 永不结束，普通端点也够判断状态码
            async def _head_only() -> httpx.Response:
                async with c.stream(method, url, headers=headers) as r:
                    return r

            r = await asyncio.wait_for(_head_only(), timeout=_TIMEOUT)
        if r.status_code < 400:
            return {"ok": True, "level": "ok", "message": f"HTTP {r.status_code}", "latency_ms": _ms(start)}
        # 4xx/5xx：服务有回应但回了异常码——「可达但异常」。多半是 URL 没填对（打到
        # 网关/反代）或服务本身故障，所以不报绿、也不算彻底连不上，给 warn 提示查 URL。
        return {
            "ok": False,
            "level": "warn",
            "message": f"HTTP {r.status_code} · 可达但服务异常，请检查 URL 是否正确",
            "latency_ms": _ms(start),
        }
    except Exception as e:  # noqa: BLE001 — 连接层失败统一回 fail
        return {"ok": False, "level": "fail", "message": str(e) or type(e).__name__, "latency_ms": _ms(start)}


async def _probe_tcp(host: str, port: int) -> dict[str, Any]:
    start = time.monotonic()
    writer = None
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=_TIMEOUT)
        return {"ok": True, "level": "ok", "message": f"{host}:{port} 可达", "latency_ms": _ms(start)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "level": "fail", "message": str(e) or type(e).__name__, "latency_ms": _ms(start)}
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:  # noqa: BLE001
                pass


if __name__ == "__main__":
    # ponytail self-check：可达 / 端口已关 / 无信息 / 非法 port / uri 拆 host:port。
    async def _demo() -> None:
        server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            ok = await probe({"host": "127.0.0.1", "port": port})
            assert ok["ok"], ok
            # uri 形式（无独立 host/port）也要能拆出来测
            viauri = await probe({"uri": f"mongodb://127.0.0.1:{port}/db"})
            assert viauri["ok"], viauri
        finally:
            server.close()
            await server.wait_closed()

        dead = await probe({"host": "127.0.0.1", "port": port})
        assert not dead["ok"] and dead["level"] == "fail", dead

        # HTTP 4xx/5xx：可达但异常→warn、不绿（这是 502 报绿的修复点）
        async def _bad_gateway(reader, writer):
            await reader.readline()
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            writer.close()

        hsrv = await asyncio.start_server(_bad_gateway, "127.0.0.1", 0)
        hport = hsrv.sockets[0].getsockname()[1]
        try:
            warn = await probe({"url": f"http://127.0.0.1:{hport}/"})
            assert warn["level"] == "warn" and not warn["ok"], warn
        finally:
            hsrv.close()
            await hsrv.wait_closed()

        none = await probe({"name": "x"})
        assert not none["ok"] and none["level"] == "fail" and "未解析出" in none["message"], none

        bad_port = await probe({"host": "x", "port": "abc"})
        assert not bad_port["ok"] and "port" in bad_port["message"], bad_port

        # 本地/文件路径资源：skip 中性态，不报红
        skip = await probe({"base_path": "/mnt/x"}, driver="local")
        assert skip["level"] == "skip" and skip["ok"] is None, skip

        # 缺省端口：驱动 + scheme 都能补
        assert _default_port("mongodb", None) == 27017, _default_port("mongodb", None)
        assert _default_port(None, "https") == 443, _default_port(None, "https")
        assert _default_port("nope", "nope") is None

        print("ok")

    asyncio.run(_demo())

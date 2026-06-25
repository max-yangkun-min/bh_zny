"""On-demand connectivity probe for resources.

驱动无关、零新依赖：config 里有 http(s) url 就用 httpx 打一发；否则从 url/uri/
host 等字段拆出 host:port 用 stdlib TCP 连一下。只回答「连得上吗」，不验账号、
不查询——账号级验证交给 agent 在 sandbox 里实跑。

ponytail: reachability only. 想要 per-driver 账号校验（如 MySQL 握手）再按
driver 加，别为了它把 pymysql 等驱动拖进 BH。
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from typing import Any
from urllib.parse import urlsplit

import httpx


async def guard_host(host: str) -> None:
    """拒绝连接 link-local 地址（169.254.0.0/16、fe80::/10）——云 metadata SSRF 防护。

    回环/私网是合法资源（本产品就是给用户连自己的内网/本机），故意不拦；只挡没有
    任何正当资源会落地的 link-local 段。解析失败不拦，交给真实连接去报错。
    """
    if not host:
        return
    loop = asyncio.get_event_loop()
    try:
        infos = await loop.getaddrinfo(host, None)
    except socket.gaierror:
        return
    for info in infos:
        if ipaddress.ip_address(info[4][0]).is_link_local:
            raise ValueError(f"拒绝 link-local 地址 {info[4][0]}（疑似云 metadata，SSRF 防护）")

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


async def probe(config: dict[str, Any]) -> dict[str, Any]:
    """Return ``{ok, message, latency_ms}``. Never raises."""
    url = _first(config, _URL_KEYS)
    if isinstance(url, str) and url.startswith(("http://", "https://")):
        return await _probe_http(url)

    host = _first(config, _HOST_KEYS)
    port = config.get("port")
    if host and port not in (None, ""):
        try:
            return await _probe_tcp(str(host), int(port))
        except (TypeError, ValueError):
            return {"ok": False, "level": "fail", "message": f"非法 port: {port!r}", "latency_ms": 0.0}

    # 没有独立 host+port，就从连接串（mongo:// / host:port / 列表）里拆。
    if url is not None:
        h, p = _host_port_from(url)
        if h and p:
            return await _probe_tcp(h, p)

    # 连 host:port 都拆不出来：配置里压根没填可连接地址。明确提示用户补 URL，
    # 而不是含糊的「连不上」——这是「没 parse 出 URL」的主入口。
    return {
        "ok": False,
        "level": "fail",
        "message": "未解析出可连接地址：请检查 url（需 http(s)://）或 host+port 配置",
        "latency_ms": 0.0,
    }


async def _probe_http(url: str) -> dict[str, Any]:
    start = time.monotonic()
    try:
        await guard_host(urlsplit(url).hostname or "")
        # verify=True：坏证书=连不上（与 agent/真实客户端一致，不谎报正常）。
        # 不跟随重定向：避免放大成多跳请求、也少触发目标副作用。total wait_for
        # 兜底——httpx 的分阶段 timeout 不是总时长上限。
        async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as c:
            r = await asyncio.wait_for(c.get(url), timeout=_TIMEOUT)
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
        await guard_host(host)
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

        print("ok")

    asyncio.run(_demo())

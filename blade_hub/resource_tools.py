"""http / mcp 工具的「深度交互」：discover 列工具/端点 + invoke 试调用。

只给 tool/http 和 tool/mcp 用（其余资源类型走基础测试 + LLM 交互）。逻辑从老
handlers 里捡来精简版——返回普通 dict，不复活 handler/mixin 框架。

ponytail: http discover 只列 method/path/summary，不做 $ref/input_schema 表单生成
（试调用面板用 freeform 参数即可，要 schema 表单再加）。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from .tool_endpoints import coerce_stream_body, validate_request_schema

_UA = "BladeHub/1.0"
_TIMEOUT = 30.0
_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
_MAX_RESP = 200_000  # 响应预览上限（字符）——试调用面板不渲染整个大 payload


def _ms(start: float) -> float:
    return round((time.monotonic() - start) * 1000, 1)


def _url(config: dict) -> str:
    url = str(config.get("url") or config.get("endpoint") or "")
    if not url:
        raise ValueError("缺少 url")
    return url


def _extra_headers(call: dict) -> dict[str, str]:
    """只用调用方显式传的 headers——不再按字段名猜 Bearer（会错且会把 token 泄给任意
    URL，adversarial-review）。需要鉴权就在面板 headers 里显式填。"""
    h = call.get("headers")
    return {str(k): str(v) for k, v in h.items()} if isinstance(h, dict) else {}


# ---------------------------------------------------------------------------
# 分发
# ---------------------------------------------------------------------------

def supports_tools(resource_type: str, subtype: str) -> bool:
    return resource_type == "tool" and subtype in ("http", "mcp", "http_stream")


async def discover(subtype: str, config: dict[str, Any]) -> list[dict]:
    if subtype == "http":
        return await _http_discover(config)
    if subtype == "mcp":
        return await _mcp_discover(config)
    if subtype == "http_stream":
        return _http_stream_discover(config)
    raise ValueError(f"discover 不支持 tool/{subtype}")


async def invoke(subtype: str, config: dict[str, Any], call: dict[str, Any]) -> dict:
    if subtype == "http":
        return await _http_invoke(config, call)
    if subtype == "mcp":
        return await _mcp_invoke(config, call)
    if subtype == "http_stream":
        return await _http_stream_invoke(config, call)
    raise ValueError(f"invoke 不支持 tool/{subtype}")


# ---------------------------------------------------------------------------
# HTTP / OpenAPI（零新依赖：httpx + pyyaml 已有）
# ---------------------------------------------------------------------------

def _split_base_and_spec(url: str) -> tuple[str, str]:
    """把资源 url 拆成 (api_base, openapi_spec_url)。

    url 可能是 API 根（→ 追加 /openapi.json），也可能已直指 spec（带不带 query 都行）。
    用 urlsplit 处理，避免字符串拼接在带 query 时拼错（adversarial-review）。
    """
    p = urlsplit(url.rstrip("/"))
    path = p.path
    if path.lower().endswith(("openapi.json", "openapi.yaml", "openapi.yml")):
        # 已是 spec：base = 去掉该文件名的目录；spec = 原样（保留 query）
        base_path = path.rsplit("/", 1)[0]
        base = urlunsplit((p.scheme, p.netloc, base_path, "", ""))
        spec = urlunsplit((p.scheme, p.netloc, path, p.query, ""))
        return base.rstrip("/"), spec
    base = urlunsplit((p.scheme, p.netloc, path, "", "")).rstrip("/")
    spec = urlunsplit((p.scheme, p.netloc, path + "/openapi.json", "", ""))
    return base, spec


def _parse_spec(text: str, content_type: str) -> dict:
    if "json" in content_type.lower():
        parsed = json.loads(text)
    else:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            import yaml
            parsed = yaml.safe_load(text)
    if not isinstance(parsed, dict):
        raise ValueError("OpenAPI spec 不是对象")
    return parsed


def _spec_to_tools(spec: dict) -> list[dict]:
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        return []
    tools: list[dict] = []
    for path, item in paths.items():
        if not isinstance(path, str) or not isinstance(item, dict):
            continue
        for method, op in item.items():
            if method.lower() not in _HTTP_METHODS or not isinstance(op, dict):
                continue
            summary = op.get("summary") or op.get("description") or ""
            op_id = op.get("operationId")
            name = op_id if isinstance(op_id, str) and op_id else f"{method.lower()}_{re.sub(r'[^a-zA-Z0-9]+', '_', path.strip('/')).strip('_').lower() or 'root'}"
            tools.append({
                "name": name,
                "method": method.upper(),
                "path": path,
                "summary": summary if isinstance(summary, str) else "",
            })
    return tools


async def _http_discover(config: dict) -> list[dict]:
    # 注册时上传过 spec 就直接用，不回源拉（与 ToolRegisterPage 的 upload 对齐）。
    cached = config.get("openapi_spec")
    if isinstance(cached, str) and cached.strip():
        return _spec_to_tools(_parse_spec(cached, ""))
    _, spec_url = _split_base_and_spec(_url(config))
    async with httpx.AsyncClient(timeout=_TIMEOUT, headers={"User-Agent": _UA}) as c:
        r = await asyncio.wait_for(c.get(spec_url), timeout=_TIMEOUT)
        r.raise_for_status()
    return _spec_to_tools(_parse_spec(r.text, r.headers.get("content-type", "")))


async def _http_invoke(config: dict, call: dict) -> dict:
    base, _ = _split_base_and_spec(_url(config))
    method = str(call.get("method", "GET")).upper()
    path = str(call.get("path", "/"))
    headers = {"User-Agent": _UA, **_extra_headers(call)}
    query = call.get("query") or None
    body = call.get("body")

    start = time.monotonic()
    async with httpx.AsyncClient(timeout=_TIMEOUT, headers=headers, follow_redirects=False) as c:
        resp = await asyncio.wait_for(
            c.request(
                method, f"{base}{path}",
                params=query,
                # body 显式传了就发（含 {}/[]/false/0），不再按 truthy 丢弃。
                json=body if body is not None else None,
            ),
            timeout=_TIMEOUT,
        )
    text = resp.text
    if len(text) > _MAX_RESP:
        resp_body: Any = text[:_MAX_RESP] + "…(truncated)"
    else:
        try:
            resp_body = resp.json()
        except Exception:  # noqa: BLE001
            resp_body = text
    return {
        "ok": resp.status_code < 400,
        "status_code": resp.status_code,
        "body": resp_body,
        "latency_ms": _ms(start),
    }


# ---------------------------------------------------------------------------
# 流式工具（SSE）：有界预览——读前几条就断开，不等流结束
# ---------------------------------------------------------------------------

_STREAM_MAX_EVENTS = 20
_STREAM_MAX_SECONDS = 10.0
_STREAM_MAX_BYTES = 64_000


def _http_stream_discover(config: dict) -> list[dict]:
    item = {
            "name": "stream",
            "method": str(config.get("method") or "GET").upper(),
            "path": _url(config),
            "summary": str(config.get("chunk_desc") or "流式接口（SSE）"),
        }
    if isinstance(config.get("request_schema"), dict):
        item["request_schema"] = config["request_schema"]
    return [item]


async def _http_stream_invoke(config: dict, call: dict) -> dict:
    """有界流式试调用：最多读 _STREAM_MAX_EVENTS 行 / 10 秒 / 64KB 后主动断开。

    返回逐行 chunk 及其相对到达时间——面板既能看内容，也能看出真在流式推送。
    parse(jq) 在沙盒执行，这里只做原始预览。
    上限必须是硬的：外层 asyncio.timeout 兜总时长（空行心跳/无换行字节都躲不过），
    字节数在原始 byte 层累计（adversarial-review high）。
    """
    url = _url(config)
    method = str(config.get("method") or "GET").upper()
    headers = {"User-Agent": _UA, "Accept": "text/event-stream", **_extra_headers(call)}
    if isinstance(config.get("headers"), dict):
        headers = {**{str(k): str(v) for k, v in config["headers"].items()}, **headers}
    body = call.get("body") if call.get("body") is not None else call.get("args")
    if body is None:
        body = config.get("body")
    schema = config.get("request_schema")
    if isinstance(schema, dict):
        body = coerce_stream_body(schema, body)

    start = time.monotonic()
    chunks: list[dict] = []
    truncated = False
    status_code = 0
    error_body: str | None = None
    try:
        async with asyncio.timeout(_STREAM_MAX_SECONDS):
            async with httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False) as c:
                async with c.stream(
                    method, url,
                    headers=headers,
                    json=body if body is not None else None,
                ) as resp:
                    status_code = resp.status_code
                    buf = b""
                    total = 0
                    async for raw in resp.aiter_raw():
                        total += len(raw)
                        buf += raw
                        if status_code < 400:
                            *complete, buf = buf.split(b"\n")
                            for ln in complete:
                                text = ln.decode("utf-8", errors="replace").strip()
                                if text:
                                    chunks.append({"t_ms": _ms(start), "line": text[:500]})
                            if len(chunks) >= _STREAM_MAX_EVENTS or total > _STREAM_MAX_BYTES:
                                truncated = True
                                break
                        elif total > 2000:  # 错误 body 同样限量，防持续推送绕过
                            break
                    if status_code >= 400:
                        error_body = buf.decode("utf-8", errors="replace")[:2000]
                    else:
                        tail = buf.decode("utf-8", errors="replace").strip()
                        if tail and not truncated:
                            chunks.append({"t_ms": _ms(start), "line": tail[:500]})
    except (TimeoutError, httpx.ReadTimeout):
        # 总时长兜底触发——已建立连接就当截断预览，连响应都没有则如实报错
        if status_code == 0:
            raise
        truncated = True
    if status_code >= 400:
        return {
            "ok": False,
            "status_code": status_code,
            "chunks": [],
            "body": error_body or "",
            "latency_ms": _ms(start),
        }
    return {
        "ok": True,
        "status_code": status_code,
        "chunks": chunks,
        "truncated": truncated,
        "note": "预览已截断（最多 20 行 / 10 秒 / 64KB），完整流由智能体在沙盒中消费" if truncated else "流已正常结束",
        "latency_ms": _ms(start),
    }


# ---------------------------------------------------------------------------
# MCP（官方 mcp SDK；client 自管 httpx，按当前签名只传 url/headers/timeout）
# ---------------------------------------------------------------------------

async def _mcp_run(config: dict, fn):
    """建会话 → initialize → 跑 fn(session)。streamable_http/sse 的 stream 元组长度
    不同（3 vs 2），但前两项都是 (read, write)，统一取。"""
    from mcp import ClientSession
    from mcp.client.sse import sse_client
    from mcp.client.streamable_http import streamablehttp_client

    url = _url(config)
    headers = {"User-Agent": _UA}
    if isinstance(config.get("headers"), dict):
        headers.update({str(k): str(v) for k, v in config["headers"].items()})

    if config.get("transport") == "sse":
        streams_cm = sse_client(url, headers=headers, timeout=_TIMEOUT, sse_read_timeout=_TIMEOUT)
    else:
        streams_cm = streamablehttp_client(url, headers=headers, timeout=_TIMEOUT)

    async with streams_cm as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await fn(session)


async def _mcp_discover(config: dict) -> list[dict]:
    async def fn(session):
        result = await session.list_tools()
        return [
            {"name": t.name, "summary": t.description or "", "input_schema": t.inputSchema}
            for t in result.tools
        ]
    return await asyncio.wait_for(_mcp_run(config, fn), timeout=_TIMEOUT)


async def _mcp_invoke(config: dict, call: dict) -> dict:
    name = call.get("name")
    if not name:
        raise ValueError("缺少 name（要调用的工具名）")
    args = call.get("args") or {}

    async def fn(session):
        start = time.monotonic()
        result = await session.call_tool(name, args)
        parts = [getattr(b, "text", None) or repr(b) for b in result.content]
        text = "\n".join(parts)
        return {
            "ok": not getattr(result, "isError", False),
            "body": text[:_MAX_RESP] + ("…(truncated)" if len(text) > _MAX_RESP else ""),
            "latency_ms": _ms(start),
        }
    return await asyncio.wait_for(_mcp_run(config, fn), timeout=_TIMEOUT)


if __name__ == "__main__":
    # ponytail self-check：spec 解析、base/spec 拆分（含 query）、空 body 不丢。
    base, spec = _split_base_and_spec("https://api.x/v1")
    assert (base, spec) == ("https://api.x/v1", "https://api.x/v1/openapi.json"), (base, spec)
    base, spec = _split_base_and_spec("https://api.x/openapi.json?v=1")
    assert base == "https://api.x" and spec == "https://api.x/openapi.json?v=1", (base, spec)
    s = {"paths": {
        "/users": {"get": {"operationId": "listUsers", "summary": "列用户"}, "post": {"summary": "建用户"}},
        "/health": {"get": {}},
        "/x": {"parameters": []},
    }}
    tools = _spec_to_tools(s)
    names = {t["name"] for t in tools}
    assert "listUsers" in names and "get_health" in names and len(tools) == 3, tools
    assert any(t["method"] == "POST" and t["path"] == "/users" for t in tools), tools
    print("ok")

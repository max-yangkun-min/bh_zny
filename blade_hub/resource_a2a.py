"""Send one message to a saved A2A resource and wait briefly for its reply."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any
from uuid import uuid4

import httpx

_TIMEOUT = 15.0
_TEST_MESSAGE = "这是一条连接测试消息。请只回复 OK，不执行其他操作。"


def _http_url(value: Any, label: str) -> httpx.URL:
    if isinstance(value, str):
        value = value.strip()
        if not any(char.isspace() or ord(char) < 32 for char in value) and not any(
            char in value for char in "#\\"
        ):
            try:
                url = httpx.URL(value)
                if (
                    url.scheme in ("http", "https") and url.host and not url.userinfo
                    and (url.port is None or 0 < url.port <= 65535)
                ):
                    return url
            except httpx.InvalidURL:
                pass
    raise ValueError(f"{label}必须是有效的 HTTP 或 HTTPS 地址")


def prepare_config(config: dict[str, Any]) -> dict[str, Any]:
    card_url = _http_url(config.get("agent_card_url"), "Agent Card 地址")
    token = config.get("bearer_token", "")
    if not isinstance(token, str):
        raise ValueError("Bearer Token 格式无效，请只填写令牌本身")
    token = token.strip()
    if any(not 33 <= ord(c) <= 126 for c in token):
        raise ValueError("Bearer Token 格式无效，请只填写令牌本身")
    return {"agent_card_url": str(card_url), **({"bearer_token": token} if token else {})}


def _interface(card: dict, card_url: httpx.URL) -> tuple[httpx.URL, str, str | None]:
    interfaces = card.get("supportedInterfaces")
    if not isinstance(interfaces, list):
        interfaces = []
    if card.get("protocolVersion") in ("0.3", "0.3.0"):
        legacy = [{"url": card.get("url"), "transport": card.get("preferredTransport", "JSONRPC")}]
        additional = card.get("additionalInterfaces")
        if isinstance(additional, list):
            legacy.extend(additional)
        interfaces = interfaces + [
            {"url": entry.get("url"), "protocolBinding": entry.get("transport"), "protocolVersion": "0.3"}
            for entry in legacy if isinstance(entry, dict)
        ]

    for entry in interfaces:
        if not isinstance(entry, dict) or entry.get("protocolBinding") != "JSONRPC":
            continue
        version = entry.get("protocolVersion")
        if version not in ("1.0", "0.3"):
            continue
        url = _http_url(entry.get("url"), "A2A 调用地址")
        if (url.scheme, url.host, url.port) == (card_url.scheme, card_url.host, card_url.port):
            tenant = entry.get("tenant")
            return url, version, tenant if isinstance(tenant, str) else None
    raise ValueError("Agent Card 须提供同源的 A2A 0.3 或 1.0 JSON-RPC 接口")


async def _request_json(client: httpx.AsyncClient, method: str, url: httpx.URL, label: str, **kwargs) -> dict:
    async with client.stream(method, url, **kwargs) as response:
        if response.status_code in (401, 403):
            raise ValueError(f"{label}鉴权失败（HTTP {response.status_code}），请检查 Bearer Token")
        if not response.is_success:
            raise ValueError(f"{label}返回 HTTP {response.status_code}")
        body = bytearray()
        async for chunk in response.aiter_bytes(chunk_size=65536):
            body.extend(chunk)
            if len(body) > 1024 * 1024:
                raise ValueError(f"{label}响应超过大小限制")
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise ValueError(f"{label}未返回有效的 JSON 对象")
    return data


def _text_parts(item: Any) -> str:
    parts = item.get("parts") if isinstance(item, dict) else None
    if not isinstance(parts, list):
        return ""
    return "\n".join(part["text"] for part in parts if isinstance(part, dict) and isinstance(part.get("text"), str)).strip()


async def _send_message(client: httpx.AsyncClient, card_url: httpx.URL, text: str) -> tuple[str, str, str]:
    card = await _request_json(client, "GET", card_url, "Agent Card")
    url, version, tenant = _interface(card, card_url)
    legacy = version == "0.3"

    async def rpc(method: str, params: dict) -> dict:
        if tenant is not None:
            params["tenant"] = tenant
        request_id = str(uuid4())
        data = await _request_json(
            client, "POST", url, method,
            headers={"A2A-Version": version},
            json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
        )
        if data.get("jsonrpc") != "2.0" or data.get("id") != request_id:
            raise ValueError(f"{method}未返回有效的 JSON-RPC 响应")
        error = data.get("error")
        if isinstance(error, dict) and type(error.get("code")) is int:
            raise ValueError(f"{method}调用失败（JSON-RPC {error['code']}）")
        result = data.get("result")
        if not isinstance(result, dict) or "error" in data:
            raise ValueError(f"{method}未返回有效的 A2A 结果")
        return result

    message = {"messageId": str(uuid4()), "role": "ROLE_USER", "parts": [{"text": text}]}
    if legacy:
        message.update(kind="message", role="user", parts=[{"kind": "text", "text": text}])
    result = await rpc(
        "message/send" if legacy else "SendMessage",
        {"message": message, "configuration": {"blocking": False} if legacy else {"returnImmediately": True}},
    )
    if legacy:
        reply = result if result.get("kind") == "message" else None
        task = result if result.get("kind") == "task" else None
    else:
        reply = result.get("message")
        task = result.get("task")
    if (
        isinstance(reply, dict) and reply.get("role") == ("agent" if legacy else "ROLE_AGENT")
        and isinstance(reply.get("parts"), list) and reply["parts"]
    ):
        return "ok", "已收到智能体回复", _text_parts(reply)

    task_id = task.get("id") if isinstance(task, dict) else None
    if not isinstance(task_id, str) or not task_id:
        raise ValueError("智能体未返回有效的消息或任务")
    while task.get("id") == task_id:
        status = task.get("status")
        state = status.get("state") if isinstance(status, dict) else None
        state = state.removeprefix("TASK_STATE_").lower().replace("_", "-") if isinstance(state, str) else ""
        if state == "completed":
            artifacts = task.get("artifacts")
            reply = "\n".join(filter(None, map(_text_parts, artifacts))) if isinstance(artifacts, list) else ""
            return "ok", "智能体任务已完成", reply or _text_parts(status.get("message"))
        if state == "input-required":
            return "warn", "智能体已响应，任务需要补充输入", _text_parts(status.get("message"))
        if state == "auth-required":
            return "warn", "智能体已响应，任务需要补充授权", ""
        if state in ("failed", "canceled", "rejected"):
            return "fail", "智能体未完成任务（失败、取消或拒绝）", ""
        if state not in ("submitted", "working"):
            break
        await asyncio.sleep(1)
        task = await rpc("tasks/get" if legacy else "GetTask", {"id": task_id, "historyLength": 0})
    raise ValueError("智能体返回的任务状态无效")


async def probe(config: dict[str, Any], text: str | None = None) -> dict[str, Any]:
    return await invoke(config, text or _TEST_MESSAGE, timeout=_TIMEOUT, max_reply=1000)


async def invoke(
    config: dict[str, Any], text: str, *, timeout: float = 25.0, max_reply: int = 12000,
) -> dict[str, Any]:
    start = time.monotonic()
    reply = ""
    try:
        config = prepare_config(config)
        headers = {"Accept": "application/json"}
        if token := config.get("bearer_token"):
            headers["Authorization"] = f"Bearer {token}"
        async with asyncio.timeout(timeout):
            async with httpx.AsyncClient(headers=headers, follow_redirects=False) as client:
                level, message, reply = await _send_message(client, httpx.URL(config["agent_card_url"]), text)
        if token:
            reply = reply.replace(token, "***")
    except (TimeoutError, httpx.TimeoutException):
        level, message = "warn", "等待智能体回复超时，远端任务可能仍在运行"
    except httpx.HTTPError:
        level, message = "fail", "无法连接 A2A 服务，请检查地址、网络和证书"
    except ValueError as exc:
        level, message = "fail", str(exc)
    return {
        "ok": level == "ok", "level": level, "message": message,
        "latency_ms": round((time.monotonic() - start) * 1000, 1),
        "reply": reply[:max_reply] + ("…" if len(reply) > max_reply else ""),
    }

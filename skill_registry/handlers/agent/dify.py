"""Dify agent (chat application) handler."""

from __future__ import annotations

import json
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ChatMixin, ConnectionMixin
from .. import register_handler


class DifyAgentHandler(ChatMixin, ConnectionMixin, ResourceHandler):
    type_key = "agent"
    subtype = "dify"
    driver = None
    display_name = "Dify 智能体"
    description = "Dify agent chat application"
    official_skill_id = "data_source/dify智能体接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(
                key="baseurl",
                label="Dify Base URL",
                field_type="text",
                required=True,
                placeholder="https://dify.example.com",
            ),
            ConfigField(
                key="app_api_key",
                label="App API Key",
                field_type="password",
                required=True,
                secret=True,
                placeholder="app-xxxx",
            ),
            ConfigField(
                key="app_name",
                label="应用名称",
                field_type="text",
                required=False,
                placeholder="简历筛选助手",
            ),
        ]

    async def test_connection(self, config: dict, secrets: dict) -> ActionResult:
        import httpx

        base_url = config.get("baseurl", "").rstrip("/")
        api_key = secrets.get("app_api_key", "")
        if not base_url or not api_key:
            return ActionResult(success=False, message="Missing baseurl or app_api_key")

        start = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(15)) as client:
                resp = await client.get(
                    f"{base_url}/v1/parameters",
                    headers={"Authorization": f"Bearer {api_key}"},
                    params={"user": "skill-registry"},
                )
                resp.raise_for_status()
            elapsed = round((time.monotonic() - start) * 1000, 1)
            return ActionResult(success=True, message="连接成功", latency_ms=elapsed)
        except Exception as e:
            elapsed = round((time.monotonic() - start) * 1000, 1)
            msg = str(e) or f"{type(e).__name__}: 无法连接到 Dify 服务"
            return ActionResult(success=False, message=msg, latency_ms=elapsed)

    async def chat(self, config: dict, secrets: dict, params: dict) -> ActionResult:
        import httpx

        base_url = config.get("baseurl", "").rstrip("/")
        api_key = secrets.get("app_api_key", "")
        query = params.get("query", "")
        conversation_id = params.get("conversation_id", "")

        if not base_url or not api_key:
            return ActionResult(success=False, message="Missing baseurl or app_api_key")
        if not query:
            return ActionResult(success=False, message="query is required")

        start = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(120)) as client:
                # Dify agent-chat apps only support streaming mode
                async with client.stream(
                    "POST",
                    f"{base_url}/v1/chat-messages",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "inputs": {},
                        "query": query,
                        "response_mode": "streaming",
                        "conversation_id": conversation_id,
                        "user": "skill-registry",
                    },
                ) as resp:
                    if resp.status_code != 200:
                        body = (await resp.aread()).decode(errors="replace")
                        return ActionResult(
                            success=False,
                            message=f"Dify API error {resp.status_code}: {body[:500]}",
                            latency_ms=round((time.monotonic() - start) * 1000, 1),
                        )

                    answer_parts: list[str] = []
                    conversation_id_out = ""
                    message_id_out = ""
                    metadata: dict = {}
                    got_end = False
                    sse_error: str | None = None

                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        payload = line[6:]
                        if not payload:
                            continue
                        try:
                            event = json.loads(payload)
                        except json.JSONDecodeError:
                            continue

                        evt_type = event.get("event", "")
                        if evt_type == "agent_message":
                            answer_parts.append(event.get("answer", ""))
                        elif evt_type == "message_end":
                            got_end = True
                            conversation_id_out = event.get("conversation_id", "")
                            message_id_out = event.get("id", "") or event.get("message_id", "")
                            metadata = event.get("metadata", {})
                        elif evt_type == "error":
                            sse_error = event.get("message", "") or event.get("code", "unknown error")
                            break

            elapsed = round((time.monotonic() - start) * 1000, 1)

            if sse_error:
                return ActionResult(success=False, message=f"Dify error: {sse_error}", latency_ms=elapsed)

            answer = "".join(answer_parts)
            if not got_end and not answer:
                return ActionResult(success=False, message="Stream ended without response", latency_ms=elapsed)

            return ActionResult(
                success=True,
                message=answer,
                data={
                    "answer": answer,
                    "conversation_id": conversation_id_out,
                    "message_id": message_id_out,
                    "metadata": metadata,
                },
                latency_ms=elapsed,
            )
        except Exception as e:
            elapsed = round((time.monotonic() - start) * 1000, 1)
            msg = str(e) or f"{type(e).__name__}: 请求失败"
            return ActionResult(success=False, message=msg, latency_ms=elapsed)


register_handler(DifyAgentHandler())

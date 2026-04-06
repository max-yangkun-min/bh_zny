"""MCP tool provider handler."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamablehttp_client
from mcp.types import Tool as MCPTool

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin, DiscoveryMixin
from .. import register_handler

USER_AGENT = "BladeHub/1.0"


class MCPToolHandler(ConnectionMixin, DiscoveryMixin, ResourceHandler):
    type_key = "tool"
    subtype = "mcp"
    driver = None
    display_name = "MCP Tool Provider"
    description = "Model Context Protocol tool server"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="url", label="Server URL", field_type="text", required=True, placeholder="https://mcp.example.com"),
            ConfigField(
                key="transport", label="Transport", field_type="select",
                required=True, options=["streamable_http", "sse"], default="streamable_http",
            ),
        ]

    def validate_config(self, config: dict[str, Any]) -> None:
        super().validate_config(config)
        transport = config.get("transport")
        if transport not in ("streamable_http", "sse"):
            raise ValueError("transport must be 'streamable_http' or 'sse'")

    async def test_connection(self, config: dict, secrets: dict) -> ActionResult:
        start = time.monotonic()
        try:
            await asyncio.wait_for(self._list_tools(config), timeout=30)
            elapsed = round((time.monotonic() - start) * 1000, 1)
            return ActionResult(success=True, message="连接成功", latency_ms=elapsed)
        except Exception as e:
            elapsed = round((time.monotonic() - start) * 1000, 1)
            return ActionResult(success=False, message=str(e), latency_ms=elapsed)

    async def discover(self, config: dict, secrets: dict, extra: dict) -> list[dict]:
        tools = await asyncio.wait_for(self._list_tools(config), timeout=30)
        return [self._to_discovered_dict(t) for t in tools]

    async def health_check(self, config: dict, secrets: dict, extra: dict) -> bool:
        try:
            await asyncio.wait_for(self._list_tools(config), timeout=30)
            return True
        except Exception:
            return False

    async def on_create(self, config: dict, secrets: dict, extra: dict) -> dict:
        from ..base import normalize_provider_url
        url = config.get("url", "")
        extra["normalized_url"] = normalize_provider_url(url, "mcp")
        return extra

    async def on_update(self, config: dict, secrets: dict, extra: dict, changed_fields: set[str]) -> dict:
        if "url" in changed_fields or "config" in changed_fields:
            from ..base import normalize_provider_url
            url = config.get("url", "")
            extra["normalized_url"] = normalize_provider_url(url, "mcp")
        return extra

    # --- Internal helpers -------------------------------------------------

    async def _list_tools(self, config: dict) -> list[MCPTool]:
        url = config.get("url", "")
        transport = config.get("transport", "streamable_http")
        if transport == "streamable_http":
            return await self._list_tools_streamable_http(url)
        if transport == "sse":
            try:
                return await self._list_tools_sse(url)
            except Exception:
                # Fallback: try appending /sse if URL doesn't end with it
                if not url.rstrip("/").endswith("/sse"):
                    fallback_url = url.rstrip("/") + "/sse"
                    result = await self._list_tools_sse(fallback_url)
                    # If fallback worked, update config so future calls use the correct URL
                    config["url"] = fallback_url
                    return result
                raise
        raise ValueError(f"Unsupported MCP transport: {transport}")

    async def _list_tools_streamable_http(self, url: str) -> list[MCPTool]:
        timeout = httpx.Timeout(30)
        async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
            async with streamablehttp_client(url, http_client=client) as (
                read_stream, write_stream, _get_session_id,
            ):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.list_tools()
                    return result.tools

    async def _list_tools_sse(self, url: str) -> list[MCPTool]:
        timeout = 30
        async with sse_client(
            url, headers={"User-Agent": USER_AGENT}, timeout=timeout, sse_read_timeout=timeout,
        ) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                result = await session.list_tools()
                return result.tools

    @staticmethod
    def _to_discovered_dict(tool: MCPTool) -> dict:
        return {
            "tool_key": tool.name,
            "name": tool.name,
            "description": tool.description or "",
            "input_schema": tool.inputSchema,
            "extra": {},
        }


register_handler(MCPToolHandler())

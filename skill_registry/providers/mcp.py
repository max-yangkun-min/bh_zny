from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client
from mcp.types import Tool as MCPTool

from skill_registry.config import settings
from skill_registry.tool_models import ToolProvider

from .base import USER_AGENT, BaseProvider, DiscoveredTool


class MCPProvider(BaseProvider):
    async def discover_tools(self, provider: ToolProvider) -> list[DiscoveredTool]:
        tools = await asyncio.wait_for(
            self._list_tools(provider),
            timeout=settings.health_check_timeout,
        )
        return [self._to_discovered_tool(tool) for tool in tools]

    async def health_check(self, provider: ToolProvider) -> bool:
        try:
            await asyncio.wait_for(
                self._list_tools(provider),
                timeout=settings.health_check_timeout,
            )
        except Exception:
            return False
        return True

    async def _list_tools(self, provider: ToolProvider) -> list[MCPTool]:
        config = self._load_config(provider)
        transport = config.get("transport")
        url = provider.normalized_url

        if transport == "streamable_http":
            return await self._list_tools_streamable_http(url)
        if transport == "sse":
            return await self._list_tools_sse(url)
        raise ValueError(f"Unsupported MCP transport: {transport}")

    def _load_config(self, provider: ToolProvider) -> dict[str, Any]:
        raw_config = provider.config_json
        if isinstance(raw_config, dict):
            return raw_config
        if not raw_config:
            return {}

        config = json.loads(raw_config)
        if not isinstance(config, dict):
            raise ValueError("MCP provider config must be a JSON object")
        return config

    async def _list_tools_streamable_http(self, url: str) -> list[MCPTool]:
        timeout = httpx.Timeout(settings.health_check_timeout)
        async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
            async with streamable_http_client(url, http_client=client) as (
                read_stream,
                write_stream,
                _get_session_id,
            ):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    result = await session.list_tools()
                    return result.tools

    async def _list_tools_sse(self, url: str) -> list[MCPTool]:
        timeout = settings.health_check_timeout
        async with sse_client(url, headers={"User-Agent": USER_AGENT}, timeout=timeout, sse_read_timeout=timeout) as (
            read_stream,
            write_stream,
        ):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                result = await session.list_tools()
                return result.tools

    def _to_discovered_tool(self, tool: MCPTool) -> DiscoveredTool:
        return DiscoveredTool(
            tool_key=tool.name,
            name=tool.name,
            description=tool.description or "",
            input_schema=tool.inputSchema,
            extra={},
        )

from __future__ import annotations

import inspect
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

from .call_log import CallLog, CallLogEntry
from .tool_loader import _extract_schema, _sanitize

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class CreatedHandler:
    manager: Any
    tool_names: list[str]


async def _invoke_langchain_tool(tool_obj: Any, arguments: dict[str, Any]) -> Any:
    if hasattr(tool_obj, "ainvoke"):
        result = tool_obj.ainvoke(arguments)
        if inspect.isawaitable(result):
            return await result
        return result

    result = tool_obj.invoke(arguments)
    if inspect.isawaitable(result):
        return await result
    return result


def create_mcp_handler(lc_tools: list[Any], skill_id: str, call_log: CallLog) -> CreatedHandler:
    """Wrap LangChain tools in an MCP Streamable HTTP handler."""
    from mcp.server import Server
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
    from mcp.types import TextContent, Tool as McpTool

    server = Server(skill_id)
    lc_registry: dict[str, Any] = {}
    tool_schemas: list[McpTool] = []

    for lc_tool in lc_tools:
        lc_registry[lc_tool.name] = lc_tool
        tool_schemas.append(
            McpTool(
                name=lc_tool.name,
                description=(getattr(lc_tool, "description", "") or "").strip()[:800],
                inputSchema=_extract_schema(lc_tool),
            )
        )

    @server.list_tools()
    async def list_tools() -> list[McpTool]:
        return tool_schemas

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any] | None) -> list[TextContent]:
        tool_obj = lc_registry.get(name)
        payload = arguments or {}
        start = time.perf_counter()

        if tool_obj is None:
            error_msg = f"Tool '{name}' not found"
            call_log.add(
                CallLogEntry.create(
                    skill_id=skill_id,
                    tool_name=name,
                    arguments=payload,
                    result=error_msg,
                    duration_ms=(time.perf_counter() - start) * 1000,
                    success=False,
                )
            )
            # Raising exception causes MCP SDK to return CallToolResult(isError=True)
            raise ValueError(error_msg)

        try:
            result = await _invoke_langchain_tool(tool_obj, payload)
            serialized = _sanitize(result)
            if isinstance(serialized, str):
                text = serialized
            else:
                text = json.dumps(serialized, ensure_ascii=False, default=str)
            call_log.add(
                CallLogEntry.create(
                    skill_id=skill_id,
                    tool_name=name,
                    arguments=payload,
                    result=serialized,
                    duration_ms=(time.perf_counter() - start) * 1000,
                    success=True,
                )
            )
            return [TextContent(type="text", text=text)]
        except Exception as exc:
            error_msg = f"Tool execution failed: {type(exc).__name__}"
            logger.exception("MCP tool call failed: %s/%s", skill_id, name)
            call_log.add(
                CallLogEntry.create(
                    skill_id=skill_id,
                    tool_name=name,
                    arguments=payload,
                    result=error_msg,
                    duration_ms=(time.perf_counter() - start) * 1000,
                    success=False,
                )
            )
            # MCP SDK catches this and returns CallToolResult(isError=True)
            raise RuntimeError(error_msg) from exc

    manager = StreamableHTTPSessionManager(app=server, stateless=True, json_response=True)
    return CreatedHandler(manager=manager, tool_names=[tool.name for tool in tool_schemas])

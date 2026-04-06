"""Tests for the MCP handler discovery (skill_registry.handlers.tool.mcp)."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any

import pytest
from mcp.types import ListToolsResult, Tool

from skill_registry.handlers.tool.mcp import MCPToolHandler


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def build_fake_session(
    *,
    result: ListToolsResult | None = None,
    error: Exception | None = None,
    delay: float = 0,
) -> tuple[type, dict[str, int]]:
    calls = {"initialize": 0, "list_tools": 0}

    class FakeSession:
        def __init__(self, read_stream: Any, write_stream: Any) -> None:
            self.read_stream = read_stream
            self.write_stream = write_stream

        async def __aenter__(self) -> FakeSession:
            return self

        async def __aexit__(self, exc_type, exc, tb) -> None:
            return None

        async def initialize(self) -> None:
            calls["initialize"] += 1

        async def list_tools(self) -> ListToolsResult:
            calls["list_tools"] += 1
            if delay:
                await asyncio.sleep(delay)
            if error is not None:
                raise error
            return result or ListToolsResult(tools=[])

    return FakeSession, calls


def build_transport_recorder(label: str, calls: list[tuple[str, str, dict[str, Any]]]):
    @asynccontextmanager
    async def _transport(url: str, **kwargs: Any):
        calls.append((label, url, kwargs))
        if label == "streamable_http":
            yield ("read_stream", "write_stream", lambda: "session-id")
        else:
            yield ("read_stream", "write_stream")

    return _transport


# ---------------------------------------------------------------------------
# discover() via streamable_http transport
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_discover_success_streamable_http(monkeypatch: pytest.MonkeyPatch):
    import skill_registry.handlers.tool.mcp as mcp_handler_module

    session_cls, session_calls = build_fake_session(
        result=ListToolsResult(
            tools=[
                Tool(
                    name="echo",
                    description="Echo input",
                    inputSchema={"type": "object", "properties": {"text": {"type": "string"}}},
                )
            ]
        )
    )
    transport_calls: list[tuple[str, str, dict[str, Any]]] = []

    monkeypatch.setattr(mcp_handler_module, "ClientSession", session_cls)
    monkeypatch.setattr(
        mcp_handler_module,
        "streamablehttp_client",
        build_transport_recorder("streamable_http", transport_calls),
    )

    handler = MCPToolHandler()
    config = {"url": "https://example.com/mcp", "transport": "streamable_http"}
    discovered = await handler.discover(config, {}, {})

    assert [item["tool_key"] for item in discovered] == ["echo"]
    assert discovered[0]["name"] == "echo"
    assert discovered[0]["description"] == "Echo input"
    assert discovered[0]["input_schema"] == {
        "type": "object",
        "properties": {"text": {"type": "string"}},
    }
    assert session_calls == {"initialize": 1, "list_tools": 1}
    assert len(transport_calls) == 1
    assert transport_calls[0][0] == "streamable_http"
    assert transport_calls[0][1] == "https://example.com/mcp"
    assert "http_client" in transport_calls[0][2]


# ---------------------------------------------------------------------------
# discover() via SSE transport
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_discover_success_sse(monkeypatch: pytest.MonkeyPatch):
    import skill_registry.handlers.tool.mcp as mcp_handler_module

    session_cls, session_calls = build_fake_session(
        result=ListToolsResult(
            tools=[
                Tool(
                    name="search",
                    description="Search docs",
                    inputSchema={"type": "object"},
                )
            ]
        )
    )
    transport_calls: list[tuple[str, str, dict[str, Any]]] = []

    monkeypatch.setattr(mcp_handler_module, "ClientSession", session_cls)
    monkeypatch.setattr(
        mcp_handler_module,
        "sse_client",
        build_transport_recorder("sse", transport_calls),
    )

    handler = MCPToolHandler()
    config = {"url": "https://example.com/mcp", "transport": "sse"}
    discovered = await handler.discover(config, {}, {})

    assert [item["tool_key"] for item in discovered] == ["search"]
    assert session_calls == {"initialize": 1, "list_tools": 1}
    assert len(transport_calls) == 1
    assert transport_calls[0][0] == "sse"
    assert transport_calls[0][1] == "https://example.com/mcp"


# ---------------------------------------------------------------------------
# test_connection() success
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_test_connection_success(monkeypatch: pytest.MonkeyPatch):
    import skill_registry.handlers.tool.mcp as mcp_handler_module

    session_cls, session_calls = build_fake_session(
        result=ListToolsResult(
            tools=[Tool(name="echo", description=None, inputSchema={"type": "object"})]
        )
    )
    monkeypatch.setattr(mcp_handler_module, "ClientSession", session_cls)
    monkeypatch.setattr(
        mcp_handler_module,
        "streamablehttp_client",
        build_transport_recorder("streamable_http", []),
    )

    handler = MCPToolHandler()
    config = {"url": "https://example.com/mcp", "transport": "streamable_http"}
    result = await handler.test_connection(config, {})

    assert result.success is True
    assert result.latency_ms is not None
    assert session_calls == {"initialize": 1, "list_tools": 1}


# ---------------------------------------------------------------------------
# test_connection() failure
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_test_connection_failure(monkeypatch: pytest.MonkeyPatch):
    import skill_registry.handlers.tool.mcp as mcp_handler_module

    session_cls, session_calls = build_fake_session(error=RuntimeError("connection failed"))
    monkeypatch.setattr(mcp_handler_module, "ClientSession", session_cls)
    monkeypatch.setattr(
        mcp_handler_module,
        "sse_client",
        build_transport_recorder("sse", []),
    )

    handler = MCPToolHandler()
    config = {"url": "https://example.com/mcp", "transport": "sse"}
    result = await handler.test_connection(config, {})

    assert result.success is False
    assert "connection failed" in result.message
    # SSE transport tries original URL + /sse fallback = 2 attempts
    assert session_calls == {"initialize": 2, "list_tools": 2}


# ---------------------------------------------------------------------------
# health_check() success and failure
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_health_check_success(monkeypatch: pytest.MonkeyPatch):
    import skill_registry.handlers.tool.mcp as mcp_handler_module

    session_cls, session_calls = build_fake_session(
        result=ListToolsResult(
            tools=[Tool(name="echo", description=None, inputSchema={"type": "object"})]
        )
    )
    monkeypatch.setattr(mcp_handler_module, "ClientSession", session_cls)
    monkeypatch.setattr(
        mcp_handler_module,
        "streamablehttp_client",
        build_transport_recorder("streamable_http", []),
    )

    handler = MCPToolHandler()
    config = {"url": "https://example.com/mcp", "transport": "streamable_http"}
    assert await handler.health_check(config, {}, {}) is True
    assert session_calls == {"initialize": 1, "list_tools": 1}


@pytest.mark.asyncio
async def test_health_check_failure(monkeypatch: pytest.MonkeyPatch):
    import skill_registry.handlers.tool.mcp as mcp_handler_module

    session_cls, session_calls = build_fake_session(error=RuntimeError("connection failed"))
    monkeypatch.setattr(mcp_handler_module, "ClientSession", session_cls)
    monkeypatch.setattr(
        mcp_handler_module,
        "sse_client",
        build_transport_recorder("sse", []),
    )

    handler = MCPToolHandler()
    config = {"url": "https://example.com/mcp", "transport": "sse"}
    assert await handler.health_check(config, {}, {}) is False
    # SSE transport tries original URL + /sse fallback = 2 attempts
    assert session_calls == {"initialize": 2, "list_tools": 2}


# ---------------------------------------------------------------------------
# config validation
# ---------------------------------------------------------------------------

def test_validate_config_rejects_invalid_transport():
    handler = MCPToolHandler()
    with pytest.raises(ValueError, match="transport"):
        handler.validate_config({"url": "http://x.com", "transport": "grpc"})


def test_validate_config_requires_url():
    handler = MCPToolHandler()
    with pytest.raises(ValueError, match="url"):
        handler.validate_config({"transport": "sse"})


def test_validate_config_accepts_valid_config():
    handler = MCPToolHandler()
    handler.validate_config({"url": "http://x.com", "transport": "streamable_http"})
    handler.validate_config({"url": "http://x.com", "transport": "sse"})


# ---------------------------------------------------------------------------
# Handler identity
# ---------------------------------------------------------------------------

def test_handler_identity():
    handler = MCPToolHandler()
    assert handler.type_key == "tool"
    assert handler.subtype == "mcp"
    assert handler.driver is None
    action_keys = {a.key for a in handler.list_actions()}
    assert "test_connection" in action_keys
    assert "discover" in action_keys

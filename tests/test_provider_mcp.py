from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from mcp.types import ListToolsResult, Tool

from skill_registry.config import settings
from skill_registry.providers import get_provider


def make_provider(transport: str) -> SimpleNamespace:
    return SimpleNamespace(
        normalized_url="https://example.com/mcp",
        config_json=json.dumps({"transport": transport}),
    )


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


@pytest.mark.asyncio
async def test_discover_tools_success_streamable_http(monkeypatch: pytest.MonkeyPatch):
    import skill_registry.providers.mcp as mcp_provider_module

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

    monkeypatch.setattr(mcp_provider_module, "ClientSession", session_cls)
    monkeypatch.setattr(
        mcp_provider_module,
        "streamable_http_client",
        build_transport_recorder("streamable_http", transport_calls),
    )

    provider = get_provider("mcp")
    discovered = await provider.discover_tools(make_provider("streamable_http"))

    assert [tool.tool_key for tool in discovered] == ["echo"]
    assert discovered[0].name == "echo"
    assert discovered[0].description == "Echo input"
    assert discovered[0].input_schema == {
        "type": "object",
        "properties": {"text": {"type": "string"}},
    }
    assert discovered[0].extra == {}
    assert session_calls == {"initialize": 1, "list_tools": 1}
    assert len(transport_calls) == 1
    assert transport_calls[0][0] == "streamable_http"
    assert transport_calls[0][1] == "https://example.com/mcp"
    assert "http_client" in transport_calls[0][2]


@pytest.mark.asyncio
async def test_discover_tools_success_sse(monkeypatch: pytest.MonkeyPatch):
    import skill_registry.providers.mcp as mcp_provider_module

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

    monkeypatch.setattr(mcp_provider_module, "ClientSession", session_cls)
    monkeypatch.setattr(
        mcp_provider_module,
        "sse_client",
        build_transport_recorder("sse", transport_calls),
    )

    provider = get_provider("mcp")
    discovered = await provider.discover_tools(make_provider("sse"))

    assert [tool.tool_key for tool in discovered] == ["search"]
    assert session_calls == {"initialize": 1, "list_tools": 1}
    assert transport_calls == [
        (
            "sse",
            "https://example.com/mcp",
            {
                "headers": {"User-Agent": "BladeHub/1.0"},
                "timeout": settings.health_check_timeout,
                "sse_read_timeout": settings.health_check_timeout,
            },
        )
    ]


@pytest.mark.asyncio
async def test_discover_tools_timeout(monkeypatch: pytest.MonkeyPatch):
    import skill_registry.providers.mcp as mcp_provider_module

    session_cls, _session_calls = build_fake_session(delay=0.05)
    monkeypatch.setattr(mcp_provider_module, "ClientSession", session_cls)
    monkeypatch.setattr(
        mcp_provider_module,
        "streamable_http_client",
        build_transport_recorder("streamable_http", []),
    )
    monkeypatch.setattr(settings, "health_check_timeout", 0.01)

    provider = get_provider("mcp")
    with pytest.raises(asyncio.TimeoutError):
        await provider.discover_tools(make_provider("streamable_http"))


@pytest.mark.asyncio
async def test_health_check_success(monkeypatch: pytest.MonkeyPatch):
    import skill_registry.providers.mcp as mcp_provider_module

    session_cls, session_calls = build_fake_session(
        result=ListToolsResult(
            tools=[Tool(name="echo", description=None, inputSchema={"type": "object"})]
        )
    )
    monkeypatch.setattr(mcp_provider_module, "ClientSession", session_cls)
    monkeypatch.setattr(
        mcp_provider_module,
        "streamable_http_client",
        build_transport_recorder("streamable_http", []),
    )

    provider = get_provider("mcp")
    assert await provider.health_check(make_provider("streamable_http")) is True
    assert session_calls == {"initialize": 1, "list_tools": 1}


@pytest.mark.asyncio
async def test_health_check_failure(monkeypatch: pytest.MonkeyPatch):
    import skill_registry.providers.mcp as mcp_provider_module

    session_cls, session_calls = build_fake_session(error=RuntimeError("connection failed"))
    monkeypatch.setattr(mcp_provider_module, "ClientSession", session_cls)
    monkeypatch.setattr(
        mcp_provider_module,
        "sse_client",
        build_transport_recorder("sse", []),
    )

    provider = get_provider("mcp")
    assert await provider.health_check(make_provider("sse")) is False
    assert session_calls == {"initialize": 1, "list_tools": 1}

"""Tests for tool provider resources via the unified /resources API."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Iterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlmodel import select

from skill_registry import database, main
from skill_registry.database import get_session
from skill_registry.resource_models import DiscoveredTool, Resource, ResourceHealthLog


class _DummyWatcher:
    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None


class _DummyHealthChecker:
    def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None


def _run(coro):
    return asyncio.run(coro)


async def _session_counts() -> tuple[int, int, int]:
    async with database.async_session_factory() as session:
        resource_count = len((await session.exec(select(Resource))).all())
        tool_count = len((await session.exec(select(DiscoveredTool))).all())
        log_count = len((await session.exec(select(ResourceHealthLog))).all())
    return resource_count, tool_count, log_count


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    database.configure_database("sqlite:///:memory:")
    main.app.dependency_overrides.clear()

    async def override_get_session() -> AsyncGenerator:
        async with database.async_session_factory() as session:
            yield session

    main.app.dependency_overrides[get_session] = override_get_session
    monkeypatch.setattr(main.search_engine, "init_embedding", lambda: None)
    monkeypatch.setattr(main.registry, "scan_all", lambda: None)
    monkeypatch.setattr(main.registry, "on_change", lambda callback: None)
    monkeypatch.setattr(main, "SkillWatcher", _DummyWatcher)
    monkeypatch.setattr(main, "HealthChecker", _DummyHealthChecker)
    monkeypatch.setattr(main.settings, "api_key", "test-api-key")

    with TestClient(main.app) as test_client:
        yield test_client

    main.app.dependency_overrides.clear()
    _run(database.engine.dispose())


@pytest.fixture
def openapi_service() -> tuple[FastAPI, dict[str, Any]]:
    app = FastAPI()
    state: dict[str, Any] = {
        "spec": {
            "paths": {
                "/users": {
                    "get": {
                        "operationId": "listUsers",
                        "summary": "List users",
                    }
                }
            }
        }
    }

    @app.get("/service/openapi.json")
    async def get_service_openapi():
        return JSONResponse(state["spec"])

    return app, state


def _patch_openapi_http_client(
    monkeypatch: pytest.MonkeyPatch,
    service_app: FastAPI,
) -> None:
    """Patch httpx.AsyncClient in the OpenAPI handler to use a test ASGI transport."""
    import skill_registry.handlers.tool.openapi as openapi_handler_module

    original_async_client = httpx.AsyncClient

    def factory(*args: Any, timeout: Any = None, **kwargs: Any) -> httpx.AsyncClient:
        return original_async_client(
            transport=httpx.ASGITransport(app=service_app),
            base_url="http://openapi.test",
            timeout=timeout,
        )

    monkeypatch.setattr(openapi_handler_module.httpx, "AsyncClient", factory)


def _auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer test-api-key"}


# ---------------------------------------------------------------------------
# MCP provider registration
# ---------------------------------------------------------------------------

def test_register_mcp_provider(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """Register an MCP provider and verify tool discovery is triggered."""
    from skill_registry.handlers.tool.mcp import MCPToolHandler

    async def fake_discover(self, config, secrets, extra):
        return [
            {
                "tool_key": "echo",
                "name": "echo",
                "description": "Echo input",
                "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}},
            }
        ]

    monkeypatch.setattr(MCPToolHandler, "discover", fake_discover)

    resp = client.post("/resources", headers=_auth_headers(), json={
        "type": "tool",
        "subtype": "mcp",
        "name": "Echo MCP",
        "description": "MCP provider",
        "tags": ["core", "mcp"],
        "config": {"url": "http://example.com/mcp", "transport": "streamable_http"},
    })

    assert resp.status_code == 200
    body = resp.json()
    assert body["type"] == "tool"
    assert body["subtype"] == "mcp"
    assert body["status"] == "healthy"

    # Check tools via detail endpoint
    detail = client.get(f"/resources/{body['id']}")
    assert detail.status_code == 200
    assert len(detail.json()["tools"]) == 1
    assert detail.json()["tools"][0]["tool_key"] == "echo"


# ---------------------------------------------------------------------------
# HTTP (OpenAPI) provider registration
# ---------------------------------------------------------------------------

def test_register_http_provider(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    openapi_service,
):
    service_app, _state = openapi_service
    _patch_openapi_http_client(monkeypatch, service_app)

    resp = client.post("/resources", headers=_auth_headers(), json={
        "type": "tool",
        "subtype": "http",
        "name": "OpenAPI Service",
        "description": "HTTP tools",
        "tags": ["http"],
        "config": {"url": "http://openapi.test/service/"},
    })

    assert resp.status_code == 200
    body = resp.json()
    assert body["type"] == "tool"
    assert body["subtype"] == "http"
    assert body["status"] == "healthy"

    detail = client.get(f"/resources/{body['id']}")
    assert detail.status_code == 200
    tool_keys = [t["tool_key"] for t in detail.json()["tools"]]
    assert "get:/users" in tool_keys


# ---------------------------------------------------------------------------
# /resources/{id}/tools endpoint
# ---------------------------------------------------------------------------

def test_list_resource_tools(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    from skill_registry.handlers.tool.mcp import MCPToolHandler

    async def fake_discover(self, config, secrets, extra):
        return [
            {"tool_key": "tool_a", "name": "Tool A", "description": "First tool"},
            {"tool_key": "tool_b", "name": "Tool B", "description": "Second tool"},
        ]

    monkeypatch.setattr(MCPToolHandler, "discover", fake_discover)

    create_resp = client.post("/resources", headers=_auth_headers(), json={
        "type": "tool",
        "subtype": "mcp",
        "name": "Multi-Tool MCP",
        "config": {"url": "http://example.com/multi", "transport": "streamable_http"},
    })
    resource_id = create_resp.json()["id"]

    resp = client.get(f"/resources/{resource_id}/tools")
    assert resp.status_code == 200
    tools = resp.json()
    assert len(tools) == 2
    assert {t["tool_key"] for t in tools} == {"tool_a", "tool_b"}


def test_list_tools_for_nonexistent_resource(client: TestClient):
    resp = client.get("/resources/9999/tools")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# /resources/{id}/actions/test_connection
# ---------------------------------------------------------------------------

def test_action_test_connection(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    from skill_registry.handlers.tool.mcp import MCPToolHandler

    async def fake_discover(self, config, secrets, extra):
        return [{"tool_key": "echo", "name": "echo"}]

    async def fake_test_connection(self, config, secrets):
        from skill_registry.handlers.base import ActionResult
        return ActionResult(success=True, message="Connected", latency_ms=42.0)

    monkeypatch.setattr(MCPToolHandler, "discover", fake_discover)
    monkeypatch.setattr(MCPToolHandler, "test_connection", fake_test_connection)

    create_resp = client.post("/resources", headers=_auth_headers(), json={
        "type": "tool",
        "subtype": "mcp",
        "name": "Test Connection MCP",
        "config": {"url": "http://example.com/test", "transport": "streamable_http"},
    })
    resource_id = create_resp.json()["id"]

    resp = client.post(
        f"/resources/{resource_id}/actions/test_connection",
        headers=_auth_headers(),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["message"] == "Connected"

    # Should have recorded a health log
    logs_resp = client.get(f"/resources/{resource_id}/health-logs")
    assert logs_resp.status_code == 200
    assert len(logs_resp.json()) >= 1


# ---------------------------------------------------------------------------
# Delete provider cascades tools and health logs
# ---------------------------------------------------------------------------

def test_delete_provider_cascades(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    from skill_registry.handlers.tool.mcp import MCPToolHandler

    async def fake_discover(self, config, secrets, extra):
        return [{"tool_key": "echo", "name": "echo"}]

    monkeypatch.setattr(MCPToolHandler, "discover", fake_discover)

    create_resp = client.post("/resources", headers=_auth_headers(), json={
        "type": "tool",
        "subtype": "mcp",
        "name": "Delete Cascade",
        "config": {"url": "http://example.com/delete", "transport": "streamable_http"},
    })
    resource_id = create_resp.json()["id"]

    # Verify data exists
    counts = _run(_session_counts())
    assert counts[0] >= 1  # resources
    assert counts[1] >= 1  # tools
    assert counts[2] >= 1  # health logs (from discovery)

    resp = client.delete(f"/resources/{resource_id}", headers=_auth_headers())
    assert resp.status_code == 204

    counts_after = _run(_session_counts())
    assert counts_after == (0, 0, 0)


# ---------------------------------------------------------------------------
# MCP discovery failure -> unhealthy status
# ---------------------------------------------------------------------------

def test_mcp_discovery_failure_marks_unhealthy(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from skill_registry.handlers.tool.mcp import MCPToolHandler

    async def failing_discover(self, config, secrets, extra):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(MCPToolHandler, "discover", failing_discover)

    resp = client.post("/resources", headers=_auth_headers(), json={
        "type": "tool",
        "subtype": "mcp",
        "name": "Broken MCP",
        "config": {"url": "http://broken.example.com", "transport": "streamable_http"},
    })

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "unhealthy"
    assert "connection refused" in (body.get("status_message") or "")


# ---------------------------------------------------------------------------
# Upload OpenAPI spec
# ---------------------------------------------------------------------------

def test_upload_openapi_spec(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    from skill_registry.handlers.tool.openapi import OpenAPIToolHandler

    # Make initial discovery fail so we test the upload fallback
    async def failing_discover(self, config, secrets, extra):
        raise RuntimeError("spec fetch failed")

    monkeypatch.setattr(OpenAPIToolHandler, "discover", failing_discover)

    create_resp = client.post("/resources", headers=_auth_headers(), json={
        "type": "tool",
        "subtype": "http",
        "name": "Upload Later",
        "config": {"url": "http://example.com/missing"},
    })
    assert create_resp.status_code == 200
    assert create_resp.json()["status"] == "unhealthy"
    resource_id = create_resp.json()["id"]

    # Upload a spec file
    spec_yaml = b"paths:\n  /status:\n    get:\n      operationId: checkStatus\n      summary: Check status\n"
    upload_resp = client.post(
        f"/resources/{resource_id}/upload-openapi",
        headers=_auth_headers(),
        files={"file": ("openapi.yaml", spec_yaml, "application/yaml")},
    )
    assert upload_resp.status_code == 200
    body = upload_resp.json()
    assert body["status"] == "healthy"

    # Verify tools were discovered from upload
    tools_resp = client.get(f"/resources/{resource_id}/tools")
    tool_keys = [t["tool_key"] for t in tools_resp.json()]
    assert "get:/status" in tool_keys


# ---------------------------------------------------------------------------
# Health logs endpoint
# ---------------------------------------------------------------------------

def test_health_logs_endpoint(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    from skill_registry.handlers.tool.mcp import MCPToolHandler

    async def fake_discover(self, config, secrets, extra):
        return [{"tool_key": "echo", "name": "echo"}]

    monkeypatch.setattr(MCPToolHandler, "discover", fake_discover)

    create_resp = client.post("/resources", headers=_auth_headers(), json={
        "type": "tool",
        "subtype": "mcp",
        "name": "Logs MCP",
        "config": {"url": "http://example.com/logs", "transport": "streamable_http"},
    })
    resource_id = create_resp.json()["id"]

    resp = client.get(f"/resources/{resource_id}/health-logs")
    assert resp.status_code == 200
    logs = resp.json()
    # Discovery success should have recorded at least one health log
    assert len(logs) >= 1
    assert logs[0]["resource_id"] == resource_id
    assert logs[0]["status"] in ("healthy", "unhealthy")

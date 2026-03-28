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
from skill_registry.providers.base import DiscoveredTool
from skill_registry.providers.dify import DifyProvider
from skill_registry.providers.mcp import MCPProvider
from skill_registry.tool_models import HealthCheckLog, Tool, ToolProvider


class _DummyWatcher:
    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None


def _run(coro):
    return asyncio.run(coro)


async def _session_counts() -> tuple[int, int, int]:
    async with database.async_session_factory() as session:
        provider_count = len((await session.exec(select(ToolProvider))).all())
        tool_count = len((await session.exec(select(Tool))).all())
        log_count = len((await session.exec(select(HealthCheckLog))).all())
    return provider_count, tool_count, log_count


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

    @app.get("/service-v2/openapi.json")
    async def get_service_v2_openapi():
        return JSONResponse(state["spec"])

    return app, state


def _patch_openapi_async_client(
    monkeypatch: pytest.MonkeyPatch,
    service_app: FastAPI,
) -> None:
    import skill_registry.providers.openapi as openapi_provider_module

    original_async_client = openapi_provider_module.httpx.AsyncClient

    def factory(*args: Any, timeout: httpx.Timeout | None = None, **kwargs: Any) -> httpx.AsyncClient:
        return original_async_client(
            transport=httpx.ASGITransport(app=service_app),
            base_url="http://openapi.test",
            timeout=timeout,
        )

    monkeypatch.setattr(openapi_provider_module.httpx, "AsyncClient", factory)


def _auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer test-api-key"}


def test_register_mcp_provider(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    async def fake_discover(self, provider: ToolProvider) -> list[DiscoveredTool]:
        assert provider.normalized_url == "http://example.com/mcp"
        return [
            DiscoveredTool(
                tool_key="echo",
                name="echo",
                description="Echo input",
                input_schema={"type": "object", "properties": {"text": {"type": "string"}}},
            )
        ]

    monkeypatch.setattr(MCPProvider, "discover_tools", fake_discover)

    response = client.post(
        "/tools/providers",
        headers=_auth_headers(),
        json={
            "provider_type": "mcp",
            "name": "Echo MCP",
            "description": "MCP provider",
            "url": "http://EXAMPLE.com:80/mcp/",
            "tags": ["core", "mcp"],
            "config": {"transport": "streamable_http"},
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["provider_type"] == "mcp"
    assert body["normalized_url"] == "http://example.com/mcp"
    assert body["health_status"] == "healthy"

    detail = client.get(f"/tools/providers/{body['id']}")
    assert detail.status_code == 200
    assert detail.json()["tools"][0]["tool_key"] == "echo"


def test_register_openapi_provider(client: TestClient, monkeypatch: pytest.MonkeyPatch, openapi_service):
    service_app, _state = openapi_service
    _patch_openapi_async_client(monkeypatch, service_app)

    response = client.post(
        "/tools/providers",
        headers=_auth_headers(),
        json={
            "provider_type": "openapi",
            "name": "OpenAPI Service",
            "description": "HTTP tools",
            "url": "http://openapi.test/service/",
            "tags": ["http"],
            "config": {},
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["provider_type"] == "openapi"
    assert body["normalized_url"] == "http://openapi.test/service"
    assert body["health_status"] == "healthy"

    detail = client.get(f"/tools/providers/{body['id']}")
    assert detail.status_code == 200
    detail_body = detail.json()
    assert [tool["tool_key"] for tool in detail_body["tools"]] == ["get:/users"]
    assert json.loads(detail_body["tools"][0]["extra_json"]) == {
        "method": "GET",
        "path": "/users",
        "operation_id": "listUsers",
    }


def test_list_providers(client: TestClient, monkeypatch: pytest.MonkeyPatch, openapi_service):
    service_app, _state = openapi_service
    _patch_openapi_async_client(monkeypatch, service_app)

    async def fake_discover(self, provider: ToolProvider) -> list[DiscoveredTool]:
        return [DiscoveredTool(tool_key="echo", name="echo")]

    monkeypatch.setattr(MCPProvider, "discover_tools", fake_discover)

    client.post(
        "/tools/providers",
        headers=_auth_headers(),
        json={
            "provider_type": "mcp",
            "name": "MCP One",
            "description": "",
            "url": "http://example.com/mcp",
            "tags": [],
            "config": {"transport": "streamable_http"},
        },
    )
    client.post(
        "/tools/providers",
        headers=_auth_headers(),
        json={
            "provider_type": "openapi",
            "name": "HTTP One",
            "description": "",
            "url": "http://openapi.test/service",
            "tags": [],
            "config": {},
        },
    )

    response = client.get("/tools/providers")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert [provider["provider_type"] for provider in body["providers"]] == ["mcp", "openapi"]
    assert [provider["tool_count"] for provider in body["providers"]] == [1, 1]


def test_get_provider_detail_masks_secrets(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    async def fake_discover(self, provider: ToolProvider) -> list[DiscoveredTool]:
        return [DiscoveredTool(tool_key="default", name="chat", description="Dify tool")]

    monkeypatch.setattr(DifyProvider, "discover_tools", fake_discover)

    create = client.post(
        "/tools/providers",
        headers=_auth_headers(),
        json={
            "provider_type": "dify",
            "name": "Dify App",
            "description": "assistant",
            "url": "https://dify.example.com/",
            "tags": ["ai"],
            "config": {"app_api_key": "app-secret-1234567890"},
        },
    )
    provider_id = create.json()["id"]

    response = client.get(f"/tools/providers/{provider_id}")

    assert response.status_code == 200
    body = response.json()
    assert "app-secret-1234567890" not in body["secrets_json"]
    assert "app-****7890" in body["secrets_json"]


def test_get_provider_detail_fully_masks_short_secrets(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    async def fake_discover(self, provider: ToolProvider) -> list[DiscoveredTool]:
        return [DiscoveredTool(tool_key="default", name="chat", description="Dify tool")]

    monkeypatch.setattr(DifyProvider, "discover_tools", fake_discover)

    create = client.post(
        "/tools/providers",
        headers=_auth_headers(),
        json={
            "provider_type": "dify",
            "name": "Short Secret",
            "description": "assistant",
            "url": "https://dify.example.com/",
            "tags": ["ai"],
            "config": {"app_api_key": "abcd1234"},
        },
    )
    provider_id = create.json()["id"]

    response = client.get(f"/tools/providers/{provider_id}")

    assert response.status_code == 200
    body = response.json()
    assert "abcd1234" not in body["secrets_json"]
    assert body["secrets_json"] == '{"app_api_key": "****"}'


def test_delete_provider_cascades(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    async def fake_discover(self, provider: ToolProvider) -> list[DiscoveredTool]:
        return [DiscoveredTool(tool_key="echo", name="echo")]

    monkeypatch.setattr(MCPProvider, "discover_tools", fake_discover)

    create = client.post(
        "/tools/providers",
        headers=_auth_headers(),
        json={
            "provider_type": "mcp",
            "name": "Delete Me",
            "description": "",
            "url": "http://example.com/delete-me",
            "tags": [],
            "config": {"transport": "streamable_http"},
        },
    )
    provider_id = create.json()["id"]

    assert _run(_session_counts()) == (1, 1, 1)

    response = client.delete(f"/tools/providers/{provider_id}", headers=_auth_headers())

    assert response.status_code == 204
    assert _run(_session_counts()) == (0, 0, 0)


def test_refresh_provider(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    results = iter(
        [
            [DiscoveredTool(tool_key="echo", name="echo")],
            [DiscoveredTool(tool_key="search", name="search", description="Updated")],
        ]
    )

    async def fake_discover(self, provider: ToolProvider) -> list[DiscoveredTool]:
        return next(results)

    monkeypatch.setattr(MCPProvider, "discover_tools", fake_discover)

    create = client.post(
        "/tools/providers",
        headers=_auth_headers(),
        json={
            "provider_type": "mcp",
            "name": "Refresh Me",
            "description": "",
            "url": "http://example.com/refresh",
            "tags": [],
            "config": {"transport": "streamable_http"},
        },
    )
    provider_id = create.json()["id"]

    refresh = client.post(f"/tools/providers/{provider_id}/refresh", headers=_auth_headers())
    assert refresh.status_code == 200
    assert refresh.json()["health_status"] == "healthy"

    detail = client.get(f"/tools/providers/{provider_id}")
    assert [tool["tool_key"] for tool in detail.json()["tools"]] == ["search"]
    assert len(detail.json()["health_check_logs"]) == 2


def test_duplicate_url_registration_updates_existing_record(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    openapi_service,
):
    service_app, state = openapi_service
    _patch_openapi_async_client(monkeypatch, service_app)

    first = client.post(
        "/tools/providers",
        headers=_auth_headers(),
        json={
            "provider_type": "openapi",
            "name": "Users API",
            "description": "v1",
            "url": "http://openapi.test/service/",
            "tags": ["v1"],
            "config": {},
        },
    )
    first_id = first.json()["id"]

    state["spec"] = {
        "paths": {
            "/users": {
                "get": {"operationId": "listUsers", "summary": "List users"},
                "post": {"operationId": "createUser", "summary": "Create user"},
            }
        }
    }

    second = client.post(
        "/tools/providers",
        headers=_auth_headers(),
        json={
            "provider_type": "openapi",
            "name": "Users API Updated",
            "description": "v2",
            "url": "http://OPENAPI.test:80/service/openapi.json",
            "tags": ["v2"],
            "config": {},
        },
    )

    assert second.status_code == 200
    assert second.json()["id"] == first_id
    assert _run(_session_counts())[0] == 1

    detail = client.get(f"/tools/providers/{first_id}")
    body = detail.json()
    assert body["name"] == "Users API Updated"
    assert [tool["tool_key"] for tool in body["tools"]] == ["get:/users", "post:/users"]


def test_upload_openapi_spec_after_failed_discovery(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    async def failing_discover(self, provider: ToolProvider) -> list[DiscoveredTool]:
        raise RuntimeError("spec fetch failed")

    monkeypatch.setattr("skill_registry.providers.openapi.OpenAPIProvider.discover_tools", failing_discover)

    create = client.post(
        "/tools/providers",
        headers=_auth_headers(),
        json={
            "provider_type": "openapi",
            "name": "Upload Later",
            "description": "",
            "url": "http://openapi.test/missing",
            "tags": [],
            "config": {},
        },
    )

    assert create.status_code == 200
    assert create.json()["health_status"] == "unhealthy"
    provider_id = create.json()["id"]

    upload = client.post(
        f"/tools/providers/{provider_id}/upload-openapi",
        headers=_auth_headers(),
        files={
            "file": (
                "openapi.yaml",
                b"paths:\n  /status:\n    get:\n      operationId: checkStatus\n      summary: Check status\n",
                "application/yaml",
            )
        },
    )

    assert upload.status_code == 200
    body = upload.json()
    assert body["health_status"] == "healthy"
    assert [tool["tool_key"] for tool in body["tools"]] == ["get:/status"]

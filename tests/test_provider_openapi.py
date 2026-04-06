"""Tests for the OpenAPI handler discovery/parsing (skill_registry.handlers.tool.openapi)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from skill_registry.handlers.tool.openapi import OpenAPIToolHandler


# ---------------------------------------------------------------------------
# Fake HTTP helpers
# ---------------------------------------------------------------------------

class FakeResponse:
    def __init__(
        self,
        *,
        text: str = "{}",
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.text = text
        self.status_code = status_code
        self.headers = headers or {"content-type": "application/json"}
        self.request = httpx.Request("GET", "https://example.com")

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=self.request,
                response=httpx.Response(self.status_code, request=self.request),
            )


class FakeAsyncClient:
    def __init__(
        self,
        *,
        timeout: httpx.Timeout | None = None,
        headers: dict[str, str] | None = None,
        responses: list[FakeResponse] | None = None,
        error: Exception | None = None,
        calls: list[tuple[str, dict[str, str] | None]] | None = None,
    ) -> None:
        self.timeout = timeout
        self.headers = headers
        self._responses = responses or []
        self._error = error
        self._calls = calls if calls is not None else []

    async def __aenter__(self) -> FakeAsyncClient:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    async def get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> FakeResponse:
        merged_headers = dict(self.headers or {})
        if headers:
            merged_headers.update(headers)
        self._calls.append((url, merged_headers or None))
        if self._error is not None:
            raise self._error
        if not self._responses:
            raise AssertionError("No fake response configured")
        return self._responses.pop(0)


def patch_async_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    responses: list[FakeResponse] | None = None,
    error: Exception | None = None,
) -> tuple[list[FakeAsyncClient], list[tuple[str, dict[str, str] | None]]]:
    import skill_registry.handlers.tool.openapi as openapi_handler_module

    created_clients: list[FakeAsyncClient] = []
    calls: list[tuple[str, dict[str, str] | None]] = []

    def _factory(
        *,
        timeout: httpx.Timeout | None = None,
        headers: dict[str, str] | None = None,
    ) -> FakeAsyncClient:
        client = FakeAsyncClient(
            timeout=timeout,
            headers=headers,
            responses=responses,
            error=error,
            calls=calls,
        )
        created_clients.append(client)
        return client

    monkeypatch.setattr(openapi_handler_module.httpx, "AsyncClient", _factory)
    return created_clients, calls


# ---------------------------------------------------------------------------
# discover() resolves OpenAPI URL correctly
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("url", "expected_url", "body", "content_type"),
    [
        (
            "https://example.com/openapi.json",
            "https://example.com/openapi.json",
            json.dumps({"paths": {}}),
            "application/json",
        ),
        (
            "https://example.com/service",
            "https://example.com/service/openapi.json",
            "paths: {}\n",
            "application/yaml",
        ),
    ],
)
async def test_discover_resolves_openapi_url(
    monkeypatch: pytest.MonkeyPatch,
    url: str,
    expected_url: str,
    body: str,
    content_type: str,
):
    clients, calls = patch_async_client(
        monkeypatch,
        responses=[FakeResponse(text=body, headers={"content-type": content_type})],
    )

    handler = OpenAPIToolHandler()
    config = {"url": url}
    discovered = await handler.discover(config, {}, {})

    assert discovered == []
    assert calls == [(expected_url, {"User-Agent": "BladeHub/1.0"})]


# ---------------------------------------------------------------------------
# discover() parses multiple operations with names
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_discover_parses_multiple_operations_and_names(monkeypatch: pytest.MonkeyPatch):
    spec = {
        "paths": {
            "/api/users": {
                "get": {
                    "summary": "List users",
                },
                "post": {
                    "operationId": "createUser",
                    "description": "Create a user",
                },
            },
            "/api/users/{user_id}": {
                "delete": {
                    "summary": "Delete user",
                }
            },
        }
    }
    _clients, calls = patch_async_client(
        monkeypatch,
        responses=[FakeResponse(text=json.dumps(spec))],
    )

    handler = OpenAPIToolHandler()
    config = {"url": "https://example.com/api"}
    discovered = await handler.discover(config, {}, {})

    assert calls == [("https://example.com/api/openapi.json", {"User-Agent": "BladeHub/1.0"})]
    assert [(t["tool_key"], t["name"], t["description"]) for t in discovered] == [
        ("get:/api/users", "get_api_users", "List users"),
        ("post:/api/users", "createUser", "Create a user"),
        ("delete:/api/users/{user_id}", "delete_api_users_user_id", "Delete user"),
    ]
    assert [t["extra"] for t in discovered] == [
        {"method": "GET", "path": "/api/users"},
        {"method": "POST", "path": "/api/users", "operation_id": "createUser"},
        {"method": "DELETE", "path": "/api/users/{user_id}"},
    ]


# ---------------------------------------------------------------------------
# discover() builds input schema from parameters and request body
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_discover_builds_input_schema_from_parameters_and_request_body(
    monkeypatch: pytest.MonkeyPatch,
):
    spec = {
        "components": {
            "schemas": {
                "CreateUserRequest": {
                    "type": "object",
                    "properties": {
                        "email": {"type": "string"},
                        "age": {"type": "integer"},
                    },
                    "required": ["email"],
                }
            }
        },
        "paths": {
            "/api/users/{user_id}": {
                "parameters": [
                    {
                        "name": "user_id",
                        "in": "path",
                        "required": True,
                        "schema": {"type": "string"},
                    }
                ],
                "post": {
                    "parameters": [
                        {
                            "name": "limit",
                            "in": "query",
                            "schema": {"type": "integer"},
                        },
                        {
                            "name": "X-Trace-Id",
                            "in": "header",
                            "description": "Trace identifier",
                            "schema": {"type": "string"},
                        },
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "$ref": "#/components/schemas/CreateUserRequest",
                                }
                            }
                        },
                    },
                },
            }
        },
    }
    patch_async_client(
        monkeypatch,
        responses=[FakeResponse(text=json.dumps(spec))],
    )

    handler = OpenAPIToolHandler()
    config = {"url": "https://example.com"}
    discovered = await handler.discover(config, {}, {})

    assert len(discovered) == 1
    assert discovered[0]["input_schema"] == {
        "type": "object",
        "properties": {
            "user_id": {"type": "string"},
            "limit": {"type": "integer"},
            "X-Trace-Id": {"type": "string", "description": "Trace identifier"},
            "body": {
                "type": "object",
                "properties": {
                    "email": {"type": "string"},
                    "age": {"type": "integer"},
                },
                "required": ["email"],
            },
        },
        "required": ["user_id", "body"],
    }


# ---------------------------------------------------------------------------
# test_connection() success
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_test_connection_success(monkeypatch: pytest.MonkeyPatch):
    clients, calls = patch_async_client(
        monkeypatch,
        responses=[FakeResponse(text=json.dumps({"paths": {}}))],
    )

    handler = OpenAPIToolHandler()
    config = {"url": "https://example.com/service"}
    result = await handler.test_connection(config, {})

    assert result.success is True
    assert result.latency_ms is not None
    assert calls == [("https://example.com/service/openapi.json", {"User-Agent": "BladeHub/1.0"})]


# ---------------------------------------------------------------------------
# test_connection() failure
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_test_connection_failure(monkeypatch: pytest.MonkeyPatch):
    error = httpx.ConnectError("connection failed")
    _clients, calls = patch_async_client(monkeypatch, error=error)

    handler = OpenAPIToolHandler()
    config = {"url": "https://example.com/openapi.yaml"}
    result = await handler.test_connection(config, {})

    assert result.success is False
    assert "connection failed" in result.message
    assert calls == [("https://example.com/openapi.yaml", {"User-Agent": "BladeHub/1.0"})]


# ---------------------------------------------------------------------------
# health_check() delegates to test_connection
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_health_check_success(monkeypatch: pytest.MonkeyPatch):
    clients, calls = patch_async_client(
        monkeypatch,
        responses=[FakeResponse(text=json.dumps({"paths": {}}))],
    )

    handler = OpenAPIToolHandler()
    config = {"url": "https://example.com/service"}
    assert await handler.health_check(config, {}, {}) is True
    assert calls == [("https://example.com/service/openapi.json", {"User-Agent": "BladeHub/1.0"})]


@pytest.mark.asyncio
async def test_health_check_failure(monkeypatch: pytest.MonkeyPatch):
    error = httpx.ConnectError("connection failed")
    _clients, calls = patch_async_client(monkeypatch, error=error)

    handler = OpenAPIToolHandler()
    config = {"url": "https://example.com/openapi.yaml"}
    assert await handler.health_check(config, {}, {}) is False


# ---------------------------------------------------------------------------
# parse_spec_from_upload
# ---------------------------------------------------------------------------

def test_parse_spec_from_upload_yaml():
    handler = OpenAPIToolHandler()
    yaml_content = """
paths:
  /health:
    get:
      operationId: checkHealth
      summary: Health check
"""
    spec, tools = handler.parse_spec_from_upload(yaml_content)

    assert "paths" in spec
    assert len(tools) == 1
    assert tools[0]["tool_key"] == "get:/health"
    assert tools[0]["name"] == "checkHealth"


def test_parse_spec_from_upload_json():
    handler = OpenAPIToolHandler()
    spec_json = json.dumps({
        "paths": {
            "/users": {
                "get": {"operationId": "listUsers", "summary": "List users"},
                "post": {"operationId": "createUser", "summary": "Create user"},
            }
        }
    })
    spec, tools = handler.parse_spec_from_upload(spec_json)

    assert len(tools) == 2
    assert {t["tool_key"] for t in tools} == {"get:/users", "post:/users"}


# ---------------------------------------------------------------------------
# Config validation
# ---------------------------------------------------------------------------

def test_validate_config_requires_url():
    handler = OpenAPIToolHandler()
    with pytest.raises(ValueError, match="url"):
        handler.validate_config({})


def test_validate_config_accepts_valid_config():
    handler = OpenAPIToolHandler()
    handler.validate_config({"url": "https://api.example.com"})


# ---------------------------------------------------------------------------
# Handler identity
# ---------------------------------------------------------------------------

def test_handler_identity():
    handler = OpenAPIToolHandler()
    assert handler.type_key == "tool"
    assert handler.subtype == "http"
    assert handler.driver is None
    action_keys = {a.key for a in handler.list_actions()}
    assert "test_connection" in action_keys
    assert "discover" in action_keys
    assert "upload_spec" in action_keys
    assert "endpoint_test" in action_keys

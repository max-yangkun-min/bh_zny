from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from skill_registry.config import settings
from skill_registry.providers import get_provider


def make_provider(url: str, openapi_url: str | None = None) -> SimpleNamespace:
    config: dict[str, Any] = {}
    if openapi_url is not None:
        config["openapi_url"] = openapi_url
    return SimpleNamespace(
        normalized_url=url,
        config_json=json.dumps(config),
    )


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
    import skill_registry.providers.openapi as openapi_provider_module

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

    monkeypatch.setattr(openapi_provider_module.httpx, "AsyncClient", _factory)
    return created_clients, calls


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
async def test_discover_tools_resolves_openapi_url(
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

    provider = get_provider("openapi")
    discovered = await provider.discover_tools(make_provider(url))

    assert discovered == []
    assert calls == [(expected_url, {"User-Agent": "BladeHub/1.0"})]
    assert clients[0].timeout.connect == settings.health_check_timeout


@pytest.mark.asyncio
async def test_discover_tools_parses_multiple_operations_and_names(monkeypatch: pytest.MonkeyPatch):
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

    provider = get_provider("openapi")
    discovered = await provider.discover_tools(make_provider("https://example.com/api"))

    assert calls == [("https://example.com/api/openapi.json", {"User-Agent": "BladeHub/1.0"})]
    assert [(tool.tool_key, tool.name, tool.description) for tool in discovered] == [
        ("get:/api/users", "get_api_users", "List users"),
        ("post:/api/users", "createUser", "Create a user"),
        ("delete:/api/users/{user_id}", "delete_api_users_user_id", "Delete user"),
    ]
    assert [tool.extra for tool in discovered] == [
        {"method": "GET", "path": "/api/users"},
        {"method": "POST", "path": "/api/users", "operation_id": "createUser"},
        {"method": "DELETE", "path": "/api/users/{user_id}"},
    ]


@pytest.mark.asyncio
async def test_discover_tools_builds_input_schema_from_parameters_and_request_body(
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

    provider = get_provider("openapi")
    discovered = await provider.discover_tools(make_provider("https://example.com"))

    assert len(discovered) == 1
    assert discovered[0].input_schema == {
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


@pytest.mark.asyncio
async def test_health_check_success(monkeypatch: pytest.MonkeyPatch):
    clients, calls = patch_async_client(
        monkeypatch,
        responses=[FakeResponse(text=json.dumps({"paths": {}}))],
    )
    monkeypatch.setattr(settings, "health_check_timeout", 7)

    provider = get_provider("openapi")

    assert await provider.health_check(make_provider("https://example.com/service")) is True
    assert calls == [("https://example.com/service/openapi.json", {"User-Agent": "BladeHub/1.0"})]
    assert clients[0].timeout.connect == 7


@pytest.mark.asyncio
async def test_health_check_failure(monkeypatch: pytest.MonkeyPatch):
    error = httpx.ConnectError("connection failed")
    _clients, calls = patch_async_client(monkeypatch, error=error)

    provider = get_provider("openapi")

    assert await provider.health_check(make_provider("https://example.com/openapi.yaml")) is False
    assert calls == [("https://example.com/openapi.yaml", {"User-Agent": "BladeHub/1.0"})]

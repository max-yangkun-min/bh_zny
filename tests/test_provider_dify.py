from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from skill_registry.config import settings
from skill_registry.providers import get_provider


def make_provider(
    *,
    url: str = "https://dify.example.com",
    app_api_key: str = "app-secret-key",
    config: dict[str, Any] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        normalized_url=url,
        name="Dify App",
        description="Fallback description",
        config_json=json.dumps(config or {}),
        secrets_json=json.dumps({"app_api_key": app_api_key}),
    )


class FakeResponse:
    def __init__(
        self,
        *,
        method: str,
        url: str,
        text: str = "{}",
        status_code: int = 200,
    ) -> None:
        self.text = text
        self.status_code = status_code
        self.request = httpx.Request(method, url)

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
        responses: dict[str, list[FakeResponse]] | None = None,
        error: Exception | None = None,
        calls: list[tuple[str, str, dict[str, str] | None]] | None = None,
    ) -> None:
        self.timeout = timeout
        self._responses = responses or {}
        self._error = error
        self._calls = calls if calls is not None else []

    async def __aenter__(self) -> FakeAsyncClient:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> FakeResponse:
        assert not kwargs
        self._calls.append((method, url, headers))
        if self._error is not None:
            raise self._error
        method_responses = self._responses.get(method, [])
        if not method_responses:
            raise AssertionError(f"No fake response configured for {method}")
        return method_responses.pop(0)


def patch_async_client(
    monkeypatch: pytest.MonkeyPatch,
    *,
    responses: dict[str, list[FakeResponse]] | None = None,
    error: Exception | None = None,
) -> tuple[list[FakeAsyncClient], list[tuple[str, str, dict[str, str] | None]]]:
    import skill_registry.providers.dify as dify_provider_module

    created_clients: list[FakeAsyncClient] = []
    calls: list[tuple[str, str, dict[str, str] | None]] = []

    def _factory(*, timeout: httpx.Timeout | None = None, **kwargs: Any) -> FakeAsyncClient:
        assert not kwargs
        client = FakeAsyncClient(timeout=timeout, responses=responses, error=error, calls=calls)
        created_clients.append(client)
        return client

    monkeypatch.setattr(dify_provider_module.httpx, "AsyncClient", _factory)
    return created_clients, calls


@pytest.mark.asyncio
async def test_discover_tools_success(monkeypatch: pytest.MonkeyPatch):
    info = {
        "name": "Support Assistant",
        "description": "Handles support tickets",
        "mode": "workflow",
    }
    parameters = {
        "user_input_form": [
            {
                "text-input": {
                    "label": "Question",
                    "variable": "query",
                    "required": True,
                    "default": "",
                }
            }
        ]
    }
    clients, calls = patch_async_client(
        monkeypatch,
        responses={
            "GET": [
                FakeResponse(
                    method="GET",
                    url="https://dify.example.com/v1/info",
                    text=json.dumps(info),
                ),
                FakeResponse(
                    method="GET",
                    url="https://dify.example.com/v1/parameters",
                    text=json.dumps(parameters),
                ),
            ]
        },
    )

    provider = get_provider("dify")
    record = make_provider()
    discovered = await provider.discover_tools(record)

    assert len(discovered) == 1
    assert discovered[0].tool_key == "default"
    assert discovered[0].name == "Support Assistant"
    assert discovered[0].description == "Handles support tickets"
    assert discovered[0].input_schema == {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "title": "Question",
                "default": "",
            }
        },
        "required": ["query"],
    }
    assert discovered[0].extra == {}
    assert json.loads(record.config_json) == {
        "app_name": "Support Assistant",
        "app_description": "Handles support tickets",
        "app_mode": "workflow",
        "response_modes": ["blocking", "streaming"],
    }
    assert calls == [
        (
            "GET",
            "https://dify.example.com/v1/info",
            {"Authorization": "Bearer app-secret-key"},
        ),
        (
            "GET",
            "https://dify.example.com/v1/parameters",
            {"Authorization": "Bearer app-secret-key"},
        ),
    ]
    assert clients[0].timeout.connect == settings.health_check_timeout


@pytest.mark.asyncio
async def test_discover_tools_falls_back_when_api_fails(monkeypatch: pytest.MonkeyPatch):
    clients, calls = patch_async_client(
        monkeypatch,
        responses={
            "GET": [
                FakeResponse(
                    method="GET",
                    url="https://dify.example.com/v1/info",
                    text=json.dumps(
                        {
                            "name": "Support Assistant",
                            "description": "Handles support tickets",
                            "mode": "workflow",
                        }
                    ),
                ),
                FakeResponse(
                    method="GET",
                    url="https://dify.example.com/v1/parameters",
                    status_code=500,
                    text='{"error":"internal"}',
                ),
            ]
        },
    )

    provider = get_provider("dify")
    record = make_provider()
    discovered = await provider.discover_tools(record)

    assert len(discovered) == 1
    assert discovered[0].tool_key == "default"
    assert discovered[0].name == "Dify App"
    assert discovered[0].description == "Fallback description"
    assert discovered[0].input_schema == {}
    assert calls == [
        (
            "GET",
            "https://dify.example.com/v1/info",
            {"Authorization": "Bearer app-secret-key"},
        ),
        (
            "GET",
            "https://dify.example.com/v1/parameters",
            {"Authorization": "Bearer app-secret-key"},
        ),
    ]
    assert clients[0].timeout.connect == settings.health_check_timeout


def test_input_form_to_json_schema_conversion():
    provider = get_provider("dify")

    schema = provider._build_input_schema(
        [
            {
                "text-input": {
                    "label": "Topic",
                    "variable": "topic",
                    "required": True,
                    "default": "billing",
                    "description": "Issue topic",
                }
            },
            {
                "number": {
                    "label": "Priority",
                    "variable": "priority",
                    "default": 3,
                }
            },
            {
                "checkbox": {
                    "label": "Urgent",
                    "variable": "urgent",
                    "default": False,
                }
            },
            {
                "select": {
                    "label": "Channel",
                    "variable": "channel",
                    "options": [
                        {"label": "Email", "value": "email"},
                        {"label": "Chat", "value": "chat"},
                    ],
                    "default": "email",
                }
            },
        ]
    )

    assert schema == {
        "type": "object",
        "properties": {
            "topic": {
                "type": "string",
                "title": "Topic",
                "description": "Issue topic",
                "default": "billing",
            },
            "priority": {
                "type": "number",
                "title": "Priority",
                "default": 3,
            },
            "urgent": {
                "type": "boolean",
                "title": "Urgent",
                "default": False,
            },
            "channel": {
                "type": "string",
                "title": "Channel",
                "enum": ["email", "chat"],
                "default": "email",
            },
        },
        "required": ["topic"],
    }


@pytest.mark.asyncio
async def test_health_check_success(monkeypatch: pytest.MonkeyPatch):
    clients, calls = patch_async_client(
        monkeypatch,
        responses={
            "GET": [
                FakeResponse(
                    method="GET",
                    url="https://dify.example.com/v1/info",
                    text='{"name":"Support Assistant"}',
                )
            ]
        },
    )
    monkeypatch.setattr(settings, "health_check_timeout", 7)

    provider = get_provider("dify")

    assert await provider.health_check(make_provider()) is True
    assert calls == [
        (
            "GET",
            "https://dify.example.com/v1/info",
            {"Authorization": "Bearer app-secret-key"},
        )
    ]
    assert clients[0].timeout.connect == 7


@pytest.mark.asyncio
async def test_health_check_failure(monkeypatch: pytest.MonkeyPatch):
    error = httpx.ConnectError(
        "connection failed",
        request=httpx.Request("GET", "https://dify.example.com/v1/info"),
    )
    _clients, calls = patch_async_client(monkeypatch, error=error)

    provider = get_provider("dify")

    assert await provider.health_check(make_provider()) is False
    assert calls == [
        (
            "GET",
            "https://dify.example.com/v1/info",
            {"Authorization": "Bearer app-secret-key"},
        )
    ]

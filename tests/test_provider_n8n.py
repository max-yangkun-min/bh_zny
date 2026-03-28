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
    webhook_url: str = "https://n8n.example.com/webhook/test-path",
    http_method: str = "POST",
    instance_url: str | None = None,
    api_key: str | None = None,
) -> SimpleNamespace:
    config: dict[str, Any] = {
        "webhook_url": webhook_url,
        "http_method": http_method,
    }
    if instance_url is not None:
        config["instance_url"] = instance_url

    secrets: dict[str, Any] = {}
    if api_key is not None:
        secrets["api_key"] = api_key

    return SimpleNamespace(
        normalized_url=webhook_url,
        name="N8N Workflow",
        description="Run an n8n workflow",
        config_json=json.dumps(config),
        secrets_json=json.dumps(secrets),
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
    import skill_registry.providers.n8n as n8n_provider_module

    created_clients: list[FakeAsyncClient] = []
    calls: list[tuple[str, str, dict[str, str] | None]] = []

    def _factory(
        *,
        timeout: httpx.Timeout | None = None,
        headers: dict[str, str] | None = None,
    ) -> FakeAsyncClient:
        assert headers is None
        client = FakeAsyncClient(timeout=timeout, responses=responses, error=error, calls=calls)
        created_clients.append(client)
        return client

    monkeypatch.setattr(n8n_provider_module.httpx, "AsyncClient", _factory)
    return created_clients, calls


@pytest.mark.asyncio
async def test_discover_tools_creates_single_default_tool():
    provider = get_provider("n8n")
    discovered = await provider.discover_tools(make_provider())

    assert len(discovered) == 1
    assert discovered[0].tool_key == "default"
    assert discovered[0].name == "N8N Workflow"
    assert discovered[0].description == "Run an n8n workflow"
    assert discovered[0].input_schema == {}
    assert discovered[0].extra == {}


@pytest.mark.asyncio
async def test_health_check_with_api_key_uses_n8n_api(monkeypatch: pytest.MonkeyPatch):
    workflows = {
        "data": [
            {
                "id": "wf-1",
                "active": True,
                "nodes": [
                    {
                        "type": "n8n-nodes-base.webhook",
                        "parameters": {"path": "test-path", "httpMethod": "POST"},
                    }
                ],
            }
        ]
    }
    clients, calls = patch_async_client(
        monkeypatch,
        responses={
            "GET": [
                FakeResponse(
                    method="GET",
                    url="https://n8n.example.com/api/v1/workflows",
                    text=json.dumps(workflows),
                )
            ]
        },
    )

    provider = get_provider("n8n")
    result = await provider.health_check(
        make_provider(instance_url="https://n8n.example.com", api_key="secret-key")
    )

    assert result is True
    assert calls == [
        (
            "GET",
            "https://n8n.example.com/api/v1/workflows",
            {
                "User-Agent": "BladeHub/1.0",
                "X-N8N-API-KEY": "secret-key",
            },
        )
    ]
    assert clients[0].timeout.connect == settings.health_check_timeout


@pytest.mark.asyncio
async def test_health_check_without_api_key_uses_options(monkeypatch: pytest.MonkeyPatch):
    webhook_url = "https://n8n.example.com/webhook/test-path"
    clients, calls = patch_async_client(
        monkeypatch,
        responses={
            "OPTIONS": [
                FakeResponse(method="OPTIONS", url=webhook_url, status_code=204),
            ]
        },
    )

    provider = get_provider("n8n")
    result = await provider.health_check(make_provider(webhook_url=webhook_url))

    assert result is True
    assert calls == [("OPTIONS", webhook_url, {"User-Agent": "BladeHub/1.0"})]
    assert clients[0].timeout.connect == settings.health_check_timeout


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider_kwargs", "responses", "error"),
    [
        (
            {"instance_url": "https://n8n.example.com", "api_key": "secret-key"},
            {
                "GET": [
                    FakeResponse(
                        method="GET",
                        url="https://n8n.example.com/api/v1/workflows",
                        text=json.dumps({"data": [{"id": "wf-1", "active": False}]}),
                    )
                ]
            },
            None,
        ),
        (
            {},
            None,
            httpx.ConnectError(
                "connection failed",
                request=httpx.Request("OPTIONS", "https://n8n.example.com/webhook/test-path"),
            ),
        ),
    ],
)
async def test_health_check_failure(
    monkeypatch: pytest.MonkeyPatch,
    provider_kwargs: dict[str, Any],
    responses: dict[str, list[FakeResponse]] | None,
    error: Exception | None,
):
    patch_async_client(monkeypatch, responses=responses, error=error)

    provider = get_provider("n8n")
    result = await provider.health_check(make_provider(**provider_kwargs))

    assert result is False

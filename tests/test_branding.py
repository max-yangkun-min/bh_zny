from __future__ import annotations

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from blade_hub.routers import branding


def _client(monkeypatch, handler) -> TestClient:
    real_init = httpx.AsyncClient.__init__

    def init_with_transport(self, *args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", init_with_transport)
    monkeypatch.setenv("BLADE_SERVICE_OAUTH_URL", "http://blade-oauth:19000")
    monkeypatch.setattr(branding.settings, "license_service_token", "bk-hub-test")
    app = FastAPI()
    app.include_router(branding.router, prefix="/api")
    return TestClient(app)


def test_public_branding_projects_hosted_logo_to_local_proxy(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert (
            str(request.url)
            == "http://blade-oauth:19000/api/v1/config/branding?service=hub"
        )
        return httpx.Response(
            200,
            json={"name": "能力平台", "theme": "green", "logo_asset_id": "logo-1"},
        )

    with _client(monkeypatch, handler) as client:
        response = client.get("/api/branding/public")

    assert response.status_code == 200
    assert response.json() == {
        "name": "能力平台",
        "theme": "green",
        "logo_url": "/api/branding/asset?asset_id=logo-1",
    }


def test_asset_proxy_uses_internal_api_and_service_key(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert (
            str(request.url) == "http://blade-oauth:19000/api/v1/internal/assets/logo-1"
        )
        assert request.headers["authorization"] == "Bearer bk-hub-test"
        return httpx.Response(
            200,
            content=b"<svg/>",
            headers={"content-type": "image/svg+xml", "etag": '"sha"'},
        )

    with _client(monkeypatch, handler) as client:
        response = client.get("/api/branding/asset?asset_id=logo-1")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/svg+xml"
    assert response.headers["etag"] == '"sha"'
    assert response.content == b"<svg/>"


def test_external_logo_is_not_sent_to_asset_proxy(monkeypatch) -> None:
    with _client(
        monkeypatch,
        lambda request: httpx.Response(
            200, json={"logo_url": "https://cdn.example/logo.svg"}
        ),
    ) as client:
        response = client.get("/api/branding/public")

    assert response.status_code == 200
    assert response.json()["logo_url"] == "https://cdn.example/logo.svg"

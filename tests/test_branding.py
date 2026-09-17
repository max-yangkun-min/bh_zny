from __future__ import annotations

from types import SimpleNamespace

import httpx
from blade_auth_client import Branding as SDKBranding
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


def test_public_branding_projects_hub_fields_and_assets(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert (
            str(request.url)
            == "http://blade-oauth:19000/api/v1/config/branding?service=hub"
        )
        return httpx.Response(
            200,
            json={
                "name": "能力平台",
                "subtitle": "工具中心",
                "theme": "green",
                "logo_asset_id": "logo-1",
                "favicon_asset_id": "favicon-1",
            },
        )

    with _client(monkeypatch, handler) as client:
        response = client.get("/api/branding/public")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "name": "能力平台",
        "subtitle": "工具中心",
        "theme": "green",
        "logo_url": "/api/branding/asset?asset_id=logo-1",
        "favicon_url": "/api/branding/asset?asset_id=favicon-1",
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


def test_builtin_relative_assets_stay_on_hub_origin(monkeypatch) -> None:
    with _client(
        monkeypatch,
        lambda request: httpx.Response(
            200,
            json={
                "logo_url": "/logo-light.png",
                "favicon_url": "/favicon.png",
            },
        ),
    ) as client:
        response = client.get("/api/branding/public")

    assert response.status_code == 200
    assert response.json()["logo_url"] == "/logo-light.png"
    assert response.json()["favicon_url"] == "/favicon.png"


def test_flat_user_config_prefers_hub_fields_and_normalizes_theme(monkeypatch) -> None:
    monkeypatch.setattr(branding.settings, "license_service_token", "bk-hub-test")

    projected = branding._hub_branding(
        {
            "hub.name": "用户能力平台",
            "branding.name": "旧品牌名",
            "hub.subtitle": "用户工具中心",
            "hub.logo_url": "/api/v1/assets/user-logo",
            "hub.favicon_url": "/api/v1/assets/user-favicon",
            "branding.theme": " NOT-A-THEME ",
        }
    )

    assert projected == {
        "name": "用户能力平台",
        "subtitle": "用户工具中心",
        "logo_url": "/api/branding/asset?asset_id=user-logo",
        "favicon_url": "/api/branding/asset?asset_id=user-favicon",
        "theme": "blue",
    }


def test_hosted_asset_without_service_key_falls_back_to_builtin(monkeypatch) -> None:
    monkeypatch.setattr(branding, "get_auth", lambda: None)
    monkeypatch.setattr(branding.settings, "license_service_token", "")

    projected = branding._hub_branding(
        {"logo_asset_id": "logo-1", "favicon_asset_id": "favicon-1"},
        projected=True,
    )

    assert projected["logo_url"] is None
    assert projected["favicon_url"] is None


def test_public_branding_uses_sdk_when_auth_is_configured(monkeypatch) -> None:
    class Assets:
        service = ""

        async def public_branding(self, service: str) -> SDKBranding:
            self.service = service
            return SDKBranding(
                name="SDK Hub",
                subtitle="SDK Center",
                logo_asset_id="sdk-logo",
                favicon_asset_id="sdk-favicon",
                theme="purple",
            )

    assets = Assets()
    auth = SimpleNamespace(
        assets=assets,
        config=SimpleNamespace(oauth=SimpleNamespace(service_key="bk-sdk")),
    )
    monkeypatch.setattr(branding, "get_auth", lambda: auth)
    app = FastAPI()
    app.include_router(branding.router, prefix="/api")

    with TestClient(app) as client:
        response = client.get("/api/branding/public")

    assert response.status_code == 200
    assert assets.service == "hub"
    assert response.json() == {
        "name": "SDK Hub",
        "subtitle": "SDK Center",
        "logo_url": "/api/branding/asset?asset_id=sdk-logo",
        "favicon_url": "/api/branding/asset?asset_id=sdk-favicon",
        "theme": "purple",
    }

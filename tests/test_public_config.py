from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
import respx
from blade_auth_client import (
    AssetForbiddenError,
    AssetNotFoundError,
    AssetTooLargeError,
    AssetUnavailableError,
)
from fastapi import FastAPI, status
from fastapi.testclient import TestClient

from blade_hub import public_config_service as public_config
from blade_hub.public_config_service import (
    PublicAsset,
    PublicAssetAccessError,
    PublicAssetNotFoundError,
    PublicAssetUnavailableError,
    PublicAssetView,
    PublicConfigView,
)
from blade_hub.routers import config


@pytest.fixture(autouse=True)
def _reset_public_config_state():
    public_config._reset_public_config_state_for_tests()
    yield
    public_config._reset_public_config_state_for_tests()


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(config.router, prefix="/api")
    return TestClient(app)


def _sdk_config(**overrides):
    values = {
        "version": 2,
        "values": {"name": "Blade Hub", "future": {"enabled": True}},
        "assets": {
            "logo_url": SimpleNamespace(id="logo-1", url=""),
            "local_icon": SimpleNamespace(id="", url="/local-icon.png"),
        },
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _auth(assets, *, mock: bool = False, service_key: str = "bk-hub"):
    return SimpleNamespace(
        assets=assets,
        config=SimpleNamespace(
            oauth=SimpleNamespace(
                mock=mock,
                service_key=service_key,
                internal_endpoint="http://blade-oauth:19000",
            )
        ),
    )


def test_public_config_route_preserves_dynamic_contract(monkeypatch) -> None:
    async def get_public_config() -> PublicConfigView:
        return PublicConfigView(
            version=3,
            values={"name": "My Hub", "future": {"enabled": True}},
            assets={
                "logo_url": PublicAssetView(url="/api/config/assets/logo_url?v=logo-1"),
                "optional": PublicAssetView(url=None),
            },
        )

    monkeypatch.setattr(
        config.public_config_service, "get_public_config", get_public_config
    )
    response = _client().get("/api/config")

    assert response.status_code == status.HTTP_200_OK
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "version": 3,
        "values": {"name": "My Hub", "future": {"enabled": True}},
        "assets": {
            "logo_url": {"url": "/api/config/assets/logo_url?v=logo-1"},
            "optional": {"url": None},
        },
    }


def test_public_asset_route_preserves_generic_content_type(monkeypatch) -> None:
    seen = {}

    async def get_public_asset(key: str, version: str | None) -> PublicAsset:
        seen.update(key=key, version=version)
        return PublicAsset(
            content=b"document",
            content_type="application/pdf",
            etag='"hash"',
            cache_control="private, max-age=31536000, immutable",
        )

    monkeypatch.setattr(
        config.public_config_service, "get_public_asset", get_public_asset
    )
    response = _client().get("/api/config/assets/help_document?v=document-1")

    assert seen == {"key": "help_document", "version": "document-1"}
    assert response.status_code == status.HTTP_200_OK
    assert response.content == b"document"
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["etag"] == '"hash"'
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-security-policy"].startswith("sandbox;")


@pytest.mark.parametrize(
    ("service_error", "expected_status"),
    [
        (PublicAssetNotFoundError("asset_not_found"), status.HTTP_404_NOT_FOUND),
        (
            PublicAssetAccessError("oauth_service_key_invalid"),
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ),
        (
            PublicAssetUnavailableError("asset_unavailable"),
            status.HTTP_502_BAD_GATEWAY,
        ),
    ],
)
def test_public_asset_route_maps_errors(
    monkeypatch, service_error: Exception, expected_status: int
) -> None:
    async def get_public_asset(_key: str, _version: str | None) -> PublicAsset:
        raise service_error

    monkeypatch.setattr(
        config.public_config_service, "get_public_asset", get_public_asset
    )
    response = _client().get("/api/config/assets/logo_url")

    assert response.status_code == expected_status
    assert response.json() == {"detail": str(service_error)}


def test_normalize_public_config_preserves_unknown_keys_and_assets() -> None:
    result = public_config._normalize_public_config(
        _sdk_config(
            values={"name": "My Hub", "future": [1, {"enabled": True}]},
            assets={"login_background": SimpleNamespace(id="background-1", url="")},
        )
    )

    assert result.version == 2
    assert result.values["future"] == [1, {"enabled": True}]
    assert result.assets["login_background"].id == "background-1"


def test_client_asset_urls_are_generated_without_known_key_list() -> None:
    hosted = public_config._client_asset_url(
        "new.resource", public_config.PublicAssetRef(id="asset-1", url=None)
    )
    assert hosted == "/api/config/assets/new.resource?v=asset-1"
    assert (
        public_config._client_asset_url(
            "local", public_config.PublicAssetRef(id=None, url="/local-image.webp")
        )
        == "/local-image.webp"
    )
    assert (
        public_config._client_asset_url(
            "cdn",
            public_config.PublicAssetRef(
                id=None, url="https://cdn.example/customer-logo.svg"
            ),
        )
        == "https://cdn.example/customer-logo.svg"
    )


@pytest.mark.asyncio
async def test_public_config_requests_hub_service_and_rewrites_every_asset(
    monkeypatch,
) -> None:
    seen: list[str] = []

    async def fetch_public_config(service: str):
        seen.append(service)
        return _sdk_config()

    monkeypatch.setattr(
        public_config,
        "get_auth",
        lambda: _auth(SimpleNamespace(public_config=fetch_public_config)),
    )

    result = await public_config.get_public_config()

    assert seen == ["hub"]
    assert result.values["future"] == {"enabled": True}
    assert result.assets["logo_url"].url.endswith("/logo_url?v=logo-1")
    assert result.assets["local_icon"].url == "/local-icon.png"


@pytest.mark.asyncio
async def test_public_config_failure_uses_last_known_good(monkeypatch) -> None:
    responses = [
        _sdk_config(values={"name": "Customer Hub"}),
        AssetUnavailableError("offline"),
    ]

    async def fetch_public_config(_service: str):
        result = responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(
        public_config,
        "get_auth",
        lambda: _auth(SimpleNamespace(public_config=fetch_public_config)),
    )

    first = await public_config.get_public_config()
    stale = await public_config.get_public_config()

    assert stale == first
    assert stale.values["name"] == "Customer Hub"


@pytest.mark.asyncio
async def test_public_config_without_oauth_returns_empty_manifest(monkeypatch) -> None:
    monkeypatch.setattr(public_config, "get_auth", lambda: None)
    monkeypatch.setattr(public_config, "optional_service_url", lambda _service: None)

    result = await public_config.get_public_config()

    assert result.version == 1
    assert result.values == {}
    assert result.assets == {}


@pytest.mark.asyncio
@respx.mock
async def test_public_config_uses_direct_oauth_when_auth_is_disabled(
    monkeypatch,
) -> None:
    monkeypatch.setattr(public_config, "get_auth", lambda: None)
    monkeypatch.setattr(
        public_config,
        "optional_service_url",
        lambda service: "http://blade-oauth:19000" if service == "oauth" else None,
    )
    route = respx.get("http://blade-oauth:19000/api/v1/config/public").mock(
        return_value=httpx.Response(
            200,
            json={
                "version": 4,
                "values": {"future": "kept"},
                "assets": {"logo_url": {"id": "logo-4", "url": ""}},
            },
        )
    )

    result = await public_config.get_public_config()

    assert route.called
    assert route.calls[0].request.url.params["service"] == "hub"
    assert result.version == 4
    assert result.values == {"future": "kept"}
    assert result.assets["logo_url"].url.endswith("?v=logo-4")


@pytest.mark.asyncio
async def test_asset_proxy_resolves_key_from_current_manifest(monkeypatch) -> None:
    async def load_public_config():
        return public_config.PublicConfigSource(
            version=2,
            values={},
            assets={
                "login_background": public_config.PublicAssetRef(
                    id="background-1", url=None
                )
            },
        )

    async def read_limited(asset_id: str, *, max_bytes: int):
        assert (asset_id, max_bytes) == (
            "background-1",
            public_config.MAX_PUBLIC_ASSET_BYTES,
        )
        return SimpleNamespace(
            content=b"plain text",
            meta=SimpleNamespace(content_type="text/plain; charset=utf-8", size=10),
            etag='"hash"',
        )

    monkeypatch.setattr(public_config, "_load_public_config", load_public_config)
    monkeypatch.setattr(
        public_config,
        "get_auth",
        lambda: _auth(SimpleNamespace(read_limited=read_limited)),
    )

    result = await public_config.get_public_asset("login_background", "background-1")

    assert result.content == b"plain text"
    assert result.content_type == "text/plain"
    assert result.etag == '"hash"'
    assert result.cache_control == public_config.IMMUTABLE_ASSET_CACHE_CONTROL


@pytest.mark.asyncio
@respx.mock
async def test_asset_proxy_uses_direct_service_key_without_auth_sdk(
    monkeypatch,
) -> None:
    async def load_public_config():
        return public_config.PublicConfigSource(
            version=1,
            values={},
            assets={"manual": public_config.PublicAssetRef(id="asset-1", url=None)},
        )

    monkeypatch.setattr(public_config, "_load_public_config", load_public_config)
    monkeypatch.setattr(public_config, "get_auth", lambda: None)
    monkeypatch.setattr(
        public_config,
        "optional_service_url",
        lambda service: "http://blade-oauth:19000" if service == "oauth" else None,
    )
    monkeypatch.setattr(public_config.settings, "license_service_token", "bk-direct")
    route = respx.get("http://blade-oauth:19000/api/v1/internal/assets/asset-1").mock(
        return_value=httpx.Response(
            200,
            content=b"manual",
            headers={"Content-Type": "application/pdf", "ETag": '"asset-hash"'},
        )
    )

    result = await public_config.get_public_asset("manual", "asset-1")

    assert route.calls[0].request.headers["authorization"] == "Bearer bk-direct"
    assert result.content == b"manual"
    assert result.content_type == "application/pdf"
    assert result.etag == '"asset-hash"'


@pytest.mark.asyncio
async def test_asset_proxy_rejects_unknown_key_and_stale_version(monkeypatch) -> None:
    async def load_public_config():
        return public_config.PublicConfigSource(
            version=1,
            values={},
            assets={"logo_url": public_config.PublicAssetRef(id="logo-1", url=None)},
        )

    monkeypatch.setattr(public_config, "_load_public_config", load_public_config)

    with pytest.raises(PublicAssetNotFoundError, match="asset_not_configured"):
        await public_config.get_public_asset("unknown")
    with pytest.raises(PublicAssetNotFoundError) as error:
        await public_config.get_public_asset("logo_url", "old-logo")
    assert error.value.code == "asset_version_not_current"
    assert error.value.headers == {"Cache-Control": "no-store"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sdk_error", "error_type", "expected_code"),
    [
        (AssetNotFoundError("missing"), PublicAssetNotFoundError, "asset_not_found"),
        (
            AssetForbiddenError("forbidden"),
            PublicAssetAccessError,
            "oauth_service_key_invalid",
        ),
        (
            AssetUnavailableError("offline"),
            PublicAssetUnavailableError,
            "asset_unavailable",
        ),
        (
            AssetTooLargeError("too large"),
            PublicAssetUnavailableError,
            "asset_too_large",
        ),
    ],
)
async def test_asset_sdk_errors_are_mapped(
    monkeypatch, sdk_error: Exception, error_type: type[Exception], expected_code: str
) -> None:
    async def load_public_config():
        return public_config.PublicConfigSource(
            version=1,
            values={},
            assets={"logo_url": public_config.PublicAssetRef(id="logo-1", url=None)},
        )

    async def read_limited(_asset_id: str, *, max_bytes: int):
        raise sdk_error

    monkeypatch.setattr(public_config, "_load_public_config", load_public_config)
    monkeypatch.setattr(
        public_config,
        "get_auth",
        lambda: _auth(SimpleNamespace(read_limited=read_limited)),
    )

    with pytest.raises(error_type) as error:
        await public_config.get_public_asset("logo_url")
    assert error.value.code == expected_code

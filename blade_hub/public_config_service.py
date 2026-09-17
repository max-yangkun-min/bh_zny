"""Dynamic public configuration and asset proxy backed by blade-oauth."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlparse

import httpx
from blade_auth_client import (
    AssetForbiddenError,
    AssetNotFoundError,
    AssetTooLargeError,
    AssetUnavailableError,
    parse_asset_id,
)

from .auth.setup import get_auth
from .config import settings
from .endpoints import optional_service_url

MAX_PUBLIC_ASSET_BYTES = 10 * 1024 * 1024
IMMUTABLE_ASSET_CACHE_CONTROL = "private, max-age=31536000, immutable"
MUTABLE_ASSET_CACHE_CONTROL = "no-store"
_OAUTH_OWNED_PREFIXES = ("/api/v1/assets/", "/api/v1/branding/")
_LAST_KNOWN_GOOD_MAX_AGE_SECONDS = 24 * 60 * 60
_FAILURE_WARNING_INTERVAL_SECONDS = 60.0

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PublicAssetRef:
    id: str | None
    url: str | None


@dataclass(frozen=True, slots=True)
class PublicAssetView:
    url: str | None


@dataclass(frozen=True, slots=True)
class PublicConfigSource:
    version: int
    values: dict[str, Any]
    assets: dict[str, PublicAssetRef]


@dataclass(frozen=True, slots=True)
class PublicConfigView:
    version: int
    values: dict[str, Any]
    assets: dict[str, PublicAssetView]


@dataclass(frozen=True, slots=True)
class PublicAsset:
    content: bytes
    content_type: str
    etag: str | None
    cache_control: str


class PublicConfigError(RuntimeError):
    def __init__(self, code: str, *, headers: dict[str, str] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.headers = headers


class PublicAssetNotFoundError(PublicConfigError):
    pass


class PublicAssetAccessError(PublicConfigError):
    pass


class PublicAssetUnavailableError(PublicConfigError):
    pass


@dataclass(frozen=True, slots=True)
class _ConfigCacheEntry:
    source: PublicConfigSource
    stored_at: float


@dataclass(frozen=True, slots=True)
class _AssetBody:
    content: bytes
    content_type: str
    size: int
    etag: str | None


_last_known_good: _ConfigCacheEntry | None = None
_last_failure_warning_at: float | None = None


async def get_public_config() -> PublicConfigView:
    source = await _load_public_config()
    return PublicConfigView(
        version=source.version,
        values=dict(source.values),
        assets={
            key: PublicAssetView(url=_client_asset_url(key, ref))
            for key, ref in source.assets.items()
        },
    )


async def get_public_asset(
    key: str, requested_version: str | None = None
) -> PublicAsset:
    source = await _load_public_config()
    ref = source.assets.get(key)
    if ref is None:
        raise PublicAssetNotFoundError("asset_not_configured")
    asset_id = parse_asset_id(ref.id) or parse_asset_id(ref.url)
    if not asset_id:
        raise PublicAssetNotFoundError("asset_not_configured")
    if requested_version is not None and requested_version != asset_id:
        raise PublicAssetNotFoundError(
            "asset_version_not_current",
            headers={"Cache-Control": MUTABLE_ASSET_CACHE_CONTROL},
        )

    try:
        body = await _read_asset(asset_id)
    except AssetNotFoundError as exc:
        raise PublicAssetNotFoundError("asset_not_found") from exc
    except AssetForbiddenError as exc:
        raise PublicAssetAccessError("oauth_service_key_invalid") from exc
    except AssetTooLargeError as exc:
        raise PublicAssetUnavailableError("asset_too_large") from exc
    except AssetUnavailableError as exc:
        raise PublicAssetUnavailableError("asset_unavailable") from exc

    if body.size > MAX_PUBLIC_ASSET_BYTES or len(body.content) > MAX_PUBLIC_ASSET_BYTES:
        raise PublicAssetUnavailableError("asset_too_large")
    return PublicAsset(
        content=body.content,
        content_type=body.content_type,
        etag=body.etag,
        cache_control=(
            IMMUTABLE_ASSET_CACHE_CONTROL
            if requested_version is not None
            else MUTABLE_ASSET_CACHE_CONTROL
        ),
    )


async def _load_public_config() -> PublicConfigSource:
    global _last_known_good  # noqa: PLW0603

    auth = get_auth()
    if auth is not None and auth.config.oauth.mock:
        return _empty_config()
    if auth is None and not _oauth_base():
        return _empty_config()

    try:
        if auth is not None:
            value = await auth.assets.public_config("hub")
        else:
            value = await _fetch_public_config()
        source = _normalize_public_config(value)
    except (AssetUnavailableError, httpx.HTTPError, ValueError, TypeError) as exc:
        return _config_fallback(exc)

    _last_known_good = _ConfigCacheEntry(source=source, stored_at=time.monotonic())
    return source


async def _fetch_public_config() -> dict[str, Any]:
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(5.0), trust_env=False
        ) as client:
            response = await client.get(
                f"{_oauth_base()}/api/v1/config/public", params={"service": "hub"}
            )
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise AssetUnavailableError("public config unavailable") from exc
    if not isinstance(payload, dict):
        raise AssetUnavailableError("public config is not an object")
    return payload


def _normalize_public_config(value: Any) -> PublicConfigSource:
    version = _field(value, "version")
    values = _field(value, "values")
    assets = _field(value, "assets")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ValueError("public config version is invalid")
    if not isinstance(values, dict) or not isinstance(assets, dict):
        raise ValueError("public config values and assets must be objects")

    normalized_assets: dict[str, PublicAssetRef] = {}
    for key, ref in assets.items():
        if not isinstance(key, str) or not key:
            raise ValueError("public config asset key is invalid")
        normalized_assets[key] = PublicAssetRef(
            id=_string(_field(ref, "id")),
            url=_string(_field(ref, "url")),
        )
    return PublicConfigSource(
        version=version,
        values=dict(values),
        assets=normalized_assets,
    )


async def _read_asset(asset_id: str) -> _AssetBody:
    auth = get_auth()
    if auth is not None and auth.config.oauth.service_key.strip():
        body = await auth.assets.read_limited(
            asset_id, max_bytes=MAX_PUBLIC_ASSET_BYTES
        )
        return _AssetBody(
            content=body.content,
            content_type=_content_type(body.meta.content_type),
            size=body.meta.size,
            etag=_string(body.etag),
        )
    return await _read_asset_direct(asset_id)


async def _read_asset_direct(asset_id: str) -> _AssetBody:
    endpoint = _oauth_base()
    service_key = settings.license_service_token.strip()
    if not endpoint or not service_key:
        raise AssetForbiddenError("oauth service key is not configured")

    path = f"/api/v1/internal/assets/{quote(asset_id, safe='')}"
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(10.0, connect=3.0), trust_env=False
        ) as client:
            async with client.stream(
                "GET",
                f"{endpoint}{path}",
                headers={"Authorization": f"Bearer {service_key}"},
            ) as response:
                if response.status_code == 404:
                    raise AssetNotFoundError("asset not found")
                if response.status_code in {401, 403}:
                    raise AssetForbiddenError("asset forbidden")
                if response.status_code >= 400:
                    raise AssetUnavailableError(
                        f"asset request failed: {response.status_code}"
                    )
                size_header = response.headers.get("content-length", "")
                if size_header.isdigit() and int(size_header) > MAX_PUBLIC_ASSET_BYTES:
                    raise PublicAssetUnavailableError("asset_too_large")
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(content) + len(chunk) > MAX_PUBLIC_ASSET_BYTES:
                        raise PublicAssetUnavailableError("asset_too_large")
                    content.extend(chunk)
                return _AssetBody(
                    content=bytes(content),
                    content_type=_content_type(
                        response.headers.get("content-type", "")
                    ),
                    size=len(content),
                    etag=_string(response.headers.get("etag")),
                )
    except PublicConfigError:
        raise
    except httpx.HTTPError as exc:
        raise AssetUnavailableError(f"blade-oauth unavailable: GET {path}") from exc


def _client_asset_url(key: str, ref: PublicAssetRef) -> str | None:
    asset_id = parse_asset_id(ref.id) or parse_asset_id(ref.url)
    if asset_id:
        return f"/api/config/assets/{quote(key, safe='')}?v={quote(asset_id, safe='')}"

    value = ref.url
    if not value:
        return None
    if value.startswith("/"):
        return None if value.startswith(_OAUTH_OWNED_PREFIXES) else value
    parsed = urlparse(value)
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return value
    return None


def _config_fallback(exc: Exception) -> PublicConfigSource:
    global _last_failure_warning_at  # noqa: PLW0603

    now = time.monotonic()
    entry = _last_known_good
    if entry is not None and now - entry.stored_at <= _LAST_KNOWN_GOOD_MAX_AGE_SECONDS:
        source = entry.source
        fallback = "stale"
    else:
        source = _empty_config()
        fallback = "default"

    if (
        _last_failure_warning_at is None
        or now - _last_failure_warning_at >= _FAILURE_WARNING_INTERVAL_SECONDS
    ):
        logger.warning(
            "public config fetch failed; using %s fallback (%s): %s",
            fallback,
            type(exc).__name__,
            exc,
        )
        _last_failure_warning_at = now
    return source


def _oauth_base() -> str:
    auth = get_auth()
    if auth is not None:
        return (auth.config.oauth.internal_endpoint or "").rstrip("/")
    return (optional_service_url("oauth") or "").rstrip("/")


def _empty_config() -> PublicConfigSource:
    return PublicConfigSource(version=1, values={}, assets={})


def _field(value: Any, name: str) -> Any:
    if isinstance(value, dict):
        return value.get(name)
    return getattr(value, name, None)


def _string(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _content_type(value: str) -> str:
    return value.split(";", 1)[0].strip().lower() or "application/octet-stream"


def _reset_public_config_state_for_tests() -> None:
    global _last_failure_warning_at, _last_known_good  # noqa: PLW0603

    _last_known_good = None
    _last_failure_warning_at = None

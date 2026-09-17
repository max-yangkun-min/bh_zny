"""Branding projections for the Hub frontend.

OAuth remains the source of truth.  This router deliberately exposes only the
fields Hub needs and never proxies the admin-only global configuration view.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any
from urllib.parse import quote

import httpx
from blade_auth_client import (
    AssetForbiddenError,
    AssetNotFoundError,
    AssetUnavailableError,
    parse_asset_id,
)
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from ..auth.db import User
from ..auth.deps import get_current_user
from ..auth.setup import get_auth
from ..config import settings
from ..endpoints import optional_service_url

router = APIRouter(prefix="/branding", tags=["branding"])

_ALLOWED_THEMES = frozenset({"blue", "green", "purple", "orange", "dark"})
_MAX_ASSET_BYTES = 10 * 1024 * 1024
_ALLOWED_IMAGE_TYPES = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/gif", "image/svg+xml"}
)


def _oauth_base() -> str:
    auth = get_auth()
    if auth is not None:
        return (auth.config.oauth.internal_endpoint or "").rstrip("/")
    return (optional_service_url("oauth") or "").rstrip("/")


def _string(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _asset_id(value: Any) -> str | None:
    return parse_asset_id(value if isinstance(value, str) else None)


def _asset_credentials_configured() -> bool:
    auth = get_auth()
    if auth is not None and auth.config.oauth.service_key.strip():
        return True
    return bool(settings.license_service_token.strip())


def _asset_url(value: str | None, explicit_id: Any) -> str | None:
    hosted_id = _asset_id(explicit_id) or _asset_id(value)
    if hosted_id:
        if not _asset_credentials_configured():
            return None
        return f"/api/branding/asset?asset_id={quote(hosted_id, safe='')}"
    # Non-hosted relative paths belong to Hub itself. In particular, OAuth's
    # Hub defaults are /logo-light.png and /favicon.png.
    return value


def _hub_branding(payload: Any, *, projected: bool = False) -> dict[str, str | None]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="oauth_branding_invalid")

    if projected:
        name = _string(payload.get("name")) or _string(payload.get("branding.name"))
        subtitle = _string(payload.get("subtitle"))
        logo = _string(payload.get("logo_url")) or _string(
            payload.get("branding.logo_url")
        )
        favicon = _string(payload.get("favicon_url"))
        logo_id = payload.get("logo_asset_id")
        favicon_id = payload.get("favicon_asset_id")
        theme = _string(payload.get("theme")) or _string(payload.get("branding.theme"))
    else:
        # /config/me is the effective flat config map, not a service projection.
        name = _string(payload.get("hub.name")) or _string(payload.get("branding.name"))
        name = name or _string(payload.get("name"))
        subtitle = _string(payload.get("hub.subtitle")) or _string(
            payload.get("subtitle")
        )
        logo = _string(payload.get("hub.logo_url")) or _string(
            payload.get("branding.logo_url")
        )
        logo = logo or _string(payload.get("logo_url"))
        favicon = _string(payload.get("hub.favicon_url")) or _string(
            payload.get("branding.favicon_url")
        )
        favicon = favicon or _string(payload.get("favicon_url"))
        logo_id = payload.get("hub.logo_asset_id") or payload.get("logo_asset_id")
        favicon_id = payload.get("hub.favicon_asset_id") or payload.get(
            "favicon_asset_id"
        )
        theme = _string(payload.get("branding.theme")) or _string(payload.get("theme"))
    theme = theme.lower() if theme else None
    if theme not in _ALLOWED_THEMES:
        theme = "blue"
    return {
        "name": name,
        "subtitle": subtitle,
        "logo_url": _asset_url(logo, logo_id),
        "favicon_url": _asset_url(favicon, favicon_id),
        "theme": theme,
    }


async def _oauth_json(path: str, *, token: str | None = None) -> Any:
    endpoint = _oauth_base()
    if not endpoint:
        raise HTTPException(status_code=503, detail="oauth_not_configured")

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(5.0), trust_env=False
        ) as client:
            response = await client.get(f"{endpoint}{path}", headers=headers)
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="oauth_config_timeout") from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail="oauth_config_unavailable") from exc

    if response.status_code >= 400:
        raise HTTPException(status_code=502, detail="oauth_config_rejected")
    try:
        return response.json()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="oauth_config_invalid") from exc


@router.get("/public")
async def public_branding(response: Response) -> dict[str, str | None]:
    response.headers["Cache-Control"] = "no-store"
    auth = get_auth()
    if auth is not None:
        try:
            payload = asdict(await auth.assets.public_branding("hub"))
        except (AssetUnavailableError, ValueError) as exc:
            raise HTTPException(
                status_code=502, detail="oauth_branding_unavailable"
            ) from exc
    else:
        payload = await _oauth_json("/api/v1/config/branding?service=hub")
    return _hub_branding(payload, projected=True)


@router.get("/asset")
async def branding_asset(asset_id: str) -> Response:
    hosted_id = _asset_id(asset_id)
    if not hosted_id:
        raise HTTPException(status_code=400, detail="invalid_asset_id")
    auth = get_auth()
    service_key = settings.license_service_token.strip()
    sdk_assets = (
        auth.assets
        if auth is not None and auth.config.oauth.service_key.strip()
        else None
    )
    if sdk_assets is None and not service_key:
        raise HTTPException(status_code=503, detail="oauth_service_key_not_configured")

    try:
        if sdk_assets is not None:
            response, _ = await sdk_assets.open(hosted_id)
        else:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(5.0), follow_redirects=False, trust_env=False
            ) as client:
                response = await client.get(
                    f"{_oauth_base()}/api/v1/internal/assets/{quote(hosted_id, safe='')}",
                    headers={"Authorization": f"Bearer {service_key}"},
                )
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="oauth_asset_timeout") from exc
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail="oauth_asset_unavailable") from exc
    except AssetNotFoundError as exc:
        raise HTTPException(status_code=404, detail="oauth_asset_not_found") from exc
    except AssetForbiddenError as exc:
        raise HTTPException(status_code=502, detail="oauth_asset_forbidden") from exc
    except AssetUnavailableError as exc:
        raise HTTPException(status_code=502, detail="oauth_asset_unavailable") from exc
    response_content = response.content
    response_headers = response.headers
    if sdk_assets is not None:
        await response.aclose()
    if response.status_code >= 400:
        raise HTTPException(status_code=502, detail="oauth_asset_rejected")

    content_type = (
        response_headers.get("content-type", "").split(";", 1)[0].strip().lower()
    )
    if content_type not in _ALLOWED_IMAGE_TYPES:
        raise HTTPException(status_code=502, detail="oauth_asset_unsupported_type")
    if len(response_content) > _MAX_ASSET_BYTES:
        raise HTTPException(status_code=413, detail="oauth_asset_too_large")

    headers = {
        "Cache-Control": response_headers.get("cache-control", "public, max-age=300"),
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'",
    }
    if etag := response_headers.get("etag"):
        headers["ETag"] = etag
    return Response(content=response_content, media_type=content_type, headers=headers)


@router.get("/me")
async def my_branding(
    request: Request,
    response: Response,
    _: User = Depends(get_current_user),
) -> dict[str, str | None]:
    response.headers["Cache-Control"] = "no-store"
    token = getattr(request.state, "blade_auth_token", None)
    if not isinstance(token, str) or not token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized"
        )
    payload = await _oauth_json("/api/v1/config/me", token=token.strip())
    return _hub_branding(payload)

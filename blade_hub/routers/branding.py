"""Branding projections for the Hub frontend.

OAuth remains the source of truth.  This router deliberately exposes only the
fields Hub needs and never proxies the admin-only global configuration view.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urljoin

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status

from ..auth.db import User
from ..auth.deps import get_current_user
from ..auth.setup import get_auth
from ..endpoints import optional_service_url, public_service_url

router = APIRouter(prefix="/branding", tags=["branding"])

_ALLOWED_THEMES = frozenset({"blue", "green", "purple", "orange", "dark"})


def _oauth_base() -> str:
    auth = get_auth()
    if auth is not None:
        return (auth.config.oauth.internal_endpoint or "").rstrip("/")
    return (optional_service_url("oauth") or "").rstrip("/")


def _string(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _hub_branding(payload: Any) -> dict[str, str | None]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=502, detail="oauth_branding_invalid")

    # /config/me is a flat key/value map; the public OAuth projection already
    # uses this response shape and is handled by the same extractor.
    name = _string(payload.get("name")) or _string(payload.get("branding.name"))
    logo = _string(payload.get("logo_url")) or _string(payload.get("hub.logo_url"))
    if logo is None:
        logo = _string(payload.get("branding.logo_url"))
    if logo and logo.startswith("/"):
        # OAuth may return a relative asset path when PUBLIC_URL_OAUTH is not
        # configured. Resolve it against the deployment's public OAuth URL so
        # the browser does not incorrectly request the asset from Hub itself.
        oauth_public = public_service_url("oauth")
        if oauth_public:
            logo = urljoin(f"{oauth_public.rstrip('/')}/", logo.lstrip("/"))
    theme = _string(payload.get("theme")) or _string(payload.get("branding.theme"))
    if theme not in _ALLOWED_THEMES:
        theme = "blue"
    return {"name": name, "logo_url": logo, "theme": theme}


async def _oauth_json(path: str, *, token: str | None = None) -> Any:
    endpoint = _oauth_base()
    if not endpoint:
        raise HTTPException(status_code=503, detail="oauth_not_configured")

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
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
async def public_branding() -> dict[str, str | None]:
    payload = await _oauth_json("/api/v1/config/branding?service=hub")
    return _hub_branding(payload)


@router.get("/me")
async def my_branding(
    request: Request,
    _: User = Depends(get_current_user),
) -> dict[str, str | None]:
    token = getattr(request.state, "blade_auth_token", None)
    if not isinstance(token, str) or not token.strip():
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")
    payload = await _oauth_json("/api/v1/config/me", token=token.strip())
    return _hub_branding(payload)

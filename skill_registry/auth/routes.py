from __future__ import annotations

import logging
import secrets
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel

from ..config import settings
from .db import User, get_user_db
from .deps import get_current_user
from .jwt import create_token
from .providers import get_registered_providers, oauth

router = APIRouter(prefix="/api/auth", tags=["auth"])
_REDIRECT_URI_SESSION_PREFIX = "oauth_redirect_uri:"
_OAUTH_CALLBACK_ERROR = "登录失败，请重试"
_AUTH_COOKIE_NAME = "blade_token"
logger = logging.getLogger(__name__)


class ProvidersResponse(BaseModel):
    providers: list[str]


class UserInfoResponse(BaseModel):
    id: str
    username: str
    avatar_url: str | None = None


def _session_redirect_uri_key(provider: str, state: str) -> str:
    return f"{_REDIRECT_URI_SESSION_PREFIX}{provider}:{state}"


def _origin_from_url(value: str) -> str | None:
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def _validate_redirect_uri(request: Request, redirect_uri: str) -> str:
    parsed = urlsplit(redirect_uri)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(status_code=400, detail="Invalid redirect_uri")

    if (parsed.hostname or "") in {"localhost", "127.0.0.1"}:
        return redirect_uri

    redirect_origin = f"{parsed.scheme}://{parsed.netloc}"
    allowed_origins: set[str] = set(settings.oauth_allowed_redirect_origins)
    base_origin = _origin_from_url(str(request.base_url))
    if base_origin:
        allowed_origins.add(base_origin)
    if redirect_origin not in allowed_origins:
        raise HTTPException(status_code=400, detail="Untrusted redirect_uri")
    return redirect_uri


def _append_query_params(url: str, **params: str | None) -> str:
    parts = urlsplit(url)
    keys_to_replace = {key for key, value in params.items() if value is not None}
    query_items = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key not in keys_to_replace
    ]
    for key, value in params.items():
        if value is not None:
            query_items.append((key, value))
    return urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            parts.path,
            urlencode(query_items),
            parts.fragment,
        )
    )


def _build_redirect_url(
    redirect_uri: str,
    *,
    token: str | None = None,
    error: str | None = None,
) -> str:
    if error is not None:
        return _append_query_params(redirect_uri, error=error)
    if token is not None:
        return _append_query_params(redirect_uri, token=token)
    return redirect_uri


def _use_secure_auth_cookie(request: Request) -> bool:
    return request.url.scheme == "https"


def _set_auth_cookie(
    response: RedirectResponse,
    request: Request,
    token: str,
) -> RedirectResponse:
    response.set_cookie(
        key=_AUTH_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        path="/",
        secure=_use_secure_auth_cookie(request),
    )
    return response


def _delete_auth_cookie(response: Response, request: Request) -> Response:
    response.delete_cookie(
        _AUTH_COOKIE_NAME,
        path="/",
        secure=_use_secure_auth_cookie(request),
    )
    return response


def _require_client(provider: str):
    if provider not in get_registered_providers():
        raise HTTPException(status_code=404, detail=f"Unknown provider: {provider}")
    client = oauth.create_client(provider)
    if client is None:
        raise HTTPException(status_code=404, detail=f"Unknown provider: {provider}")
    return client


def _callback_url(request: Request, provider: str) -> str:
    base = settings.oauth_callback_base_url.rstrip("/")
    if base:
        return f"{base}/api/auth/oauth/{provider}/callback"
    return str(request.url_for("auth_oauth_callback", provider=provider))


def _user_to_response(user: User) -> UserInfoResponse:
    return UserInfoResponse(
        id=user.id,
        username=user.username,
        avatar_url=user.avatar_url,
    )


def _map_oidc_userinfo(info: dict) -> tuple[str, str | None, str | None]:
    """Return (subject, real_username_or_None, avatar_url_or_None).

    Username is None when no real claim is present, so downstream code can
    avoid rewriting an existing local username with the opaque subject ID.
    """
    subject = str(info["sub"])
    username_claim = (
        info.get("preferred_username")
        or info.get("name")
        or info.get("email")
    )
    real_username = str(username_claim).strip() if username_claim else None
    picture = info.get("picture")
    avatar_url = str(picture) if picture else None
    return subject, real_username or None, avatar_url


@router.get("/oauth/providers", response_model=ProvidersResponse)
def list_providers() -> ProvidersResponse:
    return ProvidersResponse(providers=get_registered_providers())


@router.get("/me", response_model=UserInfoResponse)
def get_me(user: User = Depends(get_current_user)) -> UserInfoResponse:
    return _user_to_response(user)


@router.get("/oauth/{provider}/authorize")
async def authorize(provider: str, request: Request, redirect_uri: str):
    if not redirect_uri:
        raise HTTPException(status_code=400, detail="Missing redirect_uri")

    client = _require_client(provider)
    validated_redirect_uri = _validate_redirect_uri(request, redirect_uri)
    state = secrets.token_urlsafe(16)
    request.session[_session_redirect_uri_key(provider, state)] = validated_redirect_uri
    # Pass the `resource` parameter so Casdoor sets `aud` in the token to
    # our canonical audience value, not the client_id. This aligns with
    # blade-agent's CASDOOR_RESOURCE_AUDIENCE and lets the whitelist contain
    # a single well-known value instead of coupling to Casdoor's client_id.
    return await client.authorize_redirect(
        request,
        _callback_url(request, provider),
        state=state,
        resource=settings.oidc_resource_audience,
    )


@router.get("/oauth/{provider}/callback", name="auth_oauth_callback")
@router.get("/oauth/{provider}/callback/", include_in_schema=False)
async def callback(provider: str, request: Request):
    state = request.query_params.get("state", "")
    redirect_uri = request.session.pop(_session_redirect_uri_key(provider, state), "/")

    try:
        client = _require_client(provider)
        token = await client.authorize_access_token(request)
        raw_userinfo = token.get("userinfo")
        if raw_userinfo is None:
            response = await client.userinfo(token=token)
            raw_userinfo = dict(response)
        elif not isinstance(raw_userinfo, dict):
            raw_userinfo = dict(raw_userinfo)

        if provider != "casdoor":
            raise HTTPException(status_code=500, detail=f"Unsupported provider: {provider}")

        subject, real_username, avatar_url = _map_oidc_userinfo(raw_userinfo)
        user = get_user_db().ensure_casdoor_user(
            subject,
            real_username,
            avatar_url,
        )
        # Eagerly register the user's private skill space so subsequent API
        # calls see it without a first-request latency spike. Failure here
        # must not block login.
        try:
            from ..registry import registry as _registry
            _registry.ensure_user_space(user.id)
        except Exception:
            logger.exception("Failed to ensure user space for %s", user.id)
        jwt_token = create_token(user)
        response = RedirectResponse(
            _build_redirect_url(redirect_uri, token=jwt_token),
            status_code=status.HTTP_302_FOUND,
        )
        return _set_auth_cookie(response, request, jwt_token)
    except Exception as exc:  # pragma: no cover - exercised via redirects in tests
        logger.exception("OIDC callback failed for provider %s", provider)
        return RedirectResponse(
            _build_redirect_url(redirect_uri, error=_OAUTH_CALLBACK_ERROR),
            status_code=status.HTTP_302_FOUND,
        )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request):
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    return _delete_auth_cookie(response, request)

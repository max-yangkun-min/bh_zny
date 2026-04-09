from __future__ import annotations

import secrets
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from ..config import settings
from .db import OAuthUserInfo, User, get_user_db
from .deps import get_current_user
from .jwt import create_token
from .providers import get_registered_providers, oauth

router = APIRouter(prefix="/api/auth", tags=["auth"])
_REDIRECT_URI_SESSION_PREFIX = "oauth_redirect_uri:"


class ProvidersResponse(BaseModel):
    providers: list[str]


class UserInfoResponse(BaseModel):
    id: str
    username: str
    avatar_url: str | None = None


@dataclass(frozen=True)
class UserInfoMapper:
    provider: str

    def map(self, info: dict) -> OAuthUserInfo:
        if self.provider == "feishu":
            return OAuthUserInfo(
                provider_user_id=str(info["open_id"]),
                union_id=str(info["union_id"]) if info.get("union_id") is not None else None,
                username=str(info["name"]),
                avatar_url=(
                    str(info.get("picture"))
                    if info.get("picture") is not None
                    else str(info["avatar_url"])
                    if info.get("avatar_url") is not None
                    else None
                ),
            )
        if self.provider == "blade-agent":
            return OAuthUserInfo(
                provider_user_id=str(info["id"]),
                union_id=str(info["union_id"]) if info.get("union_id") is not None else None,
                username=str(info["username"]),
                avatar_url=str(info["avatar_url"]) if info.get("avatar_url") is not None else None,
            )
        raise KeyError(self.provider)


USERINFO_MAPPERS = {
    "feishu": UserInfoMapper("feishu"),
    "blade-agent": UserInfoMapper("blade-agent"),
}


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
    return await client.authorize_redirect(
        request,
        _callback_url(request, provider),
        state=state,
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

        mapper = USERINFO_MAPPERS.get(provider)
        if mapper is None:
            raise HTTPException(status_code=500, detail=f"No mapper for provider: {provider}")

        oauth_user = mapper.map(raw_userinfo)
        user = get_user_db().find_or_create_oauth_user(provider, oauth_user)
        jwt_token = create_token(user)
        return RedirectResponse(
            _build_redirect_url(redirect_uri, token=jwt_token),
            status_code=status.HTTP_302_FOUND,
        )
    except Exception as exc:  # pragma: no cover - exercised via redirects in tests
        return RedirectResponse(
            _build_redirect_url(redirect_uri, error=str(exc)),
            status_code=status.HTTP_302_FOUND,
        )

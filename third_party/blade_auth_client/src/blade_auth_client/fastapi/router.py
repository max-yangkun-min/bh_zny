from __future__ import annotations

import time
from secrets import token_urlsafe
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse, RedirectResponse

from blade_auth_client.casdoor.client import OidcClient
from blade_auth_client.cookie.policy import clear_session_cookie, write_session_cookie
from blade_auth_client.config import AuthConfig
from blade_auth_client.errors import CasdoorError, InvalidTokenError, JwksUnavailableError, UserProvisionError
from blade_auth_client.fastapi.deps import _build_casdoor_claims, make_require_auth_dep
from blade_auth_client.users.provisioner import LazyProvisioner
from blade_auth_client.verifier.token_verifier import TokenVerifier

AUTHORIZE_URL = "/api/auth/login"
STATE_TTL_SECONDS = 300

# 路由 path 常量（相对于消费方挂载的 prefix；single source of truth）
LOGIN_PATH = "/login"
CALLBACK_PATH = "/oauth/casdoor/callback"
LOGOUT_PATH = "/logout"
ME_PATH = "/me"
PROVIDERS_PATH = "/providers"


def create_auth_router(
    config: AuthConfig,
    *,
    verifier: TokenVerifier,
    provisioner: LazyProvisioner[Any],
    oidc_client: OidcClient,
) -> Any:
    router = APIRouter()
    require_auth = make_require_auth_dep(
        config,
        verifier=verifier,
        provisioner=provisioner,
    )
    state_store: dict[str, tuple[str, float]] = {}

    def _prune_states() -> None:
        now = time.monotonic()
        expired_states = [key for key, (_, expires_at) in state_store.items() if expires_at <= now]
        for key in expired_states:
            state_store.pop(key, None)

    def _store_state(next_url: str) -> str:
        _prune_states()
        state = token_urlsafe(32)
        state_store[state] = (next_url, time.monotonic() + STATE_TTL_SECONDS)
        return state

    def _consume_state(state: str) -> str | None:
        _prune_states()
        entry = state_store.pop(state, None)
        if entry is None:
            return None

        next_url, expires_at = entry
        if expires_at <= time.monotonic():
            return None
        return next_url

    @router.get(LOGIN_PATH)
    async def login(next: str | None = None) -> RedirectResponse:
        if next is None:
            if not config.allowed_redirect_origins:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="next required: no default redirect origin configured",
                )
            next = config.allowed_redirect_origins[0]
        _validate_next_url(next, config)
        state = _store_state(next)
        authorize_url = await oidc_client.build_authorize_url(
            state=state,
            redirect_uri=config.callback_base_url,
            scopes=("openid", "profile", "email"),
        )
        return RedirectResponse(authorize_url, status_code=status.HTTP_302_FOUND)

    @router.get(CALLBACK_PATH)
    async def callback(code: str, state: str) -> RedirectResponse:
        next_url = _consume_state(state)
        if next_url is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid state")

        try:
            access_token = await oidc_client.exchange_code(code, config.callback_base_url)
            claims = await verifier.verify(access_token)
            await provisioner.ensure_user(_build_casdoor_claims(claims))
        except InvalidTokenError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Unauthorized",
            ) from exc
        except JwksUnavailableError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="JWKS unavailable",
            ) from exc
        except (CasdoorError, UserProvisionError) as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc

        response = RedirectResponse(next_url, status_code=status.HTTP_302_FOUND)
        write_session_cookie(response, access_token, config)
        return response

    @router.post(LOGOUT_PATH)
    async def logout() -> JSONResponse:
        response = JSONResponse(
            {
                "logout_url": f"{config.casdoor_endpoint.rstrip('/')}/logout",
            }
        )
        clear_session_cookie(response, config)
        return response

    @router.get(PROVIDERS_PATH)
    async def providers() -> dict[str, Any]:
        return {
            "providers": [{"name": "casdoor", "authorize_url": AUTHORIZE_URL}],
            "password_enabled": False,
        }

    @router.get(ME_PATH)
    async def me(request: Request, user: Any = require_auth) -> dict[str, Any]:
        claims = getattr(request.state, "blade_auth_claims", None)
        return {
            "id": _read_user_value(user, "id"),
            "username": _coalesce(
                _read_user_value(user, "username"),
                _read_user_value(user, "name"),
                getattr(claims, "preferred_username", None),
                getattr(claims, "name", None),
                getattr(claims, "email", None),
                getattr(claims, "sub", None),
            ),
            "avatar_url": _coalesce(
                _read_user_value(user, "avatar_url"),
                _read_user_value(user, "avatar"),
                getattr(claims, "picture", None),
            ),
            "token": getattr(request.state, "blade_auth_token", None),
            "auth_type": "casdoor",
        }

    return router


def _validate_next_url(next_url: str, config: AuthConfig) -> None:
    parsed = urlparse(next_url)
    if not parsed.scheme or not parsed.netloc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="next must be an absolute URL",
        )

    origin = f"{parsed.scheme}://{parsed.netloc}"
    if origin not in set(config.allowed_redirect_origins):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="next origin is not allowed",
        )
def _read_user_value(user: Any, key: str) -> Any:
    if isinstance(user, dict):
        return user.get(key)
    return getattr(user, key, None)


def _coalesce(*values: Any) -> Any:
    for value in values:
        if value is not None:
            return value
    return None

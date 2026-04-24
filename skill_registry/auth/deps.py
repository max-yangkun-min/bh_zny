"""FastAPI dependencies for auth gating.

SDK 0.4+ 提供 ``BladeAuth.require()`` / ``BladeAuth.current()`` 直接用作
``Depends``;这里保留 skill-registry 自己的 deps,因为写路径还要做
``registry.ensure_user_space()`` 的 409/503 降级逻辑,不是纯鉴权。

实现上调 ``BladeAuth.verify`` + ``BladeAuth.provision`` 走 SDK 的 token/JWKS
代码路径,但把 HTTP 错误语义握在业务层。
"""

from __future__ import annotations

import logging

from fastapi import HTTPException, Request, status

from blade_auth_client import CasdoorClaims
from blade_auth_client.errors import (
    InvalidTokenError,
    JwksUnavailableError,
    UserProvisionError,
)

from .db import User
from .setup import get_auth

logger = logging.getLogger(__name__)


def _set_request_state(
    request: Request,
    *,
    token: str | None = None,
    claims: CasdoorClaims | None = None,
    user: User | None = None,
) -> None:
    request.state.blade_auth_token = token
    request.state.blade_auth_claims = claims
    request.state.blade_auth_user = user


def _extract_token(request: Request, cookie_name: str) -> str | None:
    authorization = request.headers.get("authorization", "")
    scheme, _, credentials = authorization.partition(" ")
    if scheme.lower() == "bearer" and credentials:
        return credentials
    cookie_value = request.cookies.get(cookie_name)
    if cookie_value:
        return cookie_value
    return None


async def _resolve_current_user(request: Request) -> User | None:
    """Verify JWT → provision user, populate request.state. Returns None if no token."""
    auth = get_auth()
    if auth is None:
        _set_request_state(request)
        return None

    token = _extract_token(request, auth.config.cookie.name)
    if token is None:
        _set_request_state(request)
        return None

    try:
        claims = await auth.verify(token)
    except InvalidTokenError as exc:
        _set_request_state(request)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        ) from exc
    except JwksUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="JWKS unavailable",
        ) from exc

    try:
        user = await auth.provision(claims)
    except UserProvisionError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to provision user",
        ) from exc

    _set_request_state(request, token=token, claims=claims, user=user)
    return user


async def get_current_user(request: Request) -> User:
    user = await _resolve_current_user(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        )
    return user


async def get_current_user_id(request: Request) -> str:
    return (await get_current_user(request)).id


async def require_write_access(request: Request) -> str | None:
    """写路径鉴权:未启用 auth 时放行(返回 None),否则必须登录且能拿到私有空间。"""
    if get_auth() is None:
        return None

    user = await _resolve_current_user(request)
    if user is None:
        logger.warning(
            "Write auth rejected from %s",
            request.client.host if request.client else "unknown",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        )

    try:
        from ..registry import registry as _registry

        _registry.ensure_user_space(user.id)
    except ValueError as exc:
        logger.error(
            "Refusing write auth for %s: user-space registration failed (%s)",
            user.id,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "User private space is unavailable (namespace collision); "
                "cannot safely authorize writes."
            ),
        ) from exc
    except Exception:
        logger.exception(
            "Refusing write auth for %s: user-space registration errored",
            user.id,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="User private space is temporarily unavailable.",
        )
    return user.id


async def require_authenticated_user_id(request: Request) -> str:
    """Strong-auth dependency for /me/* routes."""
    user_id = await require_write_access(request)
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    return user_id


async def optional_user_id(request: Request) -> str | None:
    """Resolve a user_id if a valid token is present, otherwise None."""
    auth = get_auth()
    if auth is None:
        return None
    if (
        not request.headers.get("authorization")
        and not request.cookies.get(auth.config.cookie.name)
    ):
        return None
    try:
        user_id = await require_write_access(request)
    except HTTPException:
        return None
    if user_id is not None:
        try:
            from ..registry import registry as _registry

            _registry.ensure_user_space(user_id)
        except Exception:
            logger.exception(
                "Optional-auth: user-space registration failed for %s; "
                "downgrading to anonymous for this request",
                user_id,
            )
            return None
    return user_id

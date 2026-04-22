from __future__ import annotations

import logging

from fastapi import HTTPException, Request, Response, status
from blade_auth_client import authenticate_request as sdk_authenticate_request

from .db import User
from .setup import get_auth_runtime

logger = logging.getLogger(__name__)


def _set_request_state(
    request: Request,
    *,
    token: str | None,
    claims: CasdoorClaims | None,
    user: User | None,
) -> None:
    request.state.blade_auth_token = token
    request.state.blade_auth_claims = claims
    request.state.blade_auth_user = user


async def _resolve_current_user(request: Request) -> User | None:
    runtime = get_auth_runtime()
    if not runtime.enabled or runtime.verifier is None or runtime.provisioner is None:
        _set_request_state(request, token=None, claims=None, user=None)
        return None

    if runtime.config is None:
        _set_request_state(request, token=None, claims=None, user=None)
        return None
    authenticated = await sdk_authenticate_request(
        request,
        runtime.config,
        runtime.verifier,
        runtime.provisioner,
    )
    if authenticated is None:
        _set_request_state(request, token=None, claims=None, user=None)
        return None
    user, claims, token = authenticated
    _set_request_state(request, token=token, claims=claims, user=user)
    return user


async def get_current_user(request: Request, response: Response | None = None) -> User:
    del response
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
    runtime = get_auth_runtime()
    if not runtime.enabled:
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
    runtime = get_auth_runtime()
    if not runtime.enabled:
        return None
    if runtime.config is None:
        return None
    if not request.headers.get("authorization") and not request.cookies.get(runtime.config.cookie_name):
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

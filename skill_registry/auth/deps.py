from __future__ import annotations

import logging
from typing import Any

from fastapi import HTTPException, Request, Response, status
from starlette.responses import Response as StarletteResponse

from blade_auth_client.cookie import clear_session_cookie, read_session_token
from blade_auth_client.errors import InvalidTokenError, JwksUnavailableError
from blade_auth_client.users import CasdoorClaims

from .db import User
from .setup import get_auth_runtime

logger = logging.getLogger(__name__)


def _extract_token(request: Request) -> tuple[str | None, str | None]:
    runtime = get_auth_runtime()
    authorization = request.headers.get("authorization", "")
    scheme, _, credentials = authorization.partition(" ")
    if scheme.lower() == "bearer" and credentials:
        return credentials, "bearer"

    if runtime.config is None:
        return None, None

    cookie_token = read_session_token(request, runtime.config)
    if cookie_token:
        return cookie_token, "cookie"
    return None, None


def _build_claims(payload: dict[str, Any]) -> CasdoorClaims:
    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        )

    return CasdoorClaims(
        sub=subject,
        email=_optional_string(payload.get("email")),
        preferred_username=_optional_string(payload.get("preferred_username")),
        name=_optional_string(payload.get("name")),
        picture=_optional_string(payload.get("picture")),
    )


def _optional_string(value: Any) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None


def _clear_cookie_headers(runtime) -> dict[str, str] | None:
    if runtime.config is None:
        return None

    clear_cookie_response = StarletteResponse()
    clear_session_cookie(clear_cookie_response, runtime.config)
    set_cookie_header = clear_cookie_response.headers.get("set-cookie")
    if set_cookie_header is None:
        return None
    return {"set-cookie": set_cookie_header}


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

    token, token_source = _extract_token(request)
    if token is None:
        _set_request_state(request, token=None, claims=None, user=None)
        return None

    try:
        payload = await runtime.verifier.verify(token)
    except InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
            headers=_clear_cookie_headers(runtime) if token_source == "cookie" else None,
        ) from exc
    except JwksUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="JWKS unavailable",
        ) from exc

    claims = _build_claims(payload)
    user = await runtime.provisioner.ensure_user(claims)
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
    if _extract_token(request)[0] is None:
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

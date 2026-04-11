from __future__ import annotations

import logging

import jwt as pyjwt
from fastapi import HTTPException, Request, status

from ..config import settings
from .db import User, get_user_db
from .jwt import verify_token
from .providers import get_registered_providers

logger = logging.getLogger(__name__)

SERVICE_TOKEN_TYPE = "blade-agent-service"


def _extract_bearer_value(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "").strip()
    if not auth.startswith("Bearer "):
        return None
    token = auth[7:].strip()
    return token or None


def _matches_api_key(request: Request) -> bool:
    if not settings.api_key:
        return False
    auth = request.headers.get("Authorization", "").strip()
    bearer_value = _extract_bearer_value(request)
    return auth == settings.api_key or bearer_value == settings.api_key


def _verify_service_token(token: str) -> str | None:
    """Verify a service JWT signed by blade-agent. Returns user_id or None."""
    if not settings.service_secret:
        return None
    try:
        payload = pyjwt.decode(
            token,
            settings.service_secret,
            algorithms=["HS256"],
            options={"require": ["exp"]},
        )
    except pyjwt.InvalidTokenError:
        return None
    if payload.get("type") != SERVICE_TOKEN_TYPE:
        return None
    username = payload.get("sub")
    if not isinstance(username, str) or not username:
        return None
    user = get_user_db().ensure_service_user("blade-agent", username)
    return user.id


def get_current_user_id(request: Request) -> str:
    token = _extract_bearer_value(request)
    if token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing access token",
        )
    payload = verify_token(token)
    if payload is None or not isinstance(payload.get("sub"), str):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token",
        )
    user = get_user_db().get_by_id(payload["sub"])
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )
    return user.id


def get_current_user(request: Request) -> User:
    user_id = get_current_user_id(request)
    user = get_user_db().get_by_id(user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )
    return user


async def require_write_access(request: Request) -> str | None:
    token = _extract_bearer_value(request)
    if token is not None:
        # Try login JWT first
        try:
            return get_current_user_id(request)
        except HTTPException:
            pass
        # Try service token (blade-agent → registry)
        service_user_id = _verify_service_token(token)
        if service_user_id is not None:
            return service_user_id

    if _matches_api_key(request):
        return None

    if not settings.api_key and not get_registered_providers():
        return None

    logger.warning(
        "Write auth rejected from %s",
        request.client.host if request.client else "unknown",
    )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Unauthorized",
    )

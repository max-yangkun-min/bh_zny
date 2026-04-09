from __future__ import annotations

import logging

from fastapi import HTTPException, Request, status

from ..config import settings
from .db import User, get_user_db
from .jwt import verify_token
from .providers import get_registered_providers

logger = logging.getLogger(__name__)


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
        payload = verify_token(token)
        if payload is not None and isinstance(payload.get("sub"), str):
            return payload["sub"]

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

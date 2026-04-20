from __future__ import annotations

import logging
import ssl
import threading
import time
from typing import Any

import httpx
import jwt as pyjwt
from fastapi import HTTPException, Request, status
from jwt import PyJWKClient, PyJWKClientError

from ..config import settings
from .db import User, get_user_db
from .jwt import verify_token
from .providers import get_registered_providers

logger = logging.getLogger(__name__)
_AUTH_COOKIE_NAME = "blade_token"


def _extract_bearer_value(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "").strip()
    if not auth.startswith("Bearer "):
        return None
    token = auth[7:].strip()
    return token or None


def _extract_cookie_value(request: Request) -> str | None:
    token = request.cookies.get(_AUTH_COOKIE_NAME, "").strip()
    return token or None


def _extract_token(request: Request) -> str | None:
    bearer_token = _extract_bearer_value(request)
    if bearer_token is not None:
        return bearer_token
    return _extract_cookie_value(request)


class _CasdoorTokenVerifier:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._settings_signature: tuple[Any, ...] | None = None
        self._discovery_cache: dict[str, Any] | None = None
        self._discovery_cache_expires_at: float = 0.0
        self._jwks_uri: str | None = None
        self._jwk_client: PyJWKClient | None = None

    def _current_signature(self) -> tuple[Any, ...]:
        return (
            settings.oidc_issuer_url.rstrip("/"),
            tuple(settings.oidc_allowed_audiences),
            settings.oidc_jwks_cache_ttl_seconds,
            settings.oauth_tls_verify,
        )

    def _reset_if_needed(self) -> None:
        signature = self._current_signature()
        with self._lock:
            if signature == self._settings_signature:
                return
            self._settings_signature = signature
            self._discovery_cache = None
            self._discovery_cache_expires_at = 0.0
            self._jwks_uri = None
            self._jwk_client = None

    def _ssl_context(self) -> ssl.SSLContext | None:
        if settings.oauth_tls_verify:
            return None
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context

    def _fetch_discovery(self) -> dict[str, Any]:
        response = httpx.get(
            f"{settings.oidc_issuer_url.rstrip('/')}/.well-known/openid-configuration",
            follow_redirects=True,
            timeout=10.0,
            verify=settings.oauth_tls_verify,
        )
        response.raise_for_status()
        metadata = response.json()
        if not isinstance(metadata, dict):
            raise ValueError("OIDC discovery response must be a JSON object")
        issuer = metadata.get("issuer")
        jwks_uri = metadata.get("jwks_uri")
        if not isinstance(issuer, str) or not issuer:
            raise ValueError("OIDC discovery response is missing issuer")
        if not isinstance(jwks_uri, str) or not jwks_uri:
            raise ValueError("OIDC discovery response is missing jwks_uri")
        return metadata

    def _get_discovery(self) -> dict[str, Any]:
        self._reset_if_needed()
        with self._lock:
            now = time.monotonic()
            if self._discovery_cache is not None and now < self._discovery_cache_expires_at:
                return self._discovery_cache
            metadata = self._fetch_discovery()
            self._discovery_cache = metadata
            self._discovery_cache_expires_at = time.monotonic() + settings.oidc_jwks_cache_ttl_seconds
            return metadata

    def _get_jwk_client(self, jwks_uri: str) -> PyJWKClient:
        self._reset_if_needed()
        with self._lock:
            if self._jwk_client is not None and self._jwks_uri == jwks_uri:
                return self._jwk_client
            client = PyJWKClient(
                jwks_uri,
                cache_jwk_set=True,
                lifespan=settings.oidc_jwks_cache_ttl_seconds,
                ssl_context=self._ssl_context(),
            )
            self._jwk_client = client
            self._jwks_uri = jwks_uri
            return client

    def verify_user_id(self, token: str) -> str | None:
        if not settings.oidc_enabled() or not settings.oidc_allowed_audiences:
            return None

        try:
            discovery = self._get_discovery()
            issuer = discovery["issuer"]
            jwks_uri = discovery["jwks_uri"]
            signing_key = self._get_jwk_client(jwks_uri).get_signing_key_from_jwt(token)
            payload = pyjwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256"],
                issuer=issuer,
                audience=settings.oidc_allowed_audiences,
                options={"require": ["exp", "nbf", "iss", "sub", "aud"]},
            )
        except (
            KeyError,
            ValueError,
            TypeError,
            httpx.HTTPError,
            PyJWKClientError,
            pyjwt.InvalidTokenError,
        ) as exc:
            logger.debug("Casdoor token verification failed: %s", exc)
            return None

        subject = payload.get("sub")
        if not isinstance(subject, str) or not subject:
            return None

        username_claim = (
            payload.get("preferred_username")
            or payload.get("name")
            or payload.get("email")
        )
        username = str(username_claim).strip() if username_claim else None
        picture = payload.get("picture")
        avatar_url = str(picture) if picture else None

        user = get_user_db().ensure_casdoor_user(subject, username or None, avatar_url)
        # Register the user's private skill space (idempotent). Mirrors the
        # login callback path so API-only callers (e.g. agent SDK) don't end up
        # without a personal folder.
        try:
            from ..registry import registry as _registry
            _registry.ensure_user_space(user.id)
        except Exception:
            logger.exception("Failed to ensure user space for %s", user.id)
        return user.id


_oidc_token_verifier = _CasdoorTokenVerifier()


def _resolve_local_user_from_token_payload(payload: dict[str, Any]) -> User | None:
    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject:
        return None

    user = get_user_db().get_by_id(subject)
    if user is not None:
        return user

    username_claim = payload.get("username")
    username = str(username_claim).strip() if username_claim is not None else None
    return get_user_db().ensure_local_user_from_claims(subject, username or None)


def get_current_user_id(request: Request) -> str:
    token = _extract_token(request)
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
    user = _resolve_local_user_from_token_payload(payload)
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


async def _verify_casdoor_token(token: str) -> str | None:
    import asyncio

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _oidc_token_verifier.verify_user_id, token)


async def require_write_access(request: Request) -> str | None:
    token = _extract_token(request)
    resolved_user_id: str | None = None
    if token is not None:
        try:
            resolved_user_id = get_current_user_id(request)
        except HTTPException:
            pass

        if resolved_user_id is None:
            resolved_user_id = await _verify_casdoor_token(token)

    if resolved_user_id is None and not get_registered_providers():
        return None

    if resolved_user_id is None:
        logger.warning(
            "Write auth rejected from %s",
            request.client.host if request.client else "unknown",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        )

    # Ensure the caller's private skill space is registered before any write
    # route resolves `_get_skill_dir` on `{user_id}/...`. Without this, a
    # caller with a valid local JWT after a server restart would get
    # 404 "Organization not found" on their own private org until some other
    # endpoint happened to call ensure_user_space.
    #
    # If registration FAILS (e.g. a public dynamic org has colliding name),
    # reject the request — continuing would let `{user_id}/...` paths resolve
    # against a non-private org, bypassing the is_user_org guard and writing
    # into the wrong namespace.
    try:
        from ..registry import registry as _registry
        _registry.ensure_user_space(resolved_user_id)
    except ValueError as exc:
        logger.error(
            "Refusing write auth for %s: user-space registration failed (%s)",
            resolved_user_id, exc,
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
            resolved_user_id,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="User private space is temporarily unavailable.",
        )
    return resolved_user_id


async def require_authenticated_user_id(request: Request) -> str:
    """Strong-auth dependency for /me/* routes.

    Unlike require_write_access, this refuses the no-OIDC downgrade path —
    personal views require a real identity.
    """
    user_id = await require_write_access(request)
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    return user_id


async def optional_user_id(request: Request) -> str | None:
    """Resolve a user_id if a valid token is present, otherwise None.

    Used by public endpoints that backfill per-user annotations (is_owner,
    is_installed) when the caller happens to be authenticated.

    Also opportunistically ensures the user's private skill space is registered,
    so restarts / local-JWT sessions don't leave `_user_orgs` out of sync with
    on-disk state.
    """
    if _extract_token(request) is None:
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
            # A read path can safely degrade to anonymous if the user's
            # private space cannot be registered (e.g. namespace collision);
            # returning the user_id here would let per-user annotations leak
            # against a non-private colliding org.
            logger.exception(
                "Optional-auth: user-space registration failed for %s; "
                "downgrading to anonymous for this request",
                user_id,
            )
            return None
    return user_id

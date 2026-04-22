from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx
from fastapi import APIRouter

from blade_auth_client import AuthConfig, OidcClient, TokenVerifier, create_auth_router
from blade_auth_client.errors import UserProvisionError
from blade_auth_client.fastapi import router as auth_router_module
from blade_auth_client.users import CasdoorClaims
from blade_auth_client.verifier import JwksCache

from ..config import settings
from .db import User, get_user_db

logger = logging.getLogger(__name__)


class SkillRegistryProvisioner:
    async def ensure_user(self, claims: CasdoorClaims) -> User:
        username = claims.preferred_username or claims.name or claims.email
        try:
            user = get_user_db().ensure_casdoor_user(
                claims.sub,
                username,
                claims.picture,
            )
        except Exception as exc:
            raise UserProvisionError("Failed to provision skill-registry user") from exc

        try:
            from ..registry import registry as _registry

            _registry.ensure_user_space(user.id)
        except Exception:
            logger.exception("Failed to ensure user space for %s", user.id)

        return user


@dataclass(slots=True)
class AuthRuntime:
    enabled: bool
    config: AuthConfig | None = None
    oidc_client: OidcClient | None = None
    verifier: TokenVerifier | None = None
    provisioner: SkillRegistryProvisioner | None = None
    router: APIRouter | None = None
    http_client: httpx.AsyncClient | None = None


_runtime: AuthRuntime | None = None
_runtime_signature: tuple[Any, ...] | None = None


def get_auth_runtime() -> AuthRuntime:
    global _runtime, _runtime_signature

    signature = (
        settings.auth_casdoor_endpoint,
        settings.auth_casdoor_client_id,
        settings.auth_casdoor_client_secret,
        settings.auth_casdoor_organization,
        settings.auth_casdoor_application,
        tuple(settings.auth_allowed_redirect_origins),
        settings.auth_callback_base_url,
        settings.auth_cookie_secure,
        settings.auth_jwks_cache_ttl_seconds,
        settings.oauth_tls_verify,
    )
    if _runtime is not None and signature == _runtime_signature:
        return _runtime

    _runtime_signature = signature
    _runtime = _build_auth_runtime()
    return _runtime


async def close_auth_runtime() -> None:
    global _runtime, _runtime_signature

    runtime = _runtime
    _runtime = None
    _runtime_signature = None
    if runtime is not None and runtime.http_client is not None:
        await runtime.http_client.aclose()


def _build_auth_runtime() -> AuthRuntime:
    if not settings.auth_enabled():
        return AuthRuntime(enabled=False)

    config = AuthConfig(
        casdoor_endpoint=settings.auth_casdoor_endpoint.rstrip("/"),
        casdoor_client_id=settings.auth_casdoor_client_id,
        casdoor_client_secret=settings.auth_casdoor_client_secret,
        casdoor_organization=settings.auth_casdoor_organization,
        casdoor_application=settings.auth_casdoor_application,
        cookie_name="blade_token",
        cookie_secure=settings.auth_cookie_secure,
        jwks_cache_ttl_seconds=settings.auth_jwks_cache_ttl_seconds,
        allowed_redirect_origins=list(settings.auth_allowed_redirect_origins),
        callback_base_url=_callback_url(),
    )
    http_client = httpx.AsyncClient(timeout=10.0, verify=settings.oauth_tls_verify)
    oidc_client = OidcClient(config, http_client=http_client)
    verifier = TokenVerifier(
        config,
        jwks_cache=JwksCache(
            config,
            http_client=http_client,
            oidc_client=oidc_client,
        ),
    )
    provisioner = SkillRegistryProvisioner()
    router = create_auth_router(
        config,
        verifier=verifier,
        provisioner=provisioner,
        oidc_client=oidc_client,
    )
    return AuthRuntime(
        enabled=True,
        config=config,
        oidc_client=oidc_client,
        verifier=verifier,
        provisioner=provisioner,
        router=router,
        http_client=http_client,
    )


_ROUTER_PREFIX = "/api/auth"
_FULL_CALLBACK_PATH = f"{_ROUTER_PREFIX}{auth_router_module.CALLBACK_PATH}"


def _callback_url() -> str:
    base = settings.auth_callback_base_url.rstrip("/")
    return f"{base}{_FULL_CALLBACK_PATH}"

from __future__ import annotations

from importlib import import_module
from typing import Any

__version__ = "0.2.0"

__all__ = [
    "AuthConfig",
    "AuthError",
    "AuthMiddleware",
    "CasdoorClaims",
    "CasdoorError",
    "ExpiredTokenError",
    "InvalidAudienceError",
    "InvalidTokenError",
    "JwksCache",
    "JwksUnavailableError",
    "LazyProvisioner",
    "OidcClient",
    "TokenVerifier",
    "UserProvisionError",
    "clear_session_cookie",
    "create_auth_router",
    "make_auth_middleware",
    "make_current_user_dep",
    "make_require_auth_dep",
    "read_session_token",
    "socketio_auth",
    "verify_token",
    "write_session_cookie",
]

_EXPORTS = {
    "AuthConfig": ("blade_auth_client.config", "AuthConfig"),
    "AuthError": ("blade_auth_client.errors", "AuthError"),
    "AuthMiddleware": ("blade_auth_client.socketio.middleware", "AuthMiddleware"),
    "CasdoorClaims": ("blade_auth_client.users.provisioner", "CasdoorClaims"),
    "CasdoorError": ("blade_auth_client.errors", "CasdoorError"),
    "ExpiredTokenError": ("blade_auth_client.errors", "ExpiredTokenError"),
    "InvalidAudienceError": ("blade_auth_client.errors", "InvalidAudienceError"),
    "InvalidTokenError": ("blade_auth_client.errors", "InvalidTokenError"),
    "JwksCache": ("blade_auth_client.verifier.jwks_cache", "JwksCache"),
    "JwksUnavailableError": ("blade_auth_client.errors", "JwksUnavailableError"),
    "LazyProvisioner": ("blade_auth_client.users.provisioner", "LazyProvisioner"),
    "OidcClient": ("blade_auth_client.casdoor.client", "OidcClient"),
    "TokenVerifier": ("blade_auth_client.verifier.token_verifier", "TokenVerifier"),
    "UserProvisionError": ("blade_auth_client.errors", "UserProvisionError"),
    "clear_session_cookie": ("blade_auth_client.cookie.policy", "clear_session_cookie"),
    "create_auth_router": ("blade_auth_client.fastapi.router", "create_auth_router"),
    "make_auth_middleware": ("blade_auth_client.socketio.middleware", "make_auth_middleware"),
    "make_current_user_dep": ("blade_auth_client.fastapi.deps", "make_current_user_dep"),
    "make_require_auth_dep": ("blade_auth_client.fastapi.deps", "make_require_auth_dep"),
    "read_session_token": ("blade_auth_client.cookie.policy", "read_session_token"),
    "socketio_auth": ("blade_auth_client.socketio.middleware", "socketio_auth"),
    "verify_token": ("blade_auth_client.verifier.token_verifier", "verify_token"),
    "write_session_cookie": ("blade_auth_client.cookie.policy", "write_session_cookie"),
}


def __getattr__(name: str) -> Any:
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    module_name, attribute_name = _EXPORTS[name]
    module = import_module(module_name)
    return getattr(module, attribute_name)

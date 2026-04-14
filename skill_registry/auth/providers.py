from __future__ import annotations

from authlib.integrations.starlette_client import OAuth

from ..config import settings

oauth = OAuth()
_registered_providers: list[str] = []


def _client_kwargs() -> dict[str, object]:
    return {
        "scope": "openid profile email",
        "token_endpoint_auth_method": "client_secret_post",
        "verify": settings.oauth_tls_verify,
    }


def register_providers() -> list[str]:
    global _registered_providers
    providers: list[str] = []

    if settings.oidc_enabled():
        oauth.register(
            name="casdoor",
            client_id=settings.oidc_client_id,
            client_secret=settings.oidc_client_secret,
            server_metadata_url=(
                f"{settings.oidc_issuer_url.rstrip('/')}/.well-known/openid-configuration"
            ),
            client_kwargs=_client_kwargs(),
        )
        providers.append("casdoor")

    _registered_providers = providers
    return list(_registered_providers)


def get_registered_providers() -> list[str]:
    return list(_registered_providers)

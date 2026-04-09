from __future__ import annotations

from authlib.integrations.starlette_client import OAuth

from ..config import settings

oauth = OAuth()
_registered_providers: list[str] = []


def _client_kwargs() -> dict[str, object]:
    return {
        "token_endpoint_auth_method": "client_secret_post",
        "verify": settings.oauth_tls_verify,
    }


def register_providers() -> list[str]:
    global _registered_providers
    providers: list[str] = []

    if settings.feishu_app_id and settings.feishu_app_secret:
        oauth.register(
            name="feishu",
            client_id=settings.feishu_app_id,
            client_secret=settings.feishu_app_secret,
            authorize_url="https://passport.feishu.cn/suite/passport/oauth/authorize",
            access_token_url="https://passport.feishu.cn/suite/passport/oauth/token",
            userinfo_endpoint="https://passport.feishu.cn/suite/passport/oauth/userinfo",
            client_kwargs=_client_kwargs(),
        )
        providers.append("feishu")

    if (
        settings.blade_agent_url
        and settings.blade_agent_client_id
        and settings.blade_agent_client_secret
    ):
        base_url = settings.blade_agent_url.rstrip("/")
        oauth.register(
            name="blade-agent",
            client_id=settings.blade_agent_client_id,
            client_secret=settings.blade_agent_client_secret,
            authorize_url=f"{base_url}/api/oauth/authorize",
            access_token_url=f"{base_url}/api/oauth/token",
            userinfo_endpoint=f"{base_url}/api/oauth/userinfo",
            client_kwargs=_client_kwargs(),
        )
        providers.append("blade-agent")

    _registered_providers = providers
    return list(_registered_providers)


def get_registered_providers() -> list[str]:
    return list(_registered_providers)

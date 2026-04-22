from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx

from blade_auth_client.casdoor.client import OidcClient
from blade_auth_client.errors import CasdoorError


@pytest.mark.asyncio
async def test_exchange_code_returns_access_token(auth_config, oidc_discovery) -> None:
    async with httpx.AsyncClient() as http_client:
        client = OidcClient(auth_config, http_client=http_client)
        with respx.mock(assert_all_called=True) as router:
            router.get(f"{auth_config.casdoor_endpoint}/.well-known/openid-configuration").mock(
                return_value=httpx.Response(200, json=oidc_discovery)
            )
            def _token_response(request: httpx.Request) -> httpx.Response:
                body = request.content.decode()
                assert "resource=" not in body
                return httpx.Response(200, json={"access_token": "access-token"})

            router.post(oidc_discovery["token_endpoint"]).mock(side_effect=_token_response)

            token = await client.exchange_code("code-123", auth_config.callback_base_url)

    assert token == "access-token"


@pytest.mark.asyncio
async def test_exchange_code_detects_error_on_200(auth_config, oidc_discovery) -> None:
    async with httpx.AsyncClient() as http_client:
        client = OidcClient(auth_config, http_client=http_client)
        with respx.mock(assert_all_called=True) as router:
            router.get(f"{auth_config.casdoor_endpoint}/.well-known/openid-configuration").mock(
                return_value=httpx.Response(200, json=oidc_discovery)
            )
            router.post(oidc_discovery["token_endpoint"]).mock(
                return_value=httpx.Response(
                    200,
                    json={"status": "error", "error": "invalid_grant", "msg": "bad authorization code"},
                )
            )

            with pytest.raises(CasdoorError, match="bad authorization code|invalid_grant"):
                await client.exchange_code("bad-code", auth_config.callback_base_url)


@pytest.mark.asyncio
async def test_userinfo_returns_claims(auth_config, oidc_discovery) -> None:
    async with httpx.AsyncClient() as http_client:
        client = OidcClient(auth_config, http_client=http_client)
        with respx.mock(assert_all_called=True) as router:
            router.get(f"{auth_config.casdoor_endpoint}/.well-known/openid-configuration").mock(
                return_value=httpx.Response(200, json=oidc_discovery)
            )
            router.get(oidc_discovery["userinfo_endpoint"]).mock(
                return_value=httpx.Response(
                    200,
                    json={"sub": "user-123", "email": "user@example.com", "preferred_username": "blade"},
                )
            )

            claims = await client.userinfo("access-token")

    assert claims["sub"] == "user-123"
    assert claims["preferred_username"] == "blade"


@pytest.mark.asyncio
async def test_build_authorize_url_includes_scopes(auth_config, oidc_discovery) -> None:
    async with httpx.AsyncClient() as http_client:
        client = OidcClient(auth_config, http_client=http_client)
        with respx.mock(assert_all_called=True) as router:
            router.get(f"{auth_config.casdoor_endpoint}/.well-known/openid-configuration").mock(
                return_value=httpx.Response(200, json=oidc_discovery)
            )

            url = await client.build_authorize_url(
                "state-123",
                auth_config.callback_base_url,
                scopes=["openid", "profile", "email"],
            )

    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    assert parsed.scheme == "https"
    assert query["scope"] == ["openid profile email"]
    assert query["state"] == ["state-123"]

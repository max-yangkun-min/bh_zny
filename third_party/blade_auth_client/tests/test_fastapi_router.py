from __future__ import annotations

import asyncio
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from blade_auth_client.casdoor.client import OidcClient
from blade_auth_client.config import AuthConfig
from blade_auth_client.fastapi.router import create_auth_router
from blade_auth_client.users.provisioner import CasdoorClaims
from blade_auth_client.verifier.jwks_cache import JwksCache
from blade_auth_client.verifier.token_verifier import TokenVerifier


@dataclass
class LocalUser:
    id: str
    username: str
    avatar_url: str | None = None


class RecordingProvisioner:
    def __init__(self) -> None:
        self.calls: list[CasdoorClaims] = []

    async def ensure_user(self, claims: CasdoorClaims) -> LocalUser:
        self.calls.append(claims)
        return LocalUser(
            id=f"local-{claims.sub}",
            username=claims.preferred_username or claims.sub,
            avatar_url=claims.picture,
        )


@pytest.fixture
def fastapi_auth_config(auth_config: AuthConfig) -> AuthConfig:
    return auth_config.model_copy(
        update={
            "cookie_name": "blade_session",
            "allowed_redirect_origins": ["https://blade.example"],
        }
    )


@pytest.fixture
def router_runtime(fastapi_auth_config: AuthConfig):
    oidc_http_client = httpx.AsyncClient()
    jwks_http_client = httpx.AsyncClient()
    oidc_client = OidcClient(fastapi_auth_config, http_client=oidc_http_client)
    verifier = TokenVerifier(
        fastapi_auth_config,
        jwks_cache=JwksCache(fastapi_auth_config, http_client=jwks_http_client),
    )
    provisioner = RecordingProvisioner()

    app = FastAPI()
    app.include_router(
        create_auth_router(
            fastapi_auth_config,
            verifier=verifier,
            provisioner=provisioner,
            oidc_client=oidc_client,
        ),
        prefix="/api/auth",
    )

    with TestClient(app) as client:
        yield {
            "client": client,
            "config": fastapi_auth_config,
            "provisioner": provisioner,
        }

    asyncio.run(oidc_http_client.aclose())
    asyncio.run(jwks_http_client.aclose())


def test_login_redirects_to_casdoor_with_state(
    router_runtime, oidc_discovery
) -> None:
    client = router_runtime["client"]
    config = router_runtime["config"]

    with respx.mock(assert_all_called=True) as router:
        router.get(f"{config.casdoor_endpoint}/.well-known/openid-configuration").mock(
            return_value=httpx.Response(200, json=oidc_discovery)
        )

        response = client.get(
            "/api/auth/login",
            params={"next": "https://blade.example/workbench"},
            follow_redirects=False,
        )

    assert response.status_code == 302
    parsed = urlparse(response.headers["location"])
    query = parse_qs(parsed.query)
    assert parsed.scheme == "https"
    assert parsed.netloc == "casdoor.example"
    assert query["scope"] == ["openid profile email"]
    assert len(query["state"][0]) > 10


def test_login_rejects_non_whitelisted_next(router_runtime) -> None:
    response = router_runtime["client"].get(
        "/api/auth/login",
        params={"next": "https://evil.example/steal"},
        follow_redirects=False,
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "next origin is not allowed"


def test_callback_exchanges_code_sets_cookie_and_redirects(
    router_runtime, oidc_discovery, rsa_keypair, issue_token
) -> None:
    client = router_runtime["client"]
    config = router_runtime["config"]
    token = issue_token(
        rsa_keypair["private_key"],
        kid=rsa_keypair["kid"],
        issuer=oidc_discovery["issuer"],
        audience=[config.casdoor_client_id],
        extra_claims={
            "sub": "user-123",
            "preferred_username": "blade",
            "picture": "https://cdn.example/avatar.png",
        },
    )

    with respx.mock(assert_all_called=True) as router:
        router.get(f"{config.casdoor_endpoint}/.well-known/openid-configuration").mock(
            return_value=httpx.Response(200, json=oidc_discovery)
        )
        router.post(oidc_discovery["token_endpoint"]).mock(
            return_value=httpx.Response(200, json={"access_token": token})
        )
        router.get(oidc_discovery["jwks_uri"]).mock(
            return_value=httpx.Response(200, json=rsa_keypair["jwks"])
        )

        login_response = client.get(
            "/api/auth/login",
            params={"next": "https://blade.example/workbench"},
            follow_redirects=False,
        )
        state = parse_qs(urlparse(login_response.headers["location"]).query)["state"][0]
        response = client.get(
            "/api/auth/oauth/casdoor/callback",
            params={"code": "code-123", "state": state},
            follow_redirects=False,
        )

    assert response.status_code == 302
    assert response.headers["location"] == "https://blade.example/workbench"
    assert client.cookies.get(config.cookie_name) == token
    assert f"{config.cookie_name}={token}" in response.headers["set-cookie"]


def test_callback_rejects_unknown_state(router_runtime) -> None:
    response = router_runtime["client"].get(
        "/api/auth/oauth/casdoor/callback",
        params={"code": "code-123", "state": "missing-state"},
        follow_redirects=False,
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Invalid state"


def test_callback_maps_casdoor_error_on_200_to_500(router_runtime, oidc_discovery) -> None:
    client = router_runtime["client"]
    config = router_runtime["config"]

    with respx.mock(assert_all_called=True) as router:
        router.get(f"{config.casdoor_endpoint}/.well-known/openid-configuration").mock(
            return_value=httpx.Response(200, json=oidc_discovery)
        )
        router.post(oidc_discovery["token_endpoint"]).mock(
            return_value=httpx.Response(
                200,
                json={
                    "status": "error",
                    "error": "invalid_grant",
                    "msg": "bad authorization code",
                },
            )
        )

        login_response = client.get(
            "/api/auth/login",
            params={"next": "https://blade.example/workbench"},
            follow_redirects=False,
        )
        state = parse_qs(urlparse(login_response.headers["location"]).query)["state"][0]
        response = client.get(
            "/api/auth/oauth/casdoor/callback",
            params={"code": "bad-code", "state": state},
            follow_redirects=False,
        )

    assert response.status_code == 500
    assert response.json()["detail"] == "bad authorization code"


def test_me_returns_flattened_user_with_valid_cookie(
    router_runtime, oidc_discovery, rsa_keypair, issue_token
) -> None:
    client = router_runtime["client"]
    config = router_runtime["config"]
    token = issue_token(
        rsa_keypair["private_key"],
        kid=rsa_keypair["kid"],
        issuer=oidc_discovery["issuer"],
        audience=[config.casdoor_client_id],
        extra_claims={
            "sub": "user-123",
            "preferred_username": "blade",
            "picture": "https://cdn.example/avatar.png",
        },
    )
    client.cookies.set(config.cookie_name, token)

    with respx.mock(assert_all_called=True) as router:
        router.get(f"{config.casdoor_endpoint}/.well-known/openid-configuration").mock(
            return_value=httpx.Response(200, json=oidc_discovery)
        )
        router.get(oidc_discovery["jwks_uri"]).mock(
            return_value=httpx.Response(200, json=rsa_keypair["jwks"])
        )

        response = client.get("/api/auth/me")

    assert response.status_code == 200
    assert response.json() == {
        "id": "local-user-123",
        "username": "blade",
        "avatar_url": "https://cdn.example/avatar.png",
        "token": token,
        "auth_type": "casdoor",
    }


def test_me_requires_authentication_without_cookie(router_runtime) -> None:
    response = router_runtime["client"].get("/api/auth/me")

    assert response.status_code == 401
    assert response.json()["detail"] == "Unauthorized"


def test_me_rejects_legacy_hs256_cookie(
    router_runtime, oidc_discovery, rsa_keypair, issue_token
) -> None:
    client = router_runtime["client"]
    config = router_runtime["config"]
    legacy_token = issue_token(
        rsa_keypair["private_key"],
        kid=rsa_keypair["kid"],
        issuer=oidc_discovery["issuer"],
        audience=[config.casdoor_client_id],
        algorithm="HS256",
        secret="shared-secret-that-is-long-enough",
    )
    client.cookies.set(config.cookie_name, legacy_token)

    with respx.mock(assert_all_called=True) as router:
        router.get(f"{config.casdoor_endpoint}/.well-known/openid-configuration").mock(
            return_value=httpx.Response(200, json=oidc_discovery)
        )
        router.get(oidc_discovery["jwks_uri"]).mock(
            return_value=httpx.Response(200, json=rsa_keypair["jwks"])
        )

        response = client.get("/api/auth/me")

    assert response.status_code == 401
    assert response.json()["detail"] == "Unauthorized"
    assert f"{config.cookie_name}=\"\"" in response.headers["set-cookie"]
    assert "Max-Age=0" in response.headers["set-cookie"]


def test_providers_returns_expected_structure(router_runtime) -> None:
    response = router_runtime["client"].get("/api/auth/providers")

    assert response.status_code == 200
    assert response.json() == {
        "providers": [{"name": "casdoor", "authorize_url": "/api/auth/login"}],
        "password_enabled": False,
    }


def test_logout_returns_logout_url_and_clears_cookie(router_runtime) -> None:
    client = router_runtime["client"]
    config = router_runtime["config"]
    client.cookies.set(config.cookie_name, "stale-token")

    response = client.post("/api/auth/logout")

    assert response.status_code == 200
    assert response.json() == {
        "logout_url": f"{config.casdoor_endpoint.rstrip('/')}/logout",
    }
    assert f"{config.cookie_name}=\"\"" in response.headers["set-cookie"]
    assert "Max-Age=0" in response.headers["set-cookie"]

from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from skill_registry.auth.db import close_user_db, configure_user_db
from skill_registry.auth.deps import require_write_access
from skill_registry.auth.routes import build_auth_router
from skill_registry.auth.setup import close_auth_runtime
from skill_registry.config import settings


@pytest.fixture(autouse=True)
def reset_auth_runtime():
    asyncio.run(close_auth_runtime())
    yield
    asyncio.run(close_auth_runtime())


@pytest.fixture
def user_db(monkeypatch: pytest.MonkeyPatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    db = configure_user_db("/tmp/test-auth.db", conn=conn)
    monkeypatch.setattr(settings, "auth_casdoor_endpoint", "https://casdoor.example.test")
    monkeypatch.setattr(settings, "auth_casdoor_client_id", "skill-registry-client")
    monkeypatch.setattr(settings, "auth_casdoor_client_secret", "skill-registry-secret")
    monkeypatch.setattr(settings, "auth_casdoor_organization", "blade-hq")
    monkeypatch.setattr(settings, "auth_casdoor_application", "skill-registry")
    monkeypatch.setattr(settings, "auth_shared_audience", "blade-shared")
    monkeypatch.setattr(settings, "auth_callback_base_url", "http://testserver")
    monkeypatch.setattr(settings, "auth_allowed_redirect_origins", ["http://frontend.example.test"])
    monkeypatch.setattr(settings, "auth_cookie_secure", False)
    monkeypatch.setattr(settings, "auth_jwks_cache_ttl_seconds", 300)
    monkeypatch.setattr(settings, "oauth_tls_verify", True)
    try:
        yield db
    finally:
        close_user_db()
        conn.close()


@pytest.fixture
def app(user_db) -> FastAPI:
    app = FastAPI()
    app.include_router(build_auth_router())

    @app.post("/protected")
    async def protected(user_id: str | None = Depends(require_write_access)):
        return {"user_id": user_id}

    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def oidc_discovery() -> dict[str, str]:
    return {
        "issuer": "https://casdoor.example.test",
        "authorization_endpoint": "https://casdoor.example.test/login/oauth/authorize",
        "token_endpoint": "https://casdoor.example.test/api/login/oauth/access_token",
        "userinfo_endpoint": "https://casdoor.example.test/api/userinfo",
        "jwks_uri": "https://casdoor.example.test/certs",
    }


@pytest.fixture
def rsa_keypair():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_numbers = private_key.public_key().public_numbers()

    def _encode_number(value: int) -> str:
        import base64

        raw = value.to_bytes((value.bit_length() + 7) // 8, "big")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    return {
        "private_key": private_key,
        "kid": "test-kid",
        "jwks": {
            "keys": [
                {
                    "kty": "RSA",
                    "alg": "RS256",
                    "use": "sig",
                    "kid": "test-kid",
                    "n": _encode_number(public_numbers.n),
                    "e": _encode_number(public_numbers.e),
                }
            ]
        },
    }


def _issue_token(
    private_key,
    *,
    subject: str = "casdoor-user-1",
    preferred_username: str = "alice",
    picture: str | None = "https://example.com/avatar.png",
) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, object] = {
        "iss": "https://casdoor.example.test",
        "aud": settings.auth_shared_audience,
        "sub": subject,
        "preferred_username": preferred_username,
        "exp": now + timedelta(minutes=5),
    }
    if picture is not None:
        payload["picture"] = picture
    return jwt.encode(
        payload,
        private_key,
        algorithm="RS256",
        headers={"kid": "test-kid"},
    )


def test_oauth_providers_alias_returns_casdoor(client: TestClient) -> None:
    response = client.get("/api/auth/oauth/providers")

    assert response.status_code == 200
    assert response.json() == {"providers": ["casdoor"]}


def test_authorize_alias_redirects_to_shared_login(client: TestClient) -> None:
    response = client.get(
        "/api/auth/oauth/casdoor/authorize",
        params={"redirect_uri": "http://frontend.example.test/workbench"},
        follow_redirects=False,
    )

    assert response.status_code == 307
    assert response.headers["location"] == (
        "http://testserver/api/auth/login?next=http%3A%2F%2Ffrontend.example.test%2Fworkbench"
    )


def test_login_redirects_to_casdoor_with_resource(
    client: TestClient,
    oidc_discovery: dict[str, str],
) -> None:
    with respx.mock(assert_all_called=True) as router:
        router.get(f"{settings.auth_casdoor_endpoint}/.well-known/openid-configuration").mock(
            return_value=httpx.Response(200, json=oidc_discovery)
        )

        response = client.get(
            "/api/auth/login",
            params={"next": "http://frontend.example.test/workbench"},
            follow_redirects=False,
        )

    assert response.status_code == 302
    parsed = urlparse(response.headers["location"])
    query = parse_qs(parsed.query)
    assert parsed.netloc == "casdoor.example.test"
    assert query["resource"] == [settings.auth_shared_audience]
    assert query["redirect_uri"] == ["http://testserver/api/auth/callback"]


def test_callback_sets_cookie_and_me_returns_session(
    client: TestClient,
    oidc_discovery: dict[str, str],
    rsa_keypair,
) -> None:
    token = _issue_token(rsa_keypair["private_key"])

    with respx.mock(assert_all_called=True) as router:
        router.get(f"{settings.auth_casdoor_endpoint}/.well-known/openid-configuration").mock(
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
            params={"next": "http://frontend.example.test/workbench"},
            follow_redirects=False,
        )
        state = parse_qs(urlparse(login_response.headers["location"]).query)["state"][0]
        callback_response = client.get(
            "/api/auth/callback",
            params={"code": "code-123", "state": state},
            follow_redirects=False,
        )

    assert callback_response.status_code == 302
    assert callback_response.headers["location"] == "http://frontend.example.test/workbench"
    assert f"blade_token={token}" in callback_response.headers["set-cookie"]

    me_response = client.get("/api/auth/me")
    assert me_response.status_code == 200
    assert me_response.json()["username"] == "alice"
    assert me_response.json()["token"] == token
    assert me_response.json()["auth_type"] == "casdoor"


def test_logout_clears_blade_token_cookie(client: TestClient) -> None:
    client.cookies.set("blade_token", "session-token")

    response = client.post("/api/auth/logout")

    assert response.status_code == 200
    assert response.json()["logout_url"] == "https://casdoor.example.test/logout"
    assert "blade_token=" in response.headers["set-cookie"]


def test_me_rejects_invalid_cookie_and_clears_it(client: TestClient) -> None:
    response = client.get(
        "/api/auth/me",
        headers={"Cookie": "blade_token=not-a-jwt"},
    )

    assert response.status_code == 401
    assert "blade_token=" in response.headers["set-cookie"]


def test_require_write_access_accepts_valid_bearer_token(
    client: TestClient,
    oidc_discovery: dict[str, str],
    rsa_keypair,
) -> None:
    token = _issue_token(rsa_keypair["private_key"], subject="writer-1", preferred_username="writer")

    with respx.mock(assert_all_called=True) as router:
        router.get(f"{settings.auth_casdoor_endpoint}/.well-known/openid-configuration").mock(
            return_value=httpx.Response(200, json=oidc_discovery)
        )
        router.get(oidc_discovery["jwks_uri"]).mock(
            return_value=httpx.Response(200, json=rsa_keypair["jwks"])
        )

        response = client.post(
            "/protected",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 200
    assert response.json()["user_id"]


def test_require_write_access_rejects_missing_token_when_auth_enabled(client: TestClient) -> None:
    response = client.post("/protected")

    assert response.status_code == 401


def test_validate_auth_security_rejects_partial_auth_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_casdoor_endpoint", "https://casdoor.example.test")
    monkeypatch.setattr(settings, "auth_casdoor_client_id", "")
    monkeypatch.setattr(settings, "auth_casdoor_client_secret", "")
    monkeypatch.setattr(settings, "auth_callback_base_url", "")

    with pytest.raises(ValueError, match="Incomplete auth configuration"):
        settings.validate_auth_security()


def test_auth_disabled_routes_and_write_dependency_downgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_casdoor_endpoint", "")
    monkeypatch.setattr(settings, "auth_casdoor_client_id", "")
    monkeypatch.setattr(settings, "auth_casdoor_client_secret", "")
    monkeypatch.setattr(settings, "auth_callback_base_url", "")
    asyncio.run(close_auth_runtime())

    app = FastAPI()
    app.include_router(build_auth_router())

    @app.post("/protected")
    async def protected(user_id: str | None = Depends(require_write_access)):
        return {"user_id": user_id}

    with TestClient(app) as test_client:
        providers = test_client.get("/api/auth/oauth/providers")
        protected = test_client.post("/protected")

    assert providers.status_code == 200
    assert providers.json() == {"providers": []}
    assert protected.status_code == 200
    assert protected.json() == {"user_id": None}

"""v3 PAT authentication tests.

Covers three scenarios:
a) SDK mock path: issue token → verify with PersonalAccessTokenManager
b) BladeAuth.verify() auto-routing by token prefix
c) FastAPI end-to-end: Bearer v3 PAT through deps
"""

from __future__ import annotations

import httpx
import pytest
from blade_auth_client import AuthConfig, BladeAuth, CasdoorClaims
from blade_auth_client.errors import InvalidTokenError
from blade_auth_client.pat import PAT_PREFIX, PersonalAccessTokenManager
import blade_auth_client.pat as pat_module
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from tests.auth_helpers import MockProvisioner


@pytest.mark.asyncio
async def test_pat_manager_round_trip() -> None:
    """a) SDK mock path: issue token → verify through registry."""
    config = AuthConfig(
        oauth={
            "client_id": "test",
            "client_secret": "test",
            "internal_endpoint": "http://localhost",
            "mock": True,
            "mock_users": [
                {
                    "sub": "user123",
                    "email": "test@example.com",
                    "preferred_username": "test",
                },
                {
                    "sub": "other-user",
                    "email": "other@example.com",
                    "preferred_username": "other",
                }
            ],
        },
    )
    manager = PersonalAccessTokenManager(config)

    # Issue a v3 PAT
    token = manager.issue(
        claims=CasdoorClaims(sub="user123", email="test@example.com"),
        name="test-token",
    )
    assert token.startswith(PAT_PREFIX), f"Token should start with {PAT_PREFIX}"
    assert "." not in token

    same_user_token = manager.issue(
        claims=CasdoorClaims(sub="user123", email="test@example.com"),
        name="same-user-token",
    )
    other_user_token = manager.issue(
        claims=CasdoorClaims(sub="other-user", email="other@example.com"),
        name="other-user-token",
    )
    assert other_user_token != token
    assert token == f"{PAT_PREFIX}user123"
    assert same_user_token == token
    assert other_user_token == f"{PAT_PREFIX}other-user"

    # 模拟 BA/SR 双进程：校验端没有签发端内存 registry，仍应按 mock user suffix 识别。
    pat_module._MOCK_PAT_REGISTRY.pop(token, None)
    payload = await manager.verify(token)
    assert payload["sub"] == "user123"
    assert payload["email"] == "test@example.com"
    assert payload["typ"] == "pat"

    # Verify with invalid token should fail
    with pytest.raises(InvalidTokenError):
        await manager.verify("sk-blade-v3-invalid-token-format")


@pytest.mark.asyncio
async def test_blade_auth_auto_routing() -> None:
    """b) BladeAuth.verify() auto-routes by prefix."""
    config = AuthConfig(
        oauth={
            "client_id": "test",
            "client_secret": "test",
            "internal_endpoint": "http://localhost",
            "mock": True,
            "mock_users": [
                {
                    "sub": "user456",
                    "email": "routing@example.com",
                    "preferred_username": "routeuser",
                }
            ],
        },
    )
    auth = BladeAuth(config, provisioner=MockProvisioner())

    # Issue v3 PAT
    manager = PersonalAccessTokenManager(config)
    token = manager.issue(
        claims=CasdoorClaims(
            sub="user456",
            email="routing@example.com",
            preferred_username="routeuser",
        ),
        name="routing-test",
    )

    # BladeAuth.verify should auto-route to PAT verification
    claims = await auth.verify(token)
    assert claims.sub == "user456"
    assert claims.email == "routing@example.com"

    # Construct an invalid token with wrong prefix to ensure it doesn't pass
    # (v2 prefix with v3 payload would fail validation)
    invalid_token = "sk-blade-v2-invalid-token-format"
    with pytest.raises(InvalidTokenError):
        await auth.verify(invalid_token)


@pytest.mark.asyncio
async def test_fastapi_bearer_v3_pat_in_real_mode_calls_blade_oauth(monkeypatch) -> None:
    """普通模式：Bearer v3 PAT 通过 SDK 请求 blade-oauth userinfo 后进入 SR deps。"""
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert (
            str(request.url) == "http://blade-oauth.internal:19000/api/v1/pat/userinfo"
        )
        assert request.headers["authorization"] == f"Bearer {PAT_PREFIX}{'d' * 32}"
        return httpx.Response(
            200,
            json={
                "typ": "pat",
                "sub": "real-user",
                "email": "real@example.com",
                "preferred_username": "realuser",
            },
        )

    config = AuthConfig(
        oauth={
            "client_id": "test",
            "client_secret": "test",
            "internal_endpoint": "http://blade-oauth.internal:19000",
            "mock": False,
        },
    )
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    # 直接替换 deps.get_auth，避免本地 .env/configs yaml 让 get_auth() 重建出 mock auth
    # 而丢弃这里注入的真实模式实例（与 auth_helpers.install_mock_auth 同一手法）。
    import skill_registry.auth.deps as deps_module

    auth = BladeAuth(config, provisioner=MockProvisioner(), http_client=http_client)
    monkeypatch.setattr(deps_module, "get_auth", lambda: auth)

    app = FastAPI()

    @app.get("/test/me-real")
    async def test_me_endpoint(request: Request):
        from skill_registry.auth.deps import get_current_user

        user = await get_current_user(request)
        return {"user_id": user.id, "username": user.username}

    try:
        response = TestClient(app).get(
            "/test/me-real",
            headers={"Authorization": f"Bearer {PAT_PREFIX}{'d' * 32}"},
        )

        assert response.status_code == 200
        assert response.json() == {"user_id": "real-user", "username": "realuser"}
        assert len(requests) == 1
    finally:
        await http_client.aclose()


@pytest.mark.asyncio
async def test_fastapi_bearer_v3_pat(monkeypatch) -> None:
    """c) FastAPI end-to-end: Bearer v3 PAT through deps."""
    # Configure auth with mock mode
    config = AuthConfig(
        oauth={
            "client_id": "test",
            "client_secret": "test",
            "internal_endpoint": "http://localhost",
            "mock": True,
            "mock_users": [
                {
                    "sub": "fastapi-user",
                    "email": "fastapi@example.com",
                    "preferred_username": "fastapiuser",
                }
            ],
        },
    )
    # 直接替换 deps.get_auth，避免本地 .env/configs yaml 让 get_auth() 重建实例。
    import skill_registry.auth.deps as deps_module

    auth = BladeAuth(config, provisioner=MockProvisioner())
    monkeypatch.setattr(deps_module, "get_auth", lambda: auth)

    # Create minimal test app
    app = FastAPI()

    @app.get("/test/me")
    async def test_me_endpoint(request: Request):
        from skill_registry.auth.deps import get_current_user

        user = await get_current_user(request)
        return {"user_id": user.id, "username": user.username}

    # Issue v3 PAT
    manager = PersonalAccessTokenManager(config)
    token = manager.issue(
        claims=CasdoorClaims(
            sub="fastapi-user",
            email="fastapi@example.com",
            preferred_username="fastapiuser",
        ),
        name="fastapi-test",
    )

    # Make request with Bearer token
    client = TestClient(app)
    response = client.get(
        "/test/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    if response.status_code != 200:
        print(f"Response status: {response.status_code}")
        print(f"Response body: {response.text}")
    assert response.status_code == 200
    data = response.json()
    assert data["user_id"] == "fastapi-user"
    assert data["username"] == "fastapiuser"

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from fastapi import Depends, FastAPI
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from skill_registry.auth.db import OAuthUserInfo, close_user_db, configure_user_db
from skill_registry.auth.deps import require_write_access
from skill_registry.auth.jwt import create_token
from skill_registry.auth.routes import router as auth_router
from skill_registry.config import DEFAULT_JWT_SECRET, settings


class _DummyOAuthClient:
    def __init__(self, userinfo: dict[str, str | None]):
        self._userinfo = userinfo

    async def authorize_redirect(self, request, redirect_uri: str, state: str):
        return RedirectResponse(
            f"https://provider.example.test/oauth?redirect_uri={quote(redirect_uri)}&state={state}",
            status_code=307,
        )

    async def authorize_access_token(self, request):
        return {"userinfo": self._userinfo}


@pytest.fixture
def user_db(monkeypatch: pytest.MonkeyPatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    db = configure_user_db("/tmp/test-auth.db", conn=conn)
    monkeypatch.setattr(settings, "jwt_secret", "test-jwt-secret")
    monkeypatch.setattr(settings, "api_key", "test-api-key")
    monkeypatch.setattr(settings, "oauth_allowed_redirect_origins", [])
    monkeypatch.setattr(settings, "oauth_callback_base_url", "")
    try:
        yield db
    finally:
        close_user_db()
        conn.close()


@pytest.fixture
def app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        SessionMiddleware,
        secret_key="test-jwt-secret",
        https_only=False,
        same_site="lax",
    )
    app.include_router(auth_router)

    @app.post("/protected")
    async def protected(_: str | None = Depends(require_write_access)):
        return {"ok": True}

    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


def test_find_or_create_oauth_user_links_by_union_id(user_db) -> None:
    first = user_db.find_or_create_oauth_user(
        "feishu",
        OAuthUserInfo(
            provider_user_id="open-1",
            union_id="union-shared",
            username="alice",
            avatar_url="https://example.com/alice.png",
        ),
    )

    second = user_db.find_or_create_oauth_user(
        "blade-agent",
        OAuthUserInfo(
            provider_user_id="blade-1",
            union_id="union-shared",
            username="alice-from-blade",
            avatar_url="https://example.com/blade.png",
        ),
    )

    rows = user_db._conn.execute(
        """
        SELECT provider, provider_user_id, union_id
        FROM oauth_accounts
        WHERE user_id = ?
        ORDER BY provider
        """,
        (first.id,),
    ).fetchall()

    assert second.id == first.id
    assert rows == [
        ("blade-agent", "blade-1", "union-shared"),
        ("feishu", "open-1", "union-shared"),
    ]


def test_authorize_rejects_untrusted_redirect_uri(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.routes as routes_module

    dummy = _DummyOAuthClient({"id": "user-1", "username": "alice", "avatar_url": None, "union_id": None})
    monkeypatch.setattr(routes_module, "get_registered_providers", lambda: ["blade-agent"])
    monkeypatch.setattr(routes_module.oauth, "create_client", lambda provider: dummy if provider == "blade-agent" else None)

    response = client.get(
        "/api/auth/oauth/blade-agent/authorize",
        params={"redirect_uri": "https://evil.example.com/callback"},
        follow_redirects=False,
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "Untrusted redirect_uri"}


def test_oauth_callback_issues_local_jwt(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.routes as routes_module

    dummy = _DummyOAuthClient(
        {
            "id": "blade-user-1",
            "username": "alice",
            "avatar_url": "https://example.com/avatar.png",
            "union_id": "union-1",
        }
    )
    monkeypatch.setattr(routes_module, "get_registered_providers", lambda: ["blade-agent"])
    monkeypatch.setattr(routes_module.oauth, "create_client", lambda provider: dummy if provider == "blade-agent" else None)

    authorize_response = client.get(
        "/api/auth/oauth/blade-agent/authorize",
        params={"redirect_uri": "http://localhost:6173/auth/callback/blade-agent?next=%2Ftools"},
        follow_redirects=False,
    )

    assert authorize_response.status_code == 307
    authorize_location = authorize_response.headers["location"]
    state = parse_qs(urlsplit(authorize_location).query)["state"][0]

    callback_response = client.get(
        f"/api/auth/oauth/blade-agent/callback?code=test-code&state={state}",
        follow_redirects=False,
    )

    assert callback_response.status_code == 302
    callback_location = callback_response.headers["location"]
    parsed = urlsplit(callback_location)
    query = parse_qs(parsed.query)

    assert parsed.scheme == "http"
    assert parsed.netloc == "localhost:6173"
    assert parsed.path == "/auth/callback/blade-agent"
    assert query["next"] == ["/tools"]
    token = query["token"][0]

    me_response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me_response.status_code == 200
    body = me_response.json()
    assert body["username"] == "alice"
    assert body["avatar_url"] == "https://example.com/avatar.png"
    assert isinstance(body["id"], str) and body["id"]

    oauth_row = user_db._conn.execute(
        """
        SELECT provider, provider_user_id, union_id
        FROM oauth_accounts
        WHERE user_id = ?
        """,
        (body["id"],),
    ).fetchone()
    assert oauth_row == ("blade-agent", "blade-user-1", "union-1")


def test_oauth_callback_overwrites_existing_token_query_param(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.routes as routes_module

    dummy = _DummyOAuthClient(
        {
            "id": "blade-user-2",
            "username": "alice",
            "avatar_url": "https://example.com/avatar.png",
            "union_id": "union-2",
        }
    )
    monkeypatch.setattr(routes_module, "get_registered_providers", lambda: ["blade-agent"])
    monkeypatch.setattr(routes_module.oauth, "create_client", lambda provider: dummy if provider == "blade-agent" else None)

    authorize_response = client.get(
        "/api/auth/oauth/blade-agent/authorize",
        params={"redirect_uri": "http://localhost:6173/auth/callback/blade-agent?token=evil&next=%2Ftools"},
        follow_redirects=False,
    )
    state = parse_qs(urlsplit(authorize_response.headers["location"]).query)["state"][0]

    callback_response = client.get(
        f"/api/auth/oauth/blade-agent/callback?code=test-code&state={state}",
        follow_redirects=False,
    )

    query = parse_qs(urlsplit(callback_response.headers["location"]).query)
    assert query["next"] == ["/tools"]
    assert "token" in query
    assert query["token"] != ["evil"]
    assert len(query["token"]) == 1


def test_oauth_callback_overwrites_existing_error_query_param(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.routes as routes_module

    class _FailingOAuthClient(_DummyOAuthClient):
        async def authorize_access_token(self, request):
            raise RuntimeError("boom")

    dummy = _FailingOAuthClient({})
    monkeypatch.setattr(routes_module, "get_registered_providers", lambda: ["blade-agent"])
    monkeypatch.setattr(routes_module.oauth, "create_client", lambda provider: dummy if provider == "blade-agent" else None)

    authorize_response = client.get(
        "/api/auth/oauth/blade-agent/authorize",
        params={"redirect_uri": "http://localhost:6173/auth/callback/blade-agent?error=evil&next=%2Ftools"},
        follow_redirects=False,
    )
    state = parse_qs(urlsplit(authorize_response.headers["location"]).query)["state"][0]

    callback_response = client.get(
        f"/api/auth/oauth/blade-agent/callback?code=test-code&state={state}",
        follow_redirects=False,
    )

    query = parse_qs(urlsplit(callback_response.headers["location"]).query)
    assert query["next"] == ["/tools"]
    assert query["error"] == ["boom"]


def test_require_write_access_accepts_jwt_and_api_key(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.deps as deps_module

    monkeypatch.setattr(deps_module, "get_registered_providers", lambda: ["blade-agent"])
    user = user_db.find_or_create_oauth_user(
        "blade-agent",
        OAuthUserInfo(
            provider_user_id="blade-2",
            union_id="union-2",
            username="bob",
            avatar_url=None,
        ),
    )
    token = create_token(user)

    jwt_response = client.post(
        "/protected",
        headers={"Authorization": f"Bearer {token}"},
    )
    api_key_response = client.post(
        "/protected",
        headers={"Authorization": "Bearer test-api-key"},
    )

    assert jwt_response.status_code == 200
    assert api_key_response.status_code == 200


def test_require_write_access_rejects_deleted_jwt_user(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.deps as deps_module

    monkeypatch.setattr(deps_module, "get_registered_providers", lambda: ["blade-agent"])
    user = user_db.find_or_create_oauth_user(
        "blade-agent",
        OAuthUserInfo(
            provider_user_id="blade-deleted",
            union_id="union-deleted",
            username="ghost",
            avatar_url=None,
        ),
    )
    token = create_token(user)
    user_db._conn.execute("DELETE FROM users WHERE id = ?", (user.id,))
    user_db._conn.commit()

    response = client.post(
        "/protected",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}


def test_find_or_create_oauth_user_recovers_missing_local_user(user_db) -> None:
    original = user_db.find_or_create_oauth_user(
        "blade-agent",
        OAuthUserInfo(
            provider_user_id="blade-stale",
            union_id="union-stale",
            username="stale-user",
            avatar_url="https://example.com/stale.png",
        ),
    )
    user_db._conn.execute("DELETE FROM users WHERE id = ?", (original.id,))
    user_db._conn.commit()

    recovered = user_db.find_or_create_oauth_user(
        "blade-agent",
        OAuthUserInfo(
            provider_user_id="blade-stale",
            union_id="union-stale",
            username="stale-user",
            avatar_url="https://example.com/recovered.png",
        ),
    )

    row = user_db._conn.execute(
        """
        SELECT user_id, avatar_url
        FROM oauth_accounts
        WHERE provider = ? AND provider_user_id = ?
        """,
        ("blade-agent", "blade-stale"),
    ).fetchone()

    assert recovered.id != original.id
    assert row == (recovered.id, "https://example.com/recovered.png")


def test_find_or_create_oauth_user_relinks_stale_binding_to_existing_union_user(user_db) -> None:
    active = user_db.find_or_create_oauth_user(
        "feishu",
        OAuthUserInfo(
            provider_user_id="open-active",
            union_id="union-shared-stale",
            username="active-user",
            avatar_url="https://example.com/active.png",
        ),
    )
    user_db._conn.execute(
        """
        INSERT INTO oauth_accounts (
            user_id, provider, provider_user_id, union_id, provider_username, avatar_url, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "missing-user-id",
            "blade-agent",
            "blade-stale-shared",
            "union-shared-stale",
            "stale-user",
            "https://example.com/stale.png",
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    user_db._conn.commit()

    recovered = user_db.find_or_create_oauth_user(
        "blade-agent",
        OAuthUserInfo(
            provider_user_id="blade-stale-shared",
            union_id="union-shared-stale",
            username="active-user",
            avatar_url="https://example.com/linked.png",
        ),
    )

    row = user_db._conn.execute(
        """
        SELECT user_id, avatar_url
        FROM oauth_accounts
        WHERE provider = ? AND provider_user_id = ?
        """,
        ("blade-agent", "blade-stale-shared"),
    ).fetchone()

    assert recovered.id == active.id
    assert row == (active.id, "https://example.com/linked.png")


def test_register_providers_enables_tls_verify_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import skill_registry.auth.providers as providers_module

    calls: list[dict] = []

    monkeypatch.setattr(settings, "feishu_app_id", "cli-demo")
    monkeypatch.setattr(settings, "feishu_app_secret", "secret-demo")
    monkeypatch.setattr(settings, "blade_agent_url", "")
    monkeypatch.setattr(settings, "blade_agent_client_id", "")
    monkeypatch.setattr(settings, "blade_agent_client_secret", "")
    monkeypatch.setattr(settings, "oauth_tls_verify", True)
    monkeypatch.setattr(
        providers_module.oauth,
        "register",
        lambda **kwargs: calls.append(kwargs),
    )

    providers = providers_module.register_providers()

    assert providers == ["feishu"]
    assert calls[0]["client_kwargs"] == {
        "token_endpoint_auth_method": "client_secret_post",
        "verify": True,
    }


def test_register_providers_can_disable_tls_verify_for_dev(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import skill_registry.auth.providers as providers_module

    calls: list[dict] = []

    monkeypatch.setattr(settings, "feishu_app_id", "")
    monkeypatch.setattr(settings, "feishu_app_secret", "")
    monkeypatch.setattr(settings, "blade_agent_url", "https://blade-agent.example.test")
    monkeypatch.setattr(settings, "blade_agent_client_id", "client-id")
    monkeypatch.setattr(settings, "blade_agent_client_secret", "client-secret")
    monkeypatch.setattr(settings, "oauth_tls_verify", False)
    monkeypatch.setattr(
        providers_module.oauth,
        "register",
        lambda **kwargs: calls.append(kwargs),
    )

    providers = providers_module.register_providers()

    assert providers == ["blade-agent"]
    assert calls[0]["client_kwargs"] == {
        "token_endpoint_auth_method": "client_secret_post",
        "verify": False,
    }


def test_validate_auth_security_rejects_default_secret_for_oauth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "jwt_secret", DEFAULT_JWT_SECRET)

    with pytest.raises(ValueError, match="must be explicitly set"):
        settings.validate_auth_security(["feishu"])


def test_validate_auth_security_rejects_short_secret_for_oauth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "jwt_secret", "short-secret-value")

    with pytest.raises(ValueError, match="at least 32 characters"):
        settings.validate_auth_security(["feishu"])


def test_require_write_access_keeps_legacy_open_mode(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.deps as deps_module

    monkeypatch.setattr(settings, "api_key", "")
    monkeypatch.setattr(deps_module, "get_registered_providers", lambda: [])

    response = client.post("/protected")
    assert response.status_code == 200


def test_require_write_access_rejects_unauthenticated_when_auth_enabled(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.deps as deps_module

    monkeypatch.setattr(deps_module, "get_registered_providers", lambda: ["blade-agent"])

    response = client.post("/protected")
    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}

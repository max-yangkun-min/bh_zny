from __future__ import annotations

import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, quote, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends, FastAPI
from fastapi.responses import RedirectResponse
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from skill_registry.auth.db import OAuthUserInfo, close_user_db, configure_user_db
from skill_registry.auth.deps import require_write_access
from skill_registry.auth.jwt import JWT_ALGORITHM, JWT_EXPIRY_HOURS, create_token
from skill_registry.auth.routes import router as auth_router
from skill_registry.config import DEFAULT_JWT_SECRET, settings
from skill_registry.main import SESSION_MAX_AGE_SECONDS


class _DummyOAuthClient:
    def __init__(self, userinfo: dict[str, str | None]):
        self._userinfo = userinfo
        self.authorize_calls: list[dict[str, object]] = []
        self.callback_calls: list[dict[str, object]] = []

    async def authorize_redirect(self, request, redirect_uri: str, state: str, **kwargs):
        del request
        self.authorize_calls.append(
            {
                "redirect_uri": redirect_uri,
                "state": state,
                "kwargs": kwargs,
            }
        )
        return RedirectResponse(
            f"https://provider.example.test/oauth?redirect_uri={quote(redirect_uri)}&state={state}",
            status_code=307,
        )

    async def authorize_access_token(self, request, **kwargs):
        del request
        self.callback_calls.append(kwargs)
        return {"userinfo": self._userinfo}


class _StaticSigningKey:
    def __init__(self, key) -> None:
        self.key = key


class _StaticSigningClient:
    def __init__(self, key) -> None:
        self._key = key

    def get_signing_key_from_jwt(self, token: str):
        return _StaticSigningKey(self._key)


@pytest.fixture
def user_db(monkeypatch: pytest.MonkeyPatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    db = configure_user_db("/tmp/test-auth.db", conn=conn)
    monkeypatch.setattr(settings, "jwt_secret", "test-jwt-secret-with-32-plus-chars")
    monkeypatch.setattr(settings, "oauth_allowed_redirect_origins", [])
    monkeypatch.setattr(settings, "oauth_callback_base_url", "")
    monkeypatch.setattr(settings, "oidc_issuer_url", "https://casdoor.example.test")
    monkeypatch.setattr(settings, "oidc_client_id", "skill-registry-client")
    monkeypatch.setattr(settings, "oidc_client_secret", "skill-registry-secret")
    monkeypatch.setattr(settings, "oidc_allowed_audiences", ["https://blade-hq.internal/api"])
    monkeypatch.setattr(settings, "oidc_jwks_cache_ttl_seconds", 300)
    monkeypatch.setattr(settings, "oauth_tls_verify", True)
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
        secret_key="test-jwt-secret-with-32-plus-chars",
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


@pytest.fixture
def https_client(app: FastAPI) -> TestClient:
    with TestClient(app, base_url="https://testserver") as test_client:
        yield test_client


@pytest.fixture
def oidc_keys():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private_key, private_key.public_key()


def _make_casdoor_token(
    private_key,
    *,
    sub: str = "casdoor-user-1",
    aud: str = "https://blade-hq.internal/api",
    preferred_username: str | None = "alice",
    name: str | None = None,
    picture: str | None = "https://example.com/avatar.png",
    include_nbf: bool = True,
) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, object] = {
        "iss": settings.oidc_issuer_url.rstrip("/"),
        "aud": aud,
        "sub": sub,
        "exp": now + timedelta(minutes=5),
    }
    if include_nbf:
        payload["nbf"] = now - timedelta(seconds=1)
    if preferred_username is not None:
        payload["preferred_username"] = preferred_username
    if name is not None:
        payload["name"] = name
    if picture is not None:
        payload["picture"] = picture
    return jwt.encode(
        payload,
        private_key,
        algorithm="RS256",
        headers={"kid": "test-kid"},
    )


def _patch_oidc_verifier(
    monkeypatch: pytest.MonkeyPatch,
    public_key,
) -> None:
    import skill_registry.auth.deps as deps_module

    verifier = deps_module._oidc_token_verifier
    monkeypatch.setattr(verifier, "_settings_signature", None, raising=False)
    monkeypatch.setattr(verifier, "_discovery_cache", None, raising=False)
    monkeypatch.setattr(verifier, "_discovery_cache_expires_at", 0.0, raising=False)
    monkeypatch.setattr(verifier, "_jwks_uri", None, raising=False)
    monkeypatch.setattr(verifier, "_jwk_client", None, raising=False)
    monkeypatch.setattr(
        verifier,
        "_fetch_discovery",
        lambda: {
            "issuer": settings.oidc_issuer_url.rstrip("/"),
            "jwks_uri": "https://casdoor.example.test/certs",
        },
    )
    monkeypatch.setattr(
        verifier,
        "_get_jwk_client",
        lambda jwks_uri: _StaticSigningClient(public_key),
    )


def test_find_or_create_oauth_user_ignores_union_id_for_linking(user_db) -> None:
    first = user_db.find_or_create_oauth_user(
        "casdoor",
        OAuthUserInfo(
            provider_user_id="casdoor-1",
            union_id="union-shared",
            username="alice",
            avatar_url="https://example.com/alice.png",
        ),
    )

    second = user_db.find_or_create_oauth_user(
        "casdoor",
        OAuthUserInfo(
            provider_user_id="casdoor-2",
            union_id="union-shared",
            username="alice",
            avatar_url="https://example.com/alice-2.png",
        ),
    )

    rows = user_db._conn.execute(
        """
        SELECT provider_user_id, union_id
        FROM oauth_accounts
        ORDER BY provider_user_id
        """
    ).fetchall()

    assert first.id != second.id
    assert rows == [("casdoor-1", "union-shared"), ("casdoor-2", "union-shared")]


def test_authorize_rejects_untrusted_redirect_uri(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.routes as routes_module

    dummy = _DummyOAuthClient({"sub": "user-1", "preferred_username": "alice", "picture": None})
    monkeypatch.setattr(routes_module, "get_registered_providers", lambda: ["casdoor"])
    monkeypatch.setattr(
        routes_module.oauth,
        "create_client",
        lambda provider: dummy if provider == "casdoor" else None,
    )

    response = client.get(
        "/api/auth/oauth/casdoor/authorize",
        params={"redirect_uri": "https://evil.example.com/callback"},
        follow_redirects=False,
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "Untrusted redirect_uri"}


def test_create_token_expires_in_one_week(user_db) -> None:
    user = user_db.create_oauth_user("alice")

    before = datetime.now(timezone.utc)
    token = create_token(user)
    payload = jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=[JWT_ALGORITHM],
        options={"verify_exp": False},
    )
    after = datetime.now(timezone.utc)

    assert isinstance(payload["exp"], (int, float))
    expires_at = datetime.fromtimestamp(float(payload["exp"]), timezone.utc)
    assert expires_at >= before + timedelta(hours=JWT_EXPIRY_HOURS) - timedelta(seconds=1)
    assert expires_at <= after + timedelta(hours=JWT_EXPIRY_HOURS) + timedelta(seconds=1)


def test_session_cookie_uses_one_week_max_age() -> None:
    assert SESSION_MAX_AGE_SECONDS == 60 * 60 * 24 * 7


def test_authorize_forwards_resource_audience_param(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    """authorize_redirect must pass the configured `resource` so Casdoor
    sets the token's `aud` to the product-level audience value (not the
    client_id). See issue #114."""
    import skill_registry.auth.routes as routes_module
    from skill_registry.config import DEFAULT_OIDC_RESOURCE_AUDIENCE

    del user_db
    dummy = _DummyOAuthClient({"sub": "user-1", "preferred_username": "alice", "picture": None})
    monkeypatch.setattr(routes_module, "get_registered_providers", lambda: ["casdoor"])
    monkeypatch.setattr(
        routes_module.oauth,
        "create_client",
        lambda provider: dummy if provider == "casdoor" else None,
    )
    monkeypatch.setattr(
        settings,
        "oauth_callback_base_url",
        "http://localhost:8765",
    )

    response = client.get(
        "/api/auth/oauth/casdoor/authorize",
        params={"redirect_uri": "http://localhost:6173/auth/callback/casdoor"},
        follow_redirects=False,
    )

    assert response.status_code == 307
    assert dummy.authorize_calls == [
        {
            "redirect_uri": "http://localhost:8765/api/auth/oauth/casdoor/callback",
            "state": dummy.authorize_calls[0]["state"],
            "kwargs": {"resource": DEFAULT_OIDC_RESOURCE_AUDIENCE},
        }
    ]


def test_oauth_callback_issues_local_jwt(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.routes as routes_module

    dummy = _DummyOAuthClient(
        {
            "sub": "casdoor-user-1",
            "preferred_username": "alice",
            "picture": "https://example.com/avatar.png",
        }
    )
    monkeypatch.setattr(routes_module, "get_registered_providers", lambda: ["casdoor"])
    monkeypatch.setattr(
        routes_module.oauth,
        "create_client",
        lambda provider: dummy if provider == "casdoor" else None,
    )

    authorize_response = client.get(
        "/api/auth/oauth/casdoor/authorize",
        params={"redirect_uri": "http://localhost:6173/auth/callback/casdoor?next=%2Ftools"},
        follow_redirects=False,
    )

    assert authorize_response.status_code == 307
    authorize_location = authorize_response.headers["location"]
    state = parse_qs(urlsplit(authorize_location).query)["state"][0]

    callback_response = client.get(
        f"/api/auth/oauth/casdoor/callback?code=test-code&state={state}",
        follow_redirects=False,
    )

    assert callback_response.status_code == 302
    callback_location = callback_response.headers["location"]
    set_cookie = callback_response.headers["set-cookie"]
    parsed = urlsplit(callback_location)
    query = parse_qs(parsed.query)

    assert parsed.scheme == "http"
    assert parsed.netloc == "localhost:6173"
    assert parsed.path == "/auth/callback/casdoor"
    assert query["next"] == ["/tools"]
    assert dummy.callback_calls == [{}]
    token = query["token"][0]
    lowered_cookie = set_cookie.lower()
    assert f"blade_token={token}" in set_cookie
    assert "httponly" in lowered_cookie
    assert "samesite=lax" in lowered_cookie
    assert "path=/" in lowered_cookie
    assert "secure" not in lowered_cookie
    assert "domain=" not in lowered_cookie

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
    assert oauth_row == ("casdoor", "casdoor-user-1", None)


def test_logout_clears_blade_token_cookie(client: TestClient) -> None:
    response = client.post("/api/auth/logout")

    assert response.status_code == 204
    set_cookie = response.headers["set-cookie"].lower()
    assert "blade_token=" in set_cookie
    assert "max-age=0" in set_cookie
    assert "path=/" in set_cookie
    assert "secure" not in set_cookie


def test_oauth_callback_sets_secure_cookie_for_https_requests(
    https_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.routes as routes_module

    dummy = _DummyOAuthClient(
        {
            "sub": "casdoor-user-https",
            "preferred_username": "alice",
            "picture": "https://example.com/avatar.png",
        }
    )
    monkeypatch.setattr(routes_module, "get_registered_providers", lambda: ["casdoor"])
    monkeypatch.setattr(
        routes_module.oauth,
        "create_client",
        lambda provider: dummy if provider == "casdoor" else None,
    )

    authorize_response = https_client.get(
        "/api/auth/oauth/casdoor/authorize",
        params={"redirect_uri": "https://localhost:6173/auth/callback/casdoor"},
        follow_redirects=False,
    )
    state = parse_qs(urlsplit(authorize_response.headers["location"]).query)["state"][0]

    callback_response = https_client.get(
        f"/api/auth/oauth/casdoor/callback?code=test-code&state={state}",
        follow_redirects=False,
    )

    assert callback_response.status_code == 302
    assert "secure" in callback_response.headers["set-cookie"].lower()


def test_logout_sets_secure_cookie_attribute_for_https_requests(
    https_client: TestClient,
) -> None:
    response = https_client.post("/api/auth/logout")

    assert response.status_code == 204
    assert "secure" in response.headers["set-cookie"].lower()


def test_oauth_callback_overwrites_existing_token_query_param(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.routes as routes_module

    dummy = _DummyOAuthClient(
        {
            "sub": "casdoor-user-2",
            "preferred_username": "alice",
            "picture": "https://example.com/avatar.png",
        }
    )
    monkeypatch.setattr(routes_module, "get_registered_providers", lambda: ["casdoor"])
    monkeypatch.setattr(
        routes_module.oauth,
        "create_client",
        lambda provider: dummy if provider == "casdoor" else None,
    )

    authorize_response = client.get(
        "/api/auth/oauth/casdoor/authorize",
        params={"redirect_uri": "http://localhost:6173/auth/callback/casdoor?token=evil&next=%2Ftools"},
        follow_redirects=False,
    )
    state = parse_qs(urlsplit(authorize_response.headers["location"]).query)["state"][0]

    callback_response = client.get(
        f"/api/auth/oauth/casdoor/callback?code=test-code&state={state}",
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
    monkeypatch.setattr(routes_module, "get_registered_providers", lambda: ["casdoor"])
    monkeypatch.setattr(
        routes_module.oauth,
        "create_client",
        lambda provider: dummy if provider == "casdoor" else None,
    )

    authorize_response = client.get(
        "/api/auth/oauth/casdoor/authorize",
        params={"redirect_uri": "http://localhost:6173/auth/callback/casdoor?error=evil&next=%2Ftools"},
        follow_redirects=False,
    )
    state = parse_qs(urlsplit(authorize_response.headers["location"]).query)["state"][0]

    callback_response = client.get(
        f"/api/auth/oauth/casdoor/callback?code=test-code&state={state}",
        follow_redirects=False,
    )

    query = parse_qs(urlsplit(callback_response.headers["location"]).query)
    assert query["next"] == ["/tools"]
    assert query["error"] == ["登录失败，请重试"]


def test_oauth_callback_uses_email_as_username_fallback(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.routes as routes_module

    dummy = _DummyOAuthClient(
        {
            "sub": "casdoor-user-email",
            "email": "alice@example.com",
            "picture": None,
        }
    )
    monkeypatch.setattr(routes_module, "get_registered_providers", lambda: ["casdoor"])
    monkeypatch.setattr(
        routes_module.oauth,
        "create_client",
        lambda provider: dummy if provider == "casdoor" else None,
    )

    authorize_response = client.get(
        "/api/auth/oauth/casdoor/authorize",
        params={"redirect_uri": "http://localhost:6173/auth/callback/casdoor"},
        follow_redirects=False,
    )
    state = parse_qs(urlsplit(authorize_response.headers["location"]).query)["state"][0]

    callback_response = client.get(
        f"/api/auth/oauth/casdoor/callback?code=test-code&state={state}",
        follow_redirects=False,
    )

    token = parse_qs(urlsplit(callback_response.headers["location"]).query)["token"][0]
    me_response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert me_response.status_code == 200
    assert me_response.json()["username"] == "alice@example.com"


def test_auth_me_accepts_blade_token_cookie(user_db, client: TestClient) -> None:
    user = user_db.create_oauth_user("cookie-alice")
    token = create_token(user)

    response = client.get(
        "/api/auth/me",
        headers={"Cookie": f"blade_token={token}"},
    )

    assert response.status_code == 200
    assert response.json()["id"] == user.id


def test_auth_me_lazily_provisions_local_user_from_shared_jwt(
    user_db,
    client: TestClient,
) -> None:
    issued_user = user_db.create_oauth_user("shared-alice", user_id="shared-user-1")
    token = create_token(issued_user)
    user_db._conn.execute("DELETE FROM users WHERE id = ?", (issued_user.id,))
    user_db._conn.commit()

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    provisioned = user_db.get_by_id(issued_user.id)

    assert response.status_code == 200
    assert response.json() == {
        "id": issued_user.id,
        "username": "shared-alice",
        "avatar_url": None,
    }
    assert provisioned is not None
    assert provisioned.username == "shared-alice"


def test_auth_me_rejects_shared_jwt_when_username_conflicts(
    user_db,
    client: TestClient,
) -> None:
    existing = user_db.create_oauth_user("taken-name")
    token = jwt.encode(
        {
            "sub": "shared-user-conflict",
            "username": existing.username,
            "type": "login",
            "exp": datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRY_HOURS),
        },
        settings.jwt_secret,
        algorithm=JWT_ALGORITHM,
    )

    response = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "User not found"}
    assert user_db.get_by_id("shared-user-conflict") is None


def test_require_write_access_accepts_blade_token_cookie(user_db, client: TestClient) -> None:
    user = user_db.create_oauth_user("cookie-bob")
    token = create_token(user)

    response = client.post(
        "/protected",
        headers={"Cookie": f"blade_token={token}"},
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_bearer_token_takes_priority_over_cookie(user_db, client: TestClient) -> None:
    user = user_db.create_oauth_user("priority-alice")
    token = create_token(user)

    response = client.get(
        "/api/auth/me",
        headers={
            "Authorization": "Bearer definitely-invalid",
            "Cookie": f"blade_token={token}",
        },
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid access token"}


def test_ensure_casdoor_user_refreshes_profile(user_db) -> None:
    user = user_db.ensure_casdoor_user(
        "casdoor-refresh",
        "alice",
        "https://example.com/old.png",
    )

    refreshed = user_db.ensure_casdoor_user(
        "casdoor-refresh",
        "alice@example.com",
        None,
    )

    assert refreshed.id == user.id
    assert refreshed.username == "alice@example.com"
    assert refreshed.avatar_url is None


def test_require_write_access_accepts_local_jwt_and_casdoor_token(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
    oidc_keys,
) -> None:
    import skill_registry.auth.deps as deps_module

    private_key, public_key = oidc_keys
    _patch_oidc_verifier(monkeypatch, public_key)
    monkeypatch.setattr(deps_module, "get_registered_providers", lambda: ["casdoor"])

    local_user = user_db.create_oauth_user("local-bob")
    local_token = create_token(local_user)
    casdoor_token = _make_casdoor_token(
        private_key,
        sub="casdoor-user-2",
        preferred_username="oidc-bob",
        picture=None,
    )

    jwt_response = client.post(
        "/protected",
        headers={"Authorization": f"Bearer {local_token}"},
    )
    casdoor_response = client.post(
        "/protected",
        headers={"Authorization": f"Bearer {casdoor_token}"},
    )

    assert jwt_response.status_code == 200
    assert casdoor_response.status_code == 200

    oauth_row = user_db._conn.execute(
        """
        SELECT provider, provider_user_id
        FROM oauth_accounts
        WHERE provider = ? AND provider_user_id = ?
        """,
        ("casdoor", "casdoor-user-2"),
    ).fetchone()
    assert oauth_row == ("casdoor", "casdoor-user-2")


def test_require_write_access_rejects_invalid_casdoor_claims(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
    oidc_keys,
) -> None:
    import skill_registry.auth.deps as deps_module

    private_key, public_key = oidc_keys
    _patch_oidc_verifier(monkeypatch, public_key)
    monkeypatch.setattr(deps_module, "get_registered_providers", lambda: ["casdoor"])

    token = _make_casdoor_token(
        private_key,
        aud="https://wrong-audience.example.test",
        include_nbf=False,
    )

    response = client.post(
        "/protected",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}


def test_oidc_discovery_refresh_is_serialized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import skill_registry.auth.deps as deps_module

    verifier = deps_module._oidc_token_verifier
    monkeypatch.setattr(settings, "oidc_issuer_url", "https://casdoor.example.test")
    monkeypatch.setattr(settings, "oidc_allowed_audiences", ["https://blade-hq.internal/api"])
    monkeypatch.setattr(settings, "oidc_jwks_cache_ttl_seconds", 300)
    monkeypatch.setattr(settings, "oauth_tls_verify", True)
    monkeypatch.setattr(verifier, "_settings_signature", None, raising=False)
    monkeypatch.setattr(verifier, "_discovery_cache", None, raising=False)
    monkeypatch.setattr(verifier, "_discovery_cache_expires_at", 0.0, raising=False)

    calls = 0
    calls_lock = threading.Lock()

    def fake_fetch() -> dict[str, str]:
        nonlocal calls
        time.sleep(0.05)
        with calls_lock:
            calls += 1
        return {
            "issuer": "https://casdoor.example.test",
            "jwks_uri": "https://casdoor.example.test/certs",
        }

    monkeypatch.setattr(verifier, "_fetch_discovery", fake_fetch)

    results: list[dict[str, str]] = []

    def worker() -> None:
        results.append(verifier._get_discovery())

    first = threading.Thread(target=worker)
    second = threading.Thread(target=worker)
    first.start()
    second.start()
    first.join()
    second.join()

    assert calls == 1
    assert results == [
        {
            "issuer": "https://casdoor.example.test",
            "jwks_uri": "https://casdoor.example.test/certs",
        },
        {
            "issuer": "https://casdoor.example.test",
            "jwks_uri": "https://casdoor.example.test/certs",
        },
    ]


def test_require_write_access_lazily_provisions_deleted_local_jwt_user(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.deps as deps_module

    monkeypatch.setattr(deps_module, "get_registered_providers", lambda: ["casdoor"])
    user = user_db.create_oauth_user("ghost")
    token = create_token(user)
    user_db._conn.execute("DELETE FROM users WHERE id = ?", (user.id,))
    user_db._conn.commit()

    response = client.post(
        "/protected",
        headers={"Authorization": f"Bearer {token}"},
    )

    provisioned = user_db.get_by_id(user.id)

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert provisioned is not None
    assert provisioned.username == "ghost"


def test_ensure_casdoor_user_recovers_missing_local_user(user_db) -> None:
    original = user_db.ensure_casdoor_user(
        "casdoor-stale",
        "stale-user",
        "https://example.com/stale.png",
    )
    user_db._conn.execute("DELETE FROM users WHERE id = ?", (original.id,))
    user_db._conn.commit()

    recovered = user_db.ensure_casdoor_user(
        "casdoor-stale",
        "stale-user",
        "https://example.com/recovered.png",
    )

    row = user_db._conn.execute(
        """
        SELECT user_id, avatar_url
        FROM oauth_accounts
        WHERE provider = ? AND provider_user_id = ?
        """,
        ("casdoor", "casdoor-stale"),
    ).fetchone()

    assert recovered.id == original.id
    assert row == (original.id, "https://example.com/recovered.png")


def test_register_providers_registers_casdoor_with_discovery_and_tls_verify(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import skill_registry.auth.providers as providers_module

    calls: list[dict] = []

    monkeypatch.setattr(settings, "oidc_issuer_url", "https://casdoor.example.test")
    monkeypatch.setattr(settings, "oidc_client_id", "client-id")
    monkeypatch.setattr(settings, "oidc_client_secret", "client-secret")
    monkeypatch.setattr(settings, "oauth_tls_verify", True)
    monkeypatch.setattr(
        providers_module.oauth,
        "register",
        lambda **kwargs: calls.append(kwargs),
    )

    providers = providers_module.register_providers()

    assert providers == ["casdoor"]
    assert calls[0]["server_metadata_url"] == (
        "https://casdoor.example.test/.well-known/openid-configuration"
    )
    assert calls[0]["client_kwargs"] == {
        "scope": "openid profile email",
        "token_endpoint_auth_method": "client_secret_post",
        "verify": True,
    }


def test_register_providers_can_disable_tls_verify_for_dev(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import skill_registry.auth.providers as providers_module

    calls: list[dict] = []

    monkeypatch.setattr(settings, "oidc_issuer_url", "https://casdoor.example.test")
    monkeypatch.setattr(settings, "oidc_client_id", "client-id")
    monkeypatch.setattr(settings, "oidc_client_secret", "client-secret")
    monkeypatch.setattr(settings, "oauth_tls_verify", False)
    monkeypatch.setattr(
        providers_module.oauth,
        "register",
        lambda **kwargs: calls.append(kwargs),
    )

    providers = providers_module.register_providers()

    assert providers == ["casdoor"]
    assert calls[0]["client_kwargs"] == {
        "scope": "openid profile email",
        "token_endpoint_auth_method": "client_secret_post",
        "verify": False,
    }


def test_validate_auth_security_rejects_missing_audiences(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "jwt_secret", "test-jwt-secret-with-32-plus-chars")
    monkeypatch.setattr(settings, "oidc_issuer_url", "https://casdoor.example.test")
    monkeypatch.setattr(settings, "oidc_client_id", "client-id")
    monkeypatch.setattr(settings, "oidc_client_secret", "client-secret")
    monkeypatch.setattr(settings, "oidc_allowed_audiences", [])

    with pytest.raises(ValueError, match="OIDC_ALLOWED_AUDIENCES"):
        settings.validate_auth_security(["casdoor"])


def test_validate_auth_security_rejects_default_secret_for_oauth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "jwt_secret", DEFAULT_JWT_SECRET)
    monkeypatch.setattr(settings, "oidc_issuer_url", "https://casdoor.example.test")
    monkeypatch.setattr(settings, "oidc_client_id", "client-id")
    monkeypatch.setattr(settings, "oidc_client_secret", "client-secret")
    monkeypatch.setattr(settings, "oidc_allowed_audiences", ["https://blade-hq.internal/api"])

    with pytest.raises(ValueError, match="must be explicitly set"):
        settings.validate_auth_security(["casdoor"])


def test_validate_auth_security_rejects_short_secret_for_oauth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "jwt_secret", "short-secret-value")
    monkeypatch.setattr(settings, "oidc_issuer_url", "https://casdoor.example.test")
    monkeypatch.setattr(settings, "oidc_client_id", "client-id")
    monkeypatch.setattr(settings, "oidc_client_secret", "client-secret")
    monkeypatch.setattr(settings, "oidc_allowed_audiences", ["https://blade-hq.internal/api"])

    with pytest.raises(ValueError, match="at least 32 characters"):
        settings.validate_auth_security(["casdoor"])


def test_validate_auth_security_rejects_partial_oidc_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "jwt_secret", "test-jwt-secret-with-32-plus-chars")
    monkeypatch.setattr(settings, "oidc_issuer_url", "https://casdoor.example.test")
    monkeypatch.setattr(settings, "oidc_client_id", "")
    monkeypatch.setattr(settings, "oidc_client_secret", "")
    monkeypatch.setattr(settings, "oidc_allowed_audiences", ["https://blade-hq.internal/api"])

    with pytest.raises(ValueError, match="Incomplete OIDC configuration"):
        settings.validate_auth_security([])


def test_require_write_access_keeps_open_mode_without_oidc(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.deps as deps_module

    monkeypatch.setattr(deps_module, "get_registered_providers", lambda: [])

    response = client.post("/protected")
    assert response.status_code == 200


def test_require_write_access_rejects_unauthenticated_when_auth_enabled(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    user_db,
) -> None:
    import skill_registry.auth.deps as deps_module

    monkeypatch.setattr(deps_module, "get_registered_providers", lambda: ["casdoor"])

    response = client.post("/protected")
    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}

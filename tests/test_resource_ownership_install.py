"""Resource ownership + install flow tests.

Covers the ``ResourceInstallation`` table, owner-based delete enforcement,
/api/me/resources install/uninstall/list, and the auto-install-on-create
behaviour for the creator.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import AsyncGenerator, Iterator

import pytest
from fastapi.testclient import TestClient

from skill_registry import database, main
import skill_registry.auth.deps as auth_deps
from skill_registry.auth.db import close_user_db, configure_user_db
from skill_registry.auth.jwt import create_token
from skill_registry.auth.db import User
from skill_registry.config import settings
from skill_registry.database import get_session


class _DummyWatcher:
    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None


class _DummyHealthChecker:
    def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None


@pytest.fixture
def user_db(monkeypatch: pytest.MonkeyPatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    db = configure_user_db("/tmp/test-resource-ownership.db", conn=conn)
    monkeypatch.setattr(settings, "jwt_secret", "test-jwt-secret-with-32-plus-chars")
    monkeypatch.setattr(settings, "oidc_issuer_url", "")
    monkeypatch.setattr(settings, "oidc_client_id", "")
    monkeypatch.setattr(settings, "oidc_client_secret", "")
    monkeypatch.setattr(settings, "oidc_allowed_audiences", [])
    try:
        yield db
    finally:
        close_user_db()
        conn.close()


@pytest.fixture
def users(user_db):
    alice = user_db.create_oauth_user("alice", user_id="alice-id")
    bob = user_db.create_oauth_user("bob", user_id="bob-id")
    return {"alice": alice, "bob": bob}


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, user_db) -> Iterator[TestClient]:
    database.configure_database("sqlite:///:memory:")
    main.app.dependency_overrides.clear()

    async def override_get_session() -> AsyncGenerator:
        async with database.async_session_factory() as session:
            yield session

    main.app.dependency_overrides[get_session] = override_get_session
    monkeypatch.setattr(main.search_engine, "init_embedding", lambda: None)
    monkeypatch.setattr(main.registry, "scan_all", lambda: None)
    monkeypatch.setattr(main.registry, "on_change", lambda callback: None)
    monkeypatch.setattr(main, "SkillWatcher", _DummyWatcher)
    monkeypatch.setattr(main, "HealthChecker", _DummyHealthChecker)
    # Keep the in-memory UserDB set up by the user_db fixture — main's lifespan
    # would otherwise replace it with the on-disk default.
    monkeypatch.setattr(main, "configure_user_db", lambda *a, **kw: user_db)
    # Pretend an OIDC provider is registered so require_authenticated_user_id
    # accepts Bearer session JWTs from our fixture users.
    monkeypatch.setattr(auth_deps, "get_registered_providers", lambda: ["casdoor"])

    with TestClient(main.app) as test_client:
        yield test_client

    main.app.dependency_overrides.clear()
    asyncio.run(database.engine.dispose())


def _auth_header(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_token(user)}"}


def _create_scenario(client: TestClient, name: str, headers: dict[str, str]) -> int:
    resp = client.post(
        "/api/resources",
        headers=headers,
        json={
            "type": "scenario",
            "subtype": "scenario",
            "driver": "",
            "name": name,
            "description": "",
            "tags": [],
            "config": {},
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def test_create_records_owner_and_auto_installs(client: TestClient, users):
    alice = users["alice"]
    rid = _create_scenario(client, "alice-scenario", _auth_header(alice))

    # Owner view via detail endpoint
    detail = client.get(f"/api/resources/{rid}", headers=_auth_header(alice))
    assert detail.status_code == 200
    body = detail.json()
    assert body["is_owner"] is True
    assert body["is_installed"] is True

    # Present in /me/resources
    mine = client.get("/api/me/resources", headers=_auth_header(alice))
    assert mine.status_code == 200
    assert [r["id"] for r in mine.json()["items"]] == [rid]


def test_delete_blocked_for_non_owner(client: TestClient, users):
    alice, bob = users["alice"], users["bob"]
    rid = _create_scenario(client, "alice-owns", _auth_header(alice))

    r = client.delete(f"/api/resources/{rid}", headers=_auth_header(bob))
    assert r.status_code == 403

    # Still there
    still = client.get(f"/api/resources/{rid}", headers=_auth_header(alice))
    assert still.status_code == 200


def test_delete_allowed_for_owner_cascades_installations(client: TestClient, users):
    alice, bob = users["alice"], users["bob"]
    rid = _create_scenario(client, "to-be-deleted", _auth_header(alice))

    # Bob installs too
    assert client.post(
        f"/api/me/resources/{rid}/install", headers=_auth_header(bob)
    ).status_code == 204
    assert len(client.get("/api/me/resources", headers=_auth_header(bob)).json()["items"]) == 1

    # Alice deletes
    r = client.delete(f"/api/resources/{rid}", headers=_auth_header(alice))
    assert r.status_code == 204

    # Bob's install row is gone via FK cascade
    assert client.get("/api/me/resources", headers=_auth_header(bob)).json()["items"] == []


def test_install_is_idempotent(client: TestClient, users):
    alice, bob = users["alice"], users["bob"]
    rid = _create_scenario(client, "shared", _auth_header(alice))

    for _ in range(3):
        r = client.post(f"/api/me/resources/{rid}/install", headers=_auth_header(bob))
        assert r.status_code == 204

    mine = client.get("/api/me/resources", headers=_auth_header(bob))
    assert mine.json()["total"] == 1


def test_uninstall_removes_from_my_list(client: TestClient, users):
    alice, bob = users["alice"], users["bob"]
    rid = _create_scenario(client, "fleeting", _auth_header(alice))
    client.post(f"/api/me/resources/{rid}/install", headers=_auth_header(bob))

    r = client.delete(f"/api/me/resources/{rid}/install", headers=_auth_header(bob))
    assert r.status_code == 204

    mine = client.get("/api/me/resources", headers=_auth_header(bob))
    assert mine.json()["items"] == []


def test_me_resources_scoped_per_user(client: TestClient, users):
    alice, bob = users["alice"], users["bob"]
    rid_a = _create_scenario(client, "alice-only", _auth_header(alice))

    # Bob sees nothing yet
    assert client.get("/api/me/resources", headers=_auth_header(bob)).json()["total"] == 0

    # Alice sees her own
    alice_list = client.get("/api/me/resources", headers=_auth_header(alice))
    assert [r["id"] for r in alice_list.json()["items"]] == [rid_a]

"""Integration tests for POST /api/skills/{org}/{name}/fork.

New contract: fork always lands in the caller's private user space
(`<USER_SKILL_PATH>/<user_id>/skills/`). Request body only carries
`target_name`; target_org is derived from the authenticated user.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import skill_registry.auth.deps as auth_deps
from skill_registry.auth.db import User, close_user_db, configure_user_db
from skill_registry.auth.jwt import create_token
from skill_registry.config import settings
from skill_registry.registry import registry
from skill_registry.routers.skills import router as skills_router


MINIMAL_SKILL_MD = """---
name: source
description: a skill to be forked
---
# source

Original content.
"""

MINIMAL_METADATA = """{
  "latest": "1.0.0",
  "release": "1.0.0",
  "versions": [
    {"version": "1.0.0", "created_at": "2026-04-16T00:00:00Z", "changelog": "initial"}
  ]
}"""


@pytest.fixture
def user_db(monkeypatch: pytest.MonkeyPatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    db = configure_user_db("/tmp/test-fork.db", conn=conn)
    monkeypatch.setattr(settings, "jwt_secret", "test-jwt-secret-with-32-plus-chars")
    monkeypatch.setattr(settings, "oidc_issuer_url", "")
    monkeypatch.setattr(settings, "oidc_client_id", "")
    monkeypatch.setattr(settings, "oidc_client_secret", "")
    monkeypatch.setattr(settings, "oidc_allowed_audiences", [])
    monkeypatch.setattr(auth_deps, "get_registered_providers", lambda: [])
    try:
        yield db
    finally:
        close_user_db()
        conn.close()


@pytest.fixture
def alice(user_db) -> User:
    return user_db.create_oauth_user("alice", user_id="alice-id")


@pytest.fixture
def bob(user_db) -> User:
    return user_db.create_oauth_user("bob", user_id="bob-id")


@pytest.fixture
def source_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Build a single public-org source skill and point USER_SKILL_PATH at tmp."""
    default_root = tmp_path / "default" / "skills"
    default_root.mkdir(parents=True)
    user_root = tmp_path / "users"
    user_root.mkdir()

    source_dir = default_root / "source"
    version_dir = source_dir / "versions" / "1.0.0"
    version_dir.mkdir(parents=True)
    (version_dir / "SKILL.md").write_text(MINIMAL_SKILL_MD)
    (source_dir / "metadata.json").write_text(MINIMAL_METADATA)

    monkeypatch.setattr(settings, "user_skill_path", str(user_root))
    monkeypatch.setattr(registry, "_org_map", {"default": default_root})
    monkeypatch.setattr(registry, "_user_orgs", set())
    registry._skills = {}
    registry.reload_skill("default/source")
    yield tmp_path


@pytest.fixture
def app(user_db, source_setup) -> FastAPI:
    app = FastAPI()
    app.include_router(skills_router, prefix="/api")
    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    with TestClient(app) as c:
        yield c


def _auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_token(user)}"}


# ---------------------------------------------------------------------------


def test_fork_requires_auth(client: TestClient):
    r = client.post(
        "/api/skills/default/source/fork",
        json={"target_name": "mine"},
    )
    assert r.status_code == 401


def test_fork_copies_to_user_space(
    client: TestClient, alice, user_db, source_setup
):
    """Fork lands under <user_skill_path>/<user_id>/skills/<target_name>."""
    r = client.post(
        "/api/skills/default/source/fork",
        json={"target_name": "mine"},
        headers=_auth(alice),
    )
    assert r.status_code == 201
    body = r.json()
    assert body == {"id": f"{alice.id}/mine", "org": alice.id, "name": "mine"}

    # Ownership claimed + auto-installed
    assert user_db.get_skill_owner(alice.id, "mine") == alice.id
    assert (alice.id, "mine") in set(user_db.list_installed_skills(alice.id))

    # Files copied to user space
    target_skill_md = source_setup / "users" / alice.id / "skills" / "mine" / "versions" / "1.0.0" / "SKILL.md"
    assert target_skill_md.is_file()

    # Registry picks it up + tracks it as user_org
    assert registry.get(f"{alice.id}/mine") is not None
    assert registry.is_user_org(alice.id)


def test_fork_default_target_name_collides_returns_409(
    client: TestClient, alice, source_setup
):
    """Second fork with the same target_name in the user's own space → 409."""
    r1 = client.post(
        "/api/skills/default/source/fork",
        json={"target_name": "mine"},
        headers=_auth(alice),
    )
    assert r1.status_code == 201

    r2 = client.post(
        "/api/skills/default/source/fork",
        json={"target_name": "mine"},
        headers=_auth(alice),
    )
    assert r2.status_code == 409


def test_fork_different_users_dont_collide(
    client: TestClient, alice, bob, source_setup
):
    """Alice and Bob can each have a `mine` — they go in separate private spaces."""
    assert client.post(
        "/api/skills/default/source/fork",
        json={"target_name": "mine"},
        headers=_auth(alice),
    ).status_code == 201
    assert client.post(
        "/api/skills/default/source/fork",
        json={"target_name": "mine"},
        headers=_auth(bob),
    ).status_code == 201


def test_fork_records_forked_from_metadata(
    client: TestClient, alice, source_setup
):
    """After fork, the new skill's metadata.json carries forked_from = source id."""
    from skill_registry.metadata import load_metadata

    r = client.post(
        "/api/skills/default/source/fork",
        json={"target_name": "mine"},
        headers=_auth(alice),
    )
    assert r.status_code == 201

    target_dir = source_setup / "users" / alice.id / "skills" / "mine"
    meta = load_metadata(target_dir)
    assert meta.forked_from == "default/source"

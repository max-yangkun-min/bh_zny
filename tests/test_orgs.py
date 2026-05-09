"""Integration tests for /api/orgs/* (dynamic org create/delete)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from skill_registry.auth.db import User, close_user_db, configure_user_db
from skill_registry.config import settings
from skill_registry.models import SkillInfo
from skill_registry.registry import registry
from skill_registry.routers.orgs import router as orgs_router
from skill_registry.routers.skills import router as skills_router
from tests.auth_helpers import install_mock_auth

_AUTH_HEADER_FACTORY = None


@pytest.fixture
def user_db(monkeypatch: pytest.MonkeyPatch):
    global _AUTH_HEADER_FACTORY
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    db = configure_user_db("/tmp/test-orgs.db", conn=conn)
    _, _AUTH_HEADER_FACTORY = install_mock_auth(monkeypatch)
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
def tmp_skill_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Real filesystem layout: tmp/default/skills/ as the only configured org."""
    root = tmp_path
    default_org_root = root / "default"
    default_skills_dir = default_org_root / "skills"
    default_skills_dir.mkdir(parents=True)
    monkeypatch.setattr(
        settings, "skill_paths", [str(default_skills_dir)]
    )
    monkeypatch.setattr(registry, "_org_map", {"default": default_skills_dir})
    monkeypatch.setattr(registry, "_skills", {})
    monkeypatch.setattr(registry, "_skill_flags", {})
    yield root


@pytest.fixture
def app(user_db, tmp_skill_paths) -> FastAPI:
    app = FastAPI()
    app.include_router(skills_router, prefix="/api")
    app.include_router(orgs_router, prefix="/api")
    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    with TestClient(app) as c:
        yield c


def _auth(user: User) -> dict[str, str]:
    assert _AUTH_HEADER_FACTORY is not None
    return _AUTH_HEADER_FACTORY(user)


# ---------------------------------------------------------------------------
# Create
# ---------------------------------------------------------------------------


def test_create_org_requires_auth(client: TestClient):
    r = client.post("/api/orgs", json={"name": "foo"})
    assert r.status_code == 401


def test_create_org_happy_path(client: TestClient, alice, tmp_skill_paths):
    r = client.post("/api/orgs", json={"name": "foo"}, headers=_auth(alice))
    assert r.status_code == 201
    assert r.json() == {"name": "foo"}

    # Registry now knows about it
    assert "foo" in registry.org_map
    # Filesystem shape matches existing convention
    expected = tmp_skill_paths / "foo" / "skills"
    assert expected.is_dir()


def test_create_org_rejects_duplicate(client: TestClient, alice):
    client.post("/api/orgs", json={"name": "foo"}, headers=_auth(alice))
    r = client.post("/api/orgs", json={"name": "foo"}, headers=_auth(alice))
    assert r.status_code == 409


def test_create_org_validates_name(client: TestClient, alice):
    bad_names = ["", "..", "a/b", "-foo", "foo bar"]
    for name in bad_names:
        r = client.post("/api/orgs", json={"name": name}, headers=_auth(alice))
        assert r.status_code == 400, f"expected 400 for name {name!r}, got {r.status_code}"


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------


def test_delete_empty_org_succeeds(client: TestClient, alice):
    client.post("/api/orgs", json={"name": "empty"}, headers=_auth(alice))
    r = client.delete("/api/orgs/empty", headers=_auth(alice))
    assert r.status_code == 204
    assert "empty" not in registry.org_map


def test_delete_org_requires_ownership_of_all_skills(
    client: TestClient, alice, bob, user_db, tmp_skill_paths
):
    """If org contains a skill owned by someone else, deletion is blocked."""
    # Create org as alice, then seed two skills under it — one owned by alice,
    # one owned by bob.
    client.post("/api/orgs", json={"name": "shared"}, headers=_auth(alice))
    shared_dir = tmp_skill_paths / "shared" / "skills"
    (shared_dir / "mine").mkdir()
    (shared_dir / "theirs").mkdir()
    # Register in-memory
    registry._skills["shared/mine"] = SkillInfo(
        id="shared/mine", name="mine", description="", content="",
        path=shared_dir / "mine",
    )
    registry._skills["shared/theirs"] = SkillInfo(
        id="shared/theirs", name="theirs", description="", content="",
        path=shared_dir / "theirs",
    )
    user_db.record_skill_owner("shared", "mine", alice.id)
    user_db.record_skill_owner("shared", "theirs", bob.id)

    r = client.delete("/api/orgs/shared", headers=_auth(alice))
    assert r.status_code == 403
    body = r.json()["detail"]
    assert "shared/theirs" in body["blocking_skills"]
    # Nothing deleted
    assert "shared" in registry.org_map
    assert (tmp_skill_paths / "shared").is_dir()


def test_delete_org_cascades_when_all_owned(
    client: TestClient, alice, user_db, tmp_skill_paths
):
    client.post("/api/orgs", json={"name": "mine"}, headers=_auth(alice))
    mine_dir = tmp_skill_paths / "mine" / "skills"
    (mine_dir / "one").mkdir()
    registry._skills["mine/one"] = SkillInfo(
        id="mine/one", name="one", description="", content="",
        path=mine_dir / "one",
    )
    user_db.record_skill_owner("mine", "one", alice.id)
    user_db.install_skill(alice.id, "mine", "one")

    r = client.delete("/api/orgs/mine", headers=_auth(alice))
    assert r.status_code == 204
    # Registry and filesystem both gone
    assert "mine" not in registry.org_map
    assert "mine/one" not in registry._skills
    assert not (tmp_skill_paths / "mine").exists()
    # DB rows cleaned up
    assert user_db.get_skill_owner("mine", "one") is None
    assert user_db.list_installed_skills(alice.id) == []


def test_delete_org_blocked_by_preset_skill(
    client: TestClient, alice, tmp_skill_paths
):
    """Preset skills (no owner) block org deletion — can't nuke system content."""
    client.post("/api/orgs", json={"name": "mix"}, headers=_auth(alice))
    mix_dir = tmp_skill_paths / "mix" / "skills"
    (mix_dir / "preset").mkdir()
    registry._skills["mix/preset"] = SkillInfo(
        id="mix/preset", name="preset", description="", content="",
        path=mix_dir / "preset",
    )
    # No ownership record = preset

    r = client.delete("/api/orgs/mix", headers=_auth(alice))
    assert r.status_code == 403


def test_delete_nonexistent_org_404(client: TestClient, alice):
    r = client.delete("/api/orgs/does-not-exist", headers=_auth(alice))
    assert r.status_code == 404


def test_delete_statically_configured_org_is_rejected(
    client: TestClient, alice, tmp_skill_paths
):
    """`default` comes from SKILL_REGISTRY_SKILL_PATHS (static). Even if it
    happens to be empty, the dynamic-org endpoint must not wipe its root.

    Previously delete_org only gated on ownership of contained skills; an
    authenticated user could DELETE /api/orgs/default when the org had no
    owned skills, and shutil.rmtree would wipe the system directory.
    """
    assert "default" in registry.org_map  # seeded by tmp_skill_paths fixture
    r = client.delete("/api/orgs/default", headers=_auth(alice))
    assert r.status_code == 403
    # Static org survived the rejection
    assert "default" in registry.org_map
    assert (tmp_skill_paths / "default" / "skills").is_dir()


def test_delete_org_requires_auth(client: TestClient):
    r = client.delete("/api/orgs/default")
    assert r.status_code == 401


# ---------------------------------------------------------------------------
# /api/skills/orgs response shape
# ---------------------------------------------------------------------------


def test_list_orgs_returns_string_array(client: TestClient):
    """`GET /api/skills/orgs` exposes a flat `orgs` array (directory names are
    expected to already be the desired display name; `org_options` carries the
    "我的"/is_mine annotations PR #133 added on top)."""
    r = client.get("/api/skills/orgs")
    assert r.status_code == 200
    body = r.json()
    assert body["orgs"] == ["default"]

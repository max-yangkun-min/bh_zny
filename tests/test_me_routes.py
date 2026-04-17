"""Integration tests for /api/me/* routes and skill delete ownership."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import skill_registry.auth.deps as auth_deps
from skill_registry.auth.db import close_user_db, configure_user_db
from skill_registry.auth.jwt import create_token
from skill_registry.auth.db import User
from skill_registry.config import settings
from skill_registry.models import SkillInfo
from skill_registry.registry import registry
from skill_registry.routers.me import router as me_router
from skill_registry.routers.skills import router as skills_router


@pytest.fixture
def user_db(monkeypatch: pytest.MonkeyPatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    db = configure_user_db("/tmp/test-me-routes.db", conn=conn)
    monkeypatch.setattr(settings, "jwt_secret", "test-jwt-secret-with-32-plus-chars")
    # no OIDC configured — so require_authenticated_user_id rejects unsigned requests,
    # but local session JWT (HS256) still works.
    monkeypatch.setattr(settings, "oidc_issuer_url", "")
    monkeypatch.setattr(settings, "oidc_client_id", "")
    monkeypatch.setattr(settings, "oidc_client_secret", "")
    monkeypatch.setattr(settings, "oidc_allowed_audiences", [])
    # Isolate from other tests that may have populated the provider registry.
    monkeypatch.setattr(auth_deps, "get_registered_providers", lambda: [])
    try:
        yield db
    finally:
        close_user_db()
        conn.close()


@pytest.fixture
def users(user_db):
    from datetime import datetime, timezone

    alice = user_db.create_oauth_user("alice", user_id="alice-id")
    bob = user_db.create_oauth_user("bob", user_id="bob-id")
    # Pre-mark both users as preset-bootstrapped so /me/skills doesn't
    # auto-install fixture skills. Tests that exercise bootstrap behavior
    # use a different fixture (see `fresh_user`).
    user_db.mark_presets_bootstrapped(alice.id)
    user_db.mark_presets_bootstrapped(bob.id)
    del datetime, timezone
    return {"alice": alice, "bob": bob}


@pytest.fixture
def fresh_user(user_db):
    """An un-bootstrapped user used to exercise preset auto-install."""
    return user_db.create_oauth_user("charlie", user_id="charlie-id")


@pytest.fixture
def seeded_registry(monkeypatch: pytest.MonkeyPatch):
    """Replace registry state with two fake skills for the duration of the test."""
    skills = {
        "acme/hello": SkillInfo(
            id="acme/hello",
            name="hello",
            description="hello skill",
            content="",
            path=Path("/tmp/fake/acme/skills/hello"),
        ),
        "acme/world": SkillInfo(
            id="acme/world",
            name="world",
            description="world skill",
            content="",
            path=Path("/tmp/fake/acme/skills/world"),
        ),
    }
    monkeypatch.setattr(registry, "_skills", skills)
    monkeypatch.setattr(registry, "_org_map", {"acme": Path("/tmp/fake/acme/skills")})
    yield skills


@pytest.fixture
def app(user_db, seeded_registry) -> FastAPI:
    app = FastAPI()
    app.include_router(skills_router, prefix="/api")
    app.include_router(me_router, prefix="/api")
    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    with TestClient(app) as c:
        yield c


def _auth_header(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_token(user)}"}


# ---------------------------------------------------------------------------
# /me/skills install / uninstall / list
# ---------------------------------------------------------------------------


def test_install_persists_and_shows_in_list(client: TestClient, users):
    alice = users["alice"]

    r = client.post("/api/me/skills/acme/hello/install", headers=_auth_header(alice))
    assert r.status_code == 204

    r = client.get("/api/me/skills", headers=_auth_header(alice))
    assert r.status_code == 200
    data = r.json()
    assert data["total"] == 1
    assert data["skills"][0]["id"] == "acme/hello"
    assert data["skills"][0]["is_installed"] is True
    assert data["skills"][0]["is_owner"] is False


def test_install_unknown_skill_404(client: TestClient, users):
    alice = users["alice"]
    r = client.post("/api/me/skills/acme/nonexistent/install", headers=_auth_header(alice))
    assert r.status_code == 404


def test_install_is_idempotent(client: TestClient, users):
    alice = users["alice"]
    assert client.post("/api/me/skills/acme/hello/install", headers=_auth_header(alice)).status_code == 204
    assert client.post("/api/me/skills/acme/hello/install", headers=_auth_header(alice)).status_code == 204
    r = client.get("/api/me/skills", headers=_auth_header(alice))
    assert r.json()["total"] == 1


def test_uninstall(client: TestClient, users):
    alice = users["alice"]
    client.post("/api/me/skills/acme/hello/install", headers=_auth_header(alice))
    r = client.delete("/api/me/skills/acme/hello/install", headers=_auth_header(alice))
    assert r.status_code == 204

    r = client.get("/api/me/skills", headers=_auth_header(alice))
    assert r.json()["total"] == 0


def test_install_scoped_per_user(client: TestClient, users):
    alice, bob = users["alice"], users["bob"]
    client.post("/api/me/skills/acme/hello/install", headers=_auth_header(alice))

    r_bob = client.get("/api/me/skills", headers=_auth_header(bob))
    assert r_bob.json()["total"] == 0


def test_me_requires_auth(client: TestClient):
    assert client.get("/api/me/skills").status_code == 401
    assert client.post("/api/me/skills/acme/hello/install").status_code == 401


# ---------------------------------------------------------------------------
# Preset skill auto-install (bootstrap)
# ---------------------------------------------------------------------------


def test_preset_bootstrap_auto_installs_for_fresh_user(client: TestClient, fresh_user, user_db):
    """First /me/skills hit installs all preset skills (those without an owner)."""
    assert not user_db.has_bootstrapped_presets(fresh_user.id)

    r = client.get("/api/me/skills", headers=_auth_header(fresh_user))
    assert r.status_code == 200
    data = r.json()
    ids = {s["id"] for s in data["skills"]}
    # Both seeded skills have no owner → both auto-installed
    assert ids == {"acme/hello", "acme/world"}
    assert user_db.has_bootstrapped_presets(fresh_user.id)


def test_preset_bootstrap_is_one_shot(client: TestClient, fresh_user, user_db):
    """Uninstalling a preset doesn't get reverted by a later bootstrap run."""
    # First call triggers bootstrap → both installed
    client.get("/api/me/skills", headers=_auth_header(fresh_user))

    # User explicitly uninstalls acme/hello
    r = client.delete(
        "/api/me/skills/acme/hello/install", headers=_auth_header(fresh_user)
    )
    assert r.status_code == 204

    # Subsequent /me/skills calls must not re-install
    r2 = client.get("/api/me/skills", headers=_auth_header(fresh_user))
    ids = {s["id"] for s in r2.json()["skills"]}
    assert ids == {"acme/world"}


def test_preset_bootstrap_skips_owned_skills(client: TestClient, fresh_user, user_db):
    """Skills with an owner are not auto-installed by bootstrap."""
    # Give acme/hello an explicit owner (NOT the fresh_user)
    user_db.record_skill_owner("acme", "hello", "someone-else")

    r = client.get("/api/me/skills", headers=_auth_header(fresh_user))
    ids = {s["id"] for s in r.json()["skills"]}
    assert ids == {"acme/world"}  # only the preset was installed


# ---------------------------------------------------------------------------
# Public /api/skills annotates is_owner / is_installed when authenticated
# ---------------------------------------------------------------------------


def test_public_list_annotates_for_authenticated(client: TestClient, users, user_db):
    alice = users["alice"]
    user_db.record_skill_owner("acme", "hello", alice.id)
    user_db.install_skill(alice.id, "acme", "world")

    r = client.get("/api/skills", headers=_auth_header(alice))
    assert r.status_code == 200
    by_id = {s["id"]: s for s in r.json()["skills"]}
    assert by_id["acme/hello"]["is_owner"] is True
    assert by_id["acme/hello"]["is_installed"] is False
    assert by_id["acme/world"]["is_owner"] is False
    assert by_id["acme/world"]["is_installed"] is True


def test_public_list_anonymous_has_null_flags(client: TestClient):
    r = client.get("/api/skills")
    assert r.status_code == 200
    for s in r.json()["skills"]:
        assert s["is_owner"] is None
        assert s["is_installed"] is None


# ---------------------------------------------------------------------------
# Delete respects ownership
# ---------------------------------------------------------------------------


def test_delete_blocked_when_not_owner(client: TestClient, users, user_db, tmp_path, monkeypatch):
    """Non-owner deleting an owned skill returns 403."""
    alice, bob = users["alice"], users["bob"]
    # Seed ownership; skill dir is filesystem-resolved so point org_map to tmp
    org_root = tmp_path / "acme" / "skills"
    skill_dir = org_root / "hello"
    skill_dir.mkdir(parents=True)
    monkeypatch.setattr(registry, "_org_map", {"acme": org_root})

    user_db.record_skill_owner("acme", "hello", alice.id)

    r = client.delete("/api/skills/acme/hello", headers=_auth_header(bob))
    assert r.status_code == 403
    assert skill_dir.exists()  # not deleted


def test_delete_allowed_for_owner(client: TestClient, users, user_db, tmp_path, monkeypatch):
    alice = users["alice"]
    org_root = tmp_path / "acme" / "skills"
    skill_dir = org_root / "hello"
    skill_dir.mkdir(parents=True)
    monkeypatch.setattr(registry, "_org_map", {"acme": org_root})

    user_db.record_skill_owner("acme", "hello", alice.id)
    user_db.install_skill(alice.id, "acme", "hello")

    r = client.delete("/api/skills/acme/hello", headers=_auth_header(alice))
    assert r.status_code == 204
    assert not skill_dir.exists()
    # Cascade: ownership + installations cleared
    assert user_db.get_skill_owner("acme", "hello") is None
    assert user_db.list_installed_skills(alice.id) == []


def test_delete_preset_skill_is_rejected(
    client: TestClient, users, tmp_path, monkeypatch
):
    """Skills with no ownership row are preset/system — nobody may delete them."""
    bob = users["bob"]
    org_root = tmp_path / "acme" / "skills"
    skill_dir = org_root / "hello"
    skill_dir.mkdir(parents=True)
    monkeypatch.setattr(registry, "_org_map", {"acme": org_root})

    r = client.delete("/api/skills/acme/hello", headers=_auth_header(bob))
    assert r.status_code == 403
    # Directory survived the rejected delete
    assert skill_dir.exists()


def test_delete_owned_skill_blocks_anonymous(client: TestClient, users, user_db, tmp_path, monkeypatch):
    """Owned skill must not be deletable by anonymous caller (no token)."""
    alice = users["alice"]
    org_root = tmp_path / "acme" / "skills"
    skill_dir = org_root / "hello"
    skill_dir.mkdir(parents=True)
    monkeypatch.setattr(registry, "_org_map", {"acme": org_root})

    user_db.record_skill_owner("acme", "hello", alice.id)

    # No Authorization header and no OIDC providers configured: require_write_access
    # returns None (downgrade mode), but ownership is set → must still 403.
    r = client.delete("/api/skills/acme/hello")
    assert r.status_code == 403
    assert skill_dir.exists()


def test_upload_claims_ownership_early(client: TestClient, users, user_db, tmp_path, monkeypatch):
    """Ownership must be recorded even if the upload fails later (claim-first semantics)."""
    import io
    import zipfile

    alice = users["alice"]
    org_root = tmp_path / "acme" / "skills"
    org_root.mkdir(parents=True)
    monkeypatch.setattr(registry, "_org_map", {"acme": org_root})
    # `registry.all_skills()` seed isn't needed for the upload path; ownership should
    # still be recorded regardless of the skill's presence in the in-memory registry.

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("SKILL.md", "# hello\n\nA hello skill.\n")
    buf.seek(0)

    resp = client.post(
        "/api/skills/acme/fresh/versions/1.0",
        headers=_auth_header(alice),
        files={"file": ("skill.zip", buf, "application/zip")},
        data={"changelog": ""},
    )
    assert resp.status_code == 200, resp.text
    assert user_db.get_skill_owner("acme", "fresh") == alice.id


def test_upload_to_preset_skill_is_rejected(
    client: TestClient, users, user_db, tmp_path, monkeypatch
):
    """A skill dir that exists WITHOUT ownership row is a preset — no upload allowed."""
    import io
    import zipfile

    alice = users["alice"]
    org_root = tmp_path / "acme" / "skills"
    preset_dir = org_root / "preset"
    preset_dir.mkdir(parents=True)
    # No ownership recorded — this is a "preset"
    monkeypatch.setattr(registry, "_org_map", {"acme": org_root})

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("SKILL.md", "# x\n\nhijack attempt.\n")
    buf.seek(0)

    resp = client.post(
        "/api/skills/acme/preset/versions/2.0",
        headers=_auth_header(alice),
        files={"file": ("skill.zip", buf, "application/zip")},
        data={"changelog": ""},
    )
    assert resp.status_code == 403
    # Ownership must not be auto-claimed despite the hijack attempt
    assert user_db.get_skill_owner("acme", "preset") is None


def test_set_release_on_preset_is_rejected(
    client: TestClient, users, tmp_path, monkeypatch
):
    """Preset skills (no ownership) cannot have their release changed by anyone."""
    from skill_registry.metadata import save_metadata
    from skill_registry.models import SkillMetadata, VersionInfo
    from datetime import datetime, timezone

    alice = users["alice"]
    org_root = tmp_path / "acme" / "skills"
    preset_dir = org_root / "preset"
    version_dir = preset_dir / "versions" / "1.0.0"
    version_dir.mkdir(parents=True)
    (version_dir / "SKILL.md").write_text("# preset\n\nsys skill\n")
    save_metadata(
        preset_dir,
        SkillMetadata(
            latest="1.0.0",
            release="1.0.0",
            versions=[VersionInfo(version="1.0.0", created_at=datetime.now(timezone.utc).isoformat())],
        ),
    )
    monkeypatch.setattr(registry, "_org_map", {"acme": org_root})

    resp = client.put(
        "/api/skills/acme/preset/release",
        headers=_auth_header(alice),
        json={"version": "1.0.0"},
    )
    assert resp.status_code == 403


def test_failed_first_upload_rolls_back_ownership_claim(
    client: TestClient, users, user_db, tmp_path, monkeypatch
):
    """Corrupt zip on first-ever upload must not leave the name squatted.

    Without rollback, `record_skill_owner` fires before extraction and the
    attacker keeps ownership of `acme/reserved` forever without a valid skill.
    """
    import io

    alice = users["alice"]
    org_root = tmp_path / "acme" / "skills"
    org_root.mkdir(parents=True)
    monkeypatch.setattr(registry, "_org_map", {"acme": org_root})

    # Not a valid zip
    buf = io.BytesIO(b"not a zip file")

    resp = client.post(
        "/api/skills/acme/reserved/versions/1.0",
        headers=_auth_header(alice),
        files={"file": ("skill.zip", buf, "application/zip")},
        data={"changelog": ""},
    )
    assert resp.status_code == 400
    # Ownership row reverted — anyone else can still try uploading this name
    assert user_db.get_skill_owner("acme", "reserved") is None

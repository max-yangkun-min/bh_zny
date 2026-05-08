"""Tests for the per-user private skill space."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import skill_registry.auth.deps as auth_deps
from skill_registry.auth.db import User, close_user_db, configure_user_db
from skill_registry.config import settings
from skill_registry.models import SkillInfo
from skill_registry.registry import registry
from skill_registry.routers.me import router as me_router
from skill_registry.routers.orgs import router as orgs_router
from skill_registry.routers.skills import router as skills_router
from tests.auth_helpers import disabled_auth, install_mock_auth

_AUTH_HEADER_FACTORY = None


@pytest.fixture
def user_db(monkeypatch: pytest.MonkeyPatch):
    global _AUTH_HEADER_FACTORY
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    db = configure_user_db("/tmp/test-user-space.db", conn=conn)
    _, _AUTH_HEADER_FACTORY = install_mock_auth(monkeypatch)
    try:
        yield db
    finally:
        close_user_db()
        conn.close()


@pytest.fixture
def alice(user_db) -> User:
    alice = user_db.create_oauth_user("alice", user_id="alice-id")
    user_db.mark_presets_bootstrapped(alice.id)
    return alice


@pytest.fixture
def bob(user_db) -> User:
    bob = user_db.create_oauth_user("bob", user_id="bob-id")
    user_db.mark_presets_bootstrapped(bob.id)
    return bob


@pytest.fixture
def tmp_layout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Set up a tmp layout: one public org + configured user_skill_path."""
    default_root = tmp_path / "default" / "skills"
    default_root.mkdir(parents=True)
    user_root = tmp_path / "users"
    user_root.mkdir()
    monkeypatch.setattr(settings, "user_skill_path", str(user_root))
    monkeypatch.setattr(registry, "_org_map", {"default": default_root})
    monkeypatch.setattr(registry, "_user_orgs", set())
    monkeypatch.setattr(registry, "_skills", {})
    yield tmp_path


@pytest.fixture
def app(user_db, tmp_layout) -> FastAPI:
    app = FastAPI()
    app.include_router(skills_router, prefix="/api")
    app.include_router(me_router, prefix="/api")
    app.include_router(orgs_router, prefix="/api")
    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    with TestClient(app) as c:
        yield c


def _auth(user: User) -> dict[str, str]:
    assert _AUTH_HEADER_FACTORY is not None
    return _AUTH_HEADER_FACTORY(user)


def _seed_public_skill(tmp_layout: Path, name: str, desc: str) -> SkillInfo:
    """Create a skill in the public `default` org and register it."""
    skill_dir = tmp_layout / "default" / "skills" / name
    skill_dir.mkdir(parents=True)
    info = SkillInfo(
        id=f"default/{name}",
        name=name,
        description=desc,
        content="",
        path=skill_dir,
    )
    registry._skills[info.id] = info
    return info


def _seed_user_skill(
    tmp_layout: Path, user_id: str, name: str, desc: str
) -> SkillInfo:
    user_skills = tmp_layout / "users" / user_id / "skills"
    user_skills.mkdir(parents=True, exist_ok=True)
    skill_dir = user_skills / name
    skill_dir.mkdir()
    info = SkillInfo(
        id=f"{user_id}/{name}",
        name=name,
        description=desc,
        content="",
        path=skill_dir,
    )
    registry._skills[info.id] = info
    registry._org_map[user_id] = user_skills
    registry._user_orgs.add(user_id)
    return info


# ---------------------------------------------------------------------------


def test_ensure_user_space_is_idempotent(tmp_layout, alice):
    first = registry.ensure_user_space(alice.id)
    second = registry.ensure_user_space(alice.id)
    assert first == second
    assert first.is_dir()
    assert alice.id in registry.org_map
    assert registry.is_user_org(alice.id)


def test_public_list_hides_other_users_private_skills(
    client: TestClient, alice, bob, tmp_layout
):
    """Alice's /api/skills must not include bob/*."""
    _seed_public_skill(tmp_layout, "public-a", "public desc")
    _seed_user_skill(tmp_layout, bob.id, "private-b", "bob's private")
    _seed_user_skill(tmp_layout, alice.id, "private-a", "alice's private")

    r = client.get("/api/skills", headers=_auth(alice))
    assert r.status_code == 200
    ids = {s["id"] for s in r.json()["skills"]}
    assert "default/public-a" in ids
    assert f"{alice.id}/private-a" in ids
    # Bob's private must not leak to Alice
    assert f"{bob.id}/private-b" not in ids


def test_anonymous_list_excludes_all_user_skills(
    client: TestClient, alice, tmp_layout
):
    _seed_public_skill(tmp_layout, "public-a", "public desc")
    _seed_user_skill(tmp_layout, alice.id, "private-a", "alice's private")

    r = client.get("/api/skills")
    assert r.status_code == 200
    ids = {s["id"] for s in r.json()["skills"]}
    assert ids == {"default/public-a"}


def test_list_dedups_by_name_and_description_preferring_user_copy(
    client: TestClient, alice, tmp_layout
):
    """Public source + user copy with same (name, description) → only user copy shown."""
    _seed_public_skill(tmp_layout, "doris", "doris connector")
    _seed_user_skill(tmp_layout, alice.id, "doris", "doris connector")

    r = client.get("/api/skills", headers=_auth(alice))
    assert r.status_code == 200
    ids = [s["id"] for s in r.json()["skills"]]
    # Only the user's own copy remains
    assert ids == [f"{alice.id}/doris"]


def test_list_does_not_collapse_two_distinct_public_skills(
    client: TestClient, alice, tmp_layout
):
    """Two different PUBLIC skills with colliding (name, description) must
    both remain visible to a logged-in user. Only user-vs-public collapsing
    is intended; public-vs-public is not."""
    # Pretend there are two public orgs with a same-named skill
    other_root = tmp_layout / "other" / "skills"
    other_root.mkdir(parents=True)
    registry._org_map["other"] = other_root

    _seed_public_skill(tmp_layout, "dup", "shared desc")
    # Manually seed a second public one in `other`
    other_skill_dir = other_root / "dup"
    other_skill_dir.mkdir()
    from skill_registry.models import SkillInfo
    registry._skills["other/dup"] = SkillInfo(
        id="other/dup", name="dup", description="shared desc", content="",
        path=other_skill_dir,
    )

    r = client.get("/api/skills", headers=_auth(alice))
    assert r.status_code == 200
    ids = {s["id"] for s in r.json()["skills"]}
    # Both public entries remain — only user-copy vs public is collapsed
    assert "default/dup" in ids
    assert "other/dup" in ids


def test_detail_404_for_other_users_private_skill(
    client: TestClient, alice, bob, tmp_layout
):
    _seed_user_skill(tmp_layout, bob.id, "secret", "bob secret")
    r = client.get(f"/api/skills/{bob.id}/secret", headers=_auth(alice))
    assert r.status_code == 404


def test_orgs_endpoint_filters_by_caller(
    client: TestClient, alice, bob, tmp_layout
):
    _seed_user_skill(tmp_layout, alice.id, "x", "x")
    _seed_user_skill(tmp_layout, bob.id, "y", "y")

    # Alice sees default + her own id, not bob's
    r = client.get("/api/skills/orgs", headers=_auth(alice))
    assert r.status_code == 200
    alice_orgs = set(r.json()["orgs"])
    assert "default" in alice_orgs
    assert alice.id in alice_orgs
    assert bob.id not in alice_orgs
    alice_options = {item["id"]: item for item in r.json()["org_options"]}
    assert alice_options[alice.id]["display_name"] == "我的"
    assert alice_options[alice.id]["kind"] == "personal"
    assert alice_options[alice.id]["is_mine"] is True
    assert alice_options["default"]["display_name"] == "default"
    assert alice_options["default"]["is_mine"] is False

    # Anonymous sees only public orgs
    r_anon = client.get("/api/skills/orgs")
    anon_orgs = set(r_anon.json()["orgs"])
    assert "default" in anon_orgs
    assert alice.id not in anon_orgs
    assert bob.id not in anon_orgs
    anon_options = {item["id"]: item for item in r_anon.json()["org_options"]}
    assert anon_options["default"]["display_name"] == "default"
    assert anon_options["default"]["is_mine"] is False


def test_fork_from_other_users_private_skill_is_404(
    client: TestClient, alice, bob, tmp_layout
):
    """Forking another user's private skill must not leak its files."""
    _seed_user_skill(tmp_layout, bob.id, "secret", "bob secret")
    r = client.post(
        f"/api/skills/{bob.id}/secret/fork",
        json={"target_name": "stolen"},
        headers=_auth(alice),
    )
    assert r.status_code == 404
    # Alice did not get a copy on disk
    stolen = tmp_layout / "users" / alice.id / "skills" / "stolen"
    assert not stolen.exists()


def test_install_rejects_other_users_private_skill(
    client: TestClient, alice, bob, user_db, tmp_layout
):
    """Install on another user's private skill must return 404 and not write a row."""
    _seed_user_skill(tmp_layout, bob.id, "secret", "bob secret")

    r = client.post(
        f"/api/me/skills/{bob.id}/secret/install",
        headers=_auth(alice),
    )
    assert r.status_code == 404
    assert (bob.id, "secret") not in set(user_db.list_installed_skills(alice.id))


def test_me_skills_filters_stale_cross_user_install_rows(
    client: TestClient, alice, bob, user_db, tmp_layout
):
    """Even if a stale install row exists, /me/skills must not leak it."""
    _seed_user_skill(tmp_layout, bob.id, "secret", "bob secret")
    # Simulate pre-existing stale row (written before the install guard)
    user_db.install_skill(alice.id, bob.id, "secret")

    r = client.get("/api/me/skills", headers=_auth(alice))
    assert r.status_code == 200
    ids = {s["id"] for s in r.json()["skills"]}
    assert f"{bob.id}/secret" not in ids


def test_ensure_user_space_rejects_conflicting_existing_org(
    tmp_layout, alice, monkeypatch
):
    """If `alice.id` is already registered as a public org at a different path,
    ensure_user_space must refuse to hijack it — protects against namespace
    collision attacks where someone pre-registers a public org with the
    victim's user_id before the victim logs in."""
    # Pre-register `alice.id` as a PUBLIC dynamic org at a different location
    public_dir = tmp_layout / "public-collision" / "skills"
    public_dir.mkdir(parents=True)
    registry._org_map[alice.id] = public_dir  # NOT in _user_orgs

    with pytest.raises(ValueError, match="another location"):
        registry.ensure_user_space(alice.id)

    # The attacker's org is unchanged; alice has no private space yet.
    assert registry.org_map[alice.id] == public_dir
    assert alice.id not in registry.user_orgs


def test_create_org_rejects_name_colliding_with_user_id(
    client: TestClient, alice, bob, tmp_layout
):
    """POST /api/orgs must reject a name that collides with any existing
    user id, closing the namespace-planting attack at the edge.

    Uses Alice trying to create an org named after Bob's user_id — Bob has
    never logged in in this test process (so his user-space isn't in org_map
    yet), which means the only thing that can block this is the user-table
    collision check we added.
    """
    # Make sure bob has NOT had a user-space registered yet
    assert bob.id not in registry.org_map
    r = client.post(
        "/api/orgs",
        json={"name": bob.id},
        headers=_auth(alice),
    )
    assert r.status_code == 409
    # Bob's private space is still unregistered — the hijack was blocked
    # before the victim ever logs in.
    assert bob.id not in registry.org_map


def test_dynamic_org_survives_registry_rescan(
    client: TestClient, alice, user_db, tmp_layout, monkeypatch
):
    """After POST /api/orgs, the new org must come back after a scan_all."""
    import shutil
    from skill_registry.config import settings

    # Point skill_paths at a tmp layout so scan_all works
    default_root = tmp_layout / "default" / "skills"
    monkeypatch.setattr(settings, "skill_paths", [str(default_root)])

    # Create org via API
    r = client.post(
        "/api/orgs",
        json={"name": "persisted-org"},
        headers=_auth(alice),
    )
    assert r.status_code == 201

    # Simulate a restart: clear in-memory registry then scan_all
    old_org_map = dict(registry._org_map)
    registry._org_map.clear()
    registry._user_orgs.clear()
    registry._skills.clear()
    try:
        registry.scan_all()
    except Exception:
        # If scan_all fails (tmp layout missing bits), restore and bail
        registry._org_map.update(old_org_map)
        raise

    assert "persisted-org" in registry.org_map, (
        f"dynamic org did not survive restart; got {list(registry.org_map.keys())}"
    )
    # Clean up so it doesn't bleed to other tests
    shutil.rmtree(tmp_layout / "persisted-org", ignore_errors=True)


def test_list_skills_authed_response_is_no_store(
    client: TestClient, alice, tmp_layout
):
    """Per-user list must include Cache-Control: no-store so intermediaries
    and clients don't serve one user's annotated list to another."""
    _seed_public_skill(tmp_layout, "x", "x")

    r = client.get("/api/skills", headers=_auth(alice))
    assert r.status_code == 200
    assert "no-store" in r.headers.get("cache-control", "").lower()


def test_list_skills_anonymous_response_is_cacheable(
    client: TestClient, tmp_layout
):
    """Anonymous responses carry public data only and should be cacheable."""
    _seed_public_skill(tmp_layout, "x", "x")

    r = client.get("/api/skills")
    assert r.status_code == 200
    # No forced no-store; default FastAPI behavior leaves caching to the client
    assert "no-store" not in r.headers.get("cache-control", "").lower()


def test_write_routes_404_uniformly_for_other_users_private_skill(
    client: TestClient, alice, bob, user_db, tmp_layout
):
    """set_release and delete on another user's private skill must return 404
    the same way read routes do — a 403 would leak that the skill exists."""
    from skill_registry.metadata import save_metadata
    from skill_registry.models import SkillMetadata, VersionInfo
    from datetime import datetime, timezone

    # Bob has a private skill
    bob_dir = tmp_layout / "users" / bob.id / "skills" / "secret"
    version_dir = bob_dir / "versions" / "1.0.0"
    version_dir.mkdir(parents=True)
    (version_dir / "SKILL.md").write_text(
        "---\nname: secret\ndescription: bob secret\n---\n# secret\n"
    )
    save_metadata(
        bob_dir,
        SkillMetadata(
            latest="1.0.0",
            release="1.0.0",
            versions=[VersionInfo(version="1.0.0", created_at=datetime.now(timezone.utc).isoformat())],
        ),
    )
    registry._org_map[bob.id] = tmp_layout / "users" / bob.id / "skills"
    registry._user_orgs.add(bob.id)
    registry.reload_skill(f"{bob.id}/secret")
    user_db.record_skill_owner(bob.id, "secret", bob.id)

    # Alice tries to PUT release on Bob's private skill
    r1 = client.put(
        f"/api/skills/{bob.id}/secret/release",
        json={"version": "1.0.0"},
        headers=_auth(alice),
    )
    assert r1.status_code == 404

    # Alice tries to DELETE Bob's private skill
    r2 = client.delete(
        f"/api/skills/{bob.id}/secret",
        headers=_auth(alice),
    )
    assert r2.status_code == 404

    # Same request against a non-existent skill in Bob's private space also
    # returns 404 — the response shape is indistinguishable from "exists but
    # you aren't owner", so Alice cannot enumerate private skill names.
    r3 = client.put(
        f"/api/skills/{bob.id}/not-real/release",
        json={"version": "1.0.0"},
        headers=_auth(alice),
    )
    assert r3.status_code == 404
    r4 = client.delete(
        f"/api/skills/{bob.id}/not-real",
        headers=_auth(alice),
    )
    assert r4.status_code == 404


def test_write_auth_rejects_when_user_space_registration_fails(
    client: TestClient, alice, tmp_layout
):
    """If ensure_user_space raises (e.g. colliding public org occupies the
    user_id), write auth must reject rather than continue in a half-registered
    state that could let writes land in the wrong namespace."""
    import io
    import zipfile

    # Pre-plant a PUBLIC org at alice.id (NOT in _user_orgs). This simulates
    # the case where an attacker (or prior admin) registered a dynamic org
    # with a colliding name before alice ever logged in.
    public_dir = tmp_layout / "attacker-org" / "skills"
    public_dir.mkdir(parents=True)
    registry._org_map[alice.id] = public_dir
    # Deliberately NOT added to _user_orgs

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("SKILL.md", "# planted\n")
    buf.seek(0)

    # Alice tries to upload into what she thinks is her own private org
    r = client.post(
        f"/api/skills/{alice.id}/anything/versions/1.0",
        headers=_auth(alice),
        files={"file": ("skill.zip", buf, "application/zip")},
        data={"changelog": ""},
    )
    # Write auth must fail with 4xx/5xx (not silently write into the
    # attacker's org)
    assert r.status_code in (409, 503), r.status_code
    # The attacker's org remains unchanged; nothing was created in it
    assert not (public_dir / "anything").exists()


def test_upload_to_own_user_space_works_without_prior_me_call(
    client: TestClient, alice, user_db, tmp_path, monkeypatch
):
    """After a restart, a caller with a valid local JWT can POST directly to
    `/api/skills/{user_id}/.../versions/...` without first hitting /me/skills
    to lazily register their user space. The write-auth dep must ensure
    user-space registration on its own.
    """
    import io
    import zipfile
    from skill_registry.config import settings

    # Reset registry state to simulate a fresh start.
    monkeypatch.setattr(registry, "_org_map", {})
    monkeypatch.setattr(registry, "_user_orgs", set())
    monkeypatch.setattr(registry, "_skills", {})
    # Point user_skill_path at tmp
    monkeypatch.setattr(settings, "user_skill_path", str(tmp_path / "users"))

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("SKILL.md", "---\nname: direct\ndescription: direct\n---\n# direct\n")
    buf.seek(0)

    resp = client.post(
        f"/api/skills/{alice.id}/direct/versions/1.0",
        headers=_auth(alice),
        files={"file": ("skill.zip", buf, "application/zip")},
        data={"changelog": ""},
    )
    assert resp.status_code == 200, resp.text
    # User space was auto-registered as part of the write-auth dep
    assert alice.id in registry.org_map
    assert alice.id in registry.user_orgs

    version_resp = client.get(
        f"/api/skills/{alice.id}/direct/versions/1.0",
        headers=_auth(alice),
    )
    assert version_resp.status_code == 200, version_resp.text
    version_detail = version_resp.json()
    assert version_detail["org_display_name"] == "我的"
    assert version_detail["org_is_mine"] is True


def test_no_auth_downgrade_allows_repeat_upload_and_delete(
    client: TestClient, tmp_layout, user_db, monkeypatch: pytest.MonkeyPatch
):
    """No-OIDC deployments let `require_write_access` return None (downgrade
    mode). In that setting the preset/owner guards must NOT fire — otherwise
    a first anonymous upload creates an ownerless skill and every subsequent
    upload/delete on it is 403'd because `owner is None` looks like a preset.
    """
    import io
    import zipfile

    monkeypatch.setattr(auth_deps, "get_auth", disabled_auth)

    # Build a minimal zip
    def _zip(content: str) -> io.BytesIO:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("SKILL.md", content)
        buf.seek(0)
        return buf

    # First upload (no auth header at all → downgrade)
    r1 = client.post(
        "/api/skills/default/anon-skill/versions/1.0",
        files={"file": ("skill.zip", _zip("# anon\nv1\n"), "application/zip")},
        data={"changelog": ""},
    )
    assert r1.status_code == 200, r1.text
    # No ownership row is written in downgrade mode (consistent with pre-refactor)
    assert user_db.get_skill_owner("default", "anon-skill") is None

    # Second upload (overwrite) must not be blocked by preset guard
    r2 = client.post(
        "/api/skills/default/anon-skill/versions/2.0",
        files={"file": ("skill.zip", _zip("# anon\nv2\n"), "application/zip")},
        data={"changelog": ""},
    )
    assert r2.status_code == 200, r2.text

    # Delete must also succeed (no owner, but downgrade mode → trusted)
    r3 = client.delete("/api/skills/default/anon-skill")
    assert r3.status_code == 204


def test_fork_concurrent_file_exists_preserves_winner_owner(
    client: TestClient, alice, user_db, tmp_layout, monkeypatch
):
    """Simulates a double-submit race: request A already forked and wrote both
    files + owner/install rows. Request B claims ownership (idempotent no-op
    since owner already == alice), then copytree raises FileExistsError
    because A's directory is already on disk. B must NOT blast A's owner row.
    """
    import shutil as _shutil
    from skill_registry.metadata import save_metadata
    from skill_registry.models import SkillMetadata, VersionInfo
    from datetime import datetime, timezone

    # Seed a public source skill
    _seed_public_skill(tmp_layout, "srcname", "some skill")
    src_dir = tmp_layout / "default" / "skills" / "srcname"
    src_ver = src_dir / "versions" / "1.0.0"
    src_ver.mkdir(parents=True, exist_ok=True)
    (src_ver / "SKILL.md").write_text("---\nname: srcname\ndescription: some skill\n---\n# src\n")
    save_metadata(
        src_dir,
        SkillMetadata(
            latest="1.0.0",
            release="1.0.0",
            versions=[VersionInfo(version="1.0.0", created_at=datetime.now(timezone.utc).isoformat())],
        ),
    )

    # Pretend request A already won: alice's space has the fork + owner row
    registry.ensure_user_space(alice.id)
    winner_dir = tmp_layout / "users" / alice.id / "skills" / "mine"
    winner_dir.mkdir(parents=True)
    (winner_dir / "versions").mkdir()
    (winner_dir / "versions" / "1.0.0").mkdir()
    (winner_dir / "versions" / "1.0.0" / "SKILL.md").write_text(
        "---\nname: mine\ndescription: winner\n---\n# winner\n"
    )
    user_db.record_skill_owner(alice.id, "mine", alice.id)
    user_db.install_skill(alice.id, alice.id, "mine")

    # Monkey-patch copytree to simulate a losing concurrent fork
    import skill_registry.routers.skills as skills_router_module

    def _boom(_src, _dst):
        raise FileExistsError(_dst)

    monkeypatch.setattr(skills_router_module.shutil, "copytree", _boom)

    r = client.post(
        "/api/skills/default/srcname/fork",
        json={"target_name": "mine"},
        headers=_auth(alice),
    )
    # Second request hits FileExistsError from copytree
    assert r.status_code == 409
    # Winner's data is untouched
    assert user_db.get_skill_owner(alice.id, "mine") == alice.id
    assert (alice.id, "mine") in set(user_db.list_installed_skills(alice.id))
    assert (winner_dir / "versions" / "1.0.0" / "SKILL.md").is_file()
    _shutil.rmtree(winner_dir, ignore_errors=True)


def test_upload_into_other_users_private_org_is_rejected(
    client: TestClient, alice, bob, user_db, tmp_layout
):
    """First-time upload to another user's user_id/* must be blocked.

    Without the private-space guard, attacker Alice could POST a zip to
    /api/skills/<bob.id>/xyz/versions/1.0 (a name that doesn't exist yet in
    Bob's space), auto-claim ownership via record_skill_owner, and lock Bob
    out of that name forever.
    """
    import io
    import zipfile

    registry.ensure_user_space(bob.id)  # bob's space is registered

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("SKILL.md", "# planted\n")
    buf.seek(0)

    r = client.post(
        f"/api/skills/{bob.id}/planted/versions/1.0",
        headers=_auth(alice),
        files={"file": ("skill.zip", buf, "application/zip")},
        data={"changelog": ""},
    )
    assert r.status_code == 404
    assert user_db.get_skill_owner(bob.id, "planted") is None


def test_all_read_endpoints_404_for_other_users_private_skill(
    client: TestClient, alice, bob, tmp_layout
):
    """Every read endpoint under /skills/{org}/{name}/* must apply the same guard.

    Regression test for Codex PR#110 P1: previously only `get_skill` had the
    private-space check — list_versions / get_skill_version / list_skill_files
    / get_file_content / download all happily leaked bob's files to alice.
    """
    from skill_registry.metadata import save_metadata
    from skill_registry.models import SkillMetadata, VersionInfo
    from datetime import datetime, timezone

    # Build bob's private skill with one real version on disk
    bob_dir = tmp_layout / "users" / bob.id / "skills" / "secret"
    version_dir = bob_dir / "versions" / "1.0.0"
    version_dir.mkdir(parents=True)
    (version_dir / "SKILL.md").write_text(
        "---\nname: secret\ndescription: bob secret\n---\n# secret\n"
    )
    save_metadata(
        bob_dir,
        SkillMetadata(
            latest="1.0.0",
            release="1.0.0",
            versions=[VersionInfo(version="1.0.0", created_at=datetime.now(timezone.utc).isoformat())],
        ),
    )
    registry._org_map[bob.id] = tmp_layout / "users" / bob.id / "skills"
    registry._user_orgs.add(bob.id)
    registry.reload_skill(f"{bob.id}/secret")

    headers = _auth(alice)
    endpoints = [
        f"/api/skills/{bob.id}/secret",
        f"/api/skills/{bob.id}/secret/versions",
        f"/api/skills/{bob.id}/secret/versions/1.0.0",
        f"/api/skills/{bob.id}/secret/files",
        f"/api/skills/{bob.id}/secret/files/SKILL.md",
        f"/api/skills/{bob.id}/secret/download",
    ]
    for path in endpoints:
        r = client.get(path, headers=headers)
        assert r.status_code == 404, f"expected 404 at {path}, got {r.status_code}: {r.text}"

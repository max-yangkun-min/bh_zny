"""Tests for the centralized skill_flags.json loader.

Covers:
- `_load_skill_flags` parsing & error tolerance
- registry hands the right (preinstalled, uninstall_disabled) tuple per skill
- /api/skills surfaces those flags through SkillSummary / SkillDetail
- the "uninstall_disabled implies preinstalled" rule
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from skill_registry.auth.db import close_user_db, configure_user_db
from skill_registry.config import settings
from skill_registry.metadata import save_metadata
from skill_registry.models import SkillMetadata, VersionInfo
from skill_registry.parser import parse_skill_md
from skill_registry.registry import _load_skill_flags, registry
from skill_registry.routers.skills import router as skills_router
from tests.auth_helpers import install_mock_auth


# ---------------------------------------------------------------------------
# _load_skill_flags pure-function tests
# ---------------------------------------------------------------------------


def test_load_flags_returns_empty_when_path_missing(tmp_path: Path):
    assert _load_skill_flags(None) == {}
    assert _load_skill_flags("") == {}
    assert _load_skill_flags(str(tmp_path / "does-not-exist.json")) == {}


def test_load_flags_parses_two_arrays(tmp_path: Path):
    cfg = tmp_path / "flags.json"
    cfg.write_text(
        json.dumps({
            "preinstalled": ["a/x", "a/y"],
            "uninstall_disabled": ["b/z"],
        }),
        encoding="utf-8",
    )
    flags = _load_skill_flags(str(cfg))
    assert flags == {
        "a/x": (True, False),
        "a/y": (True, False),
        "b/z": (True, True),
    }


def test_load_flags_locked_implies_preinstalled(tmp_path: Path):
    """A skill listed only in uninstall_disabled must still be preinstalled."""
    cfg = tmp_path / "flags.json"
    cfg.write_text(
        json.dumps({"preinstalled": [], "uninstall_disabled": ["org/locked"]}),
        encoding="utf-8",
    )
    flags = _load_skill_flags(str(cfg))
    assert flags["org/locked"] == (True, True)


def test_load_flags_duplicate_id_prefers_locked(tmp_path: Path):
    """If a skill appears in both arrays, locked wins."""
    cfg = tmp_path / "flags.json"
    cfg.write_text(
        json.dumps({
            "preinstalled": ["org/dup"],
            "uninstall_disabled": ["org/dup"],
        }),
        encoding="utf-8",
    )
    flags = _load_skill_flags(str(cfg))
    assert flags["org/dup"] == (True, True)


def test_load_flags_skips_invalid_ids(tmp_path: Path):
    """Non-string or missing-slash entries are dropped with a warning."""
    cfg = tmp_path / "flags.json"
    cfg.write_text(
        json.dumps({
            "preinstalled": ["good/one", "no-slash", 42, None],
            "uninstall_disabled": [],
        }),
        encoding="utf-8",
    )
    flags = _load_skill_flags(str(cfg))
    assert flags == {"good/one": (True, False)}


def test_load_flags_tolerates_corrupt_json(tmp_path: Path):
    cfg = tmp_path / "flags.json"
    cfg.write_text("{ not json", encoding="utf-8")
    assert _load_skill_flags(str(cfg)) == {}


def test_load_flags_rejects_non_object(tmp_path: Path):
    cfg = tmp_path / "flags.json"
    cfg.write_text('["preinstalled"]', encoding="utf-8")
    assert _load_skill_flags(str(cfg)) == {}


def test_load_flags_rejects_non_list_arrays(tmp_path: Path):
    cfg = tmp_path / "flags.json"
    cfg.write_text(
        json.dumps({"preinstalled": "a/x", "uninstall_disabled": []}),
        encoding="utf-8",
    )
    assert _load_skill_flags(str(cfg)) == {}


# ---------------------------------------------------------------------------
# parser propagation
# ---------------------------------------------------------------------------


def _seed_skill(org_root: Path, skill_name: str) -> Path:
    skill_dir = org_root / "skills" / skill_name
    versions_dir = skill_dir / "versions" / "1.0.0"
    versions_dir.mkdir(parents=True)
    (versions_dir / "SKILL.md").write_text(
        "---\nname: Demo\ndescription: demo desc\n---\n\nbody\n",
        encoding="utf-8",
    )
    save_metadata(
        skill_dir,
        SkillMetadata(
            latest="1.0.0",
            release="1.0.0",
            versions=[VersionInfo(version="1.0.0", created_at="2026-01-01T00:00:00+00:00")],
        ),
    )
    return skill_dir


def test_parser_picks_up_flags_argument(tmp_path: Path):
    skill_dir = _seed_skill(tmp_path / "org", "demo")
    info = parse_skill_md(skill_dir, "org", flags=(True, True))
    assert info is not None
    assert info.preinstalled is True
    assert info.uninstall_disabled is True


def test_parser_defaults_to_false(tmp_path: Path):
    skill_dir = _seed_skill(tmp_path / "org", "demo")
    info = parse_skill_md(skill_dir, "org")
    assert info is not None
    assert info.preinstalled is False
    assert info.uninstall_disabled is False


# ---------------------------------------------------------------------------
# API surface integration
# ---------------------------------------------------------------------------


@pytest.fixture
def user_db(monkeypatch: pytest.MonkeyPatch):
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    db = configure_user_db("/tmp/test-flags.db", conn=conn)
    install_mock_auth(monkeypatch)
    try:
        yield db
    finally:
        close_user_db()
        conn.close()


@pytest.fixture
def seeded_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, user_db):
    """Mount one org with two skills, point skill_flags_path at a JSON
    declaring one as locked, the other as plain preinstalled."""
    org_root = tmp_path / "数据接入"
    skills_dir = org_root / "skills"
    skills_dir.mkdir(parents=True)
    _seed_skill(org_root, "mysql数据接入")
    _seed_skill(org_root, "vanilla")

    flags_path = tmp_path / "skill_flags.json"
    flags_path.write_text(
        json.dumps({
            "preinstalled": [],
            "uninstall_disabled": ["数据接入/mysql数据接入"],
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    monkeypatch.setattr(settings, "skill_paths", [str(skills_dir)])
    monkeypatch.setattr(settings, "skill_flags_path", str(flags_path))
    monkeypatch.setattr(registry, "_org_map", {"数据接入": skills_dir})
    monkeypatch.setattr(registry, "_user_orgs", set())
    monkeypatch.setattr(registry, "_skill_flags", _load_skill_flags(str(flags_path)))
    monkeypatch.setattr(registry, "_skills", {})
    for child in sorted(skills_dir.iterdir()):
        sid = f"数据接入/{child.name}"
        info = parse_skill_md(child, "数据接入", flags=registry.get_skill_flags(sid))
        assert info is not None
        registry._skills[info.id] = info
    yield org_root


@pytest.fixture
def app(seeded_registry) -> FastAPI:
    app = FastAPI()
    app.include_router(skills_router, prefix="/api")
    return app


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    with TestClient(app) as c:
        yield c


def test_list_skills_surfaces_locked_flag(client: TestClient):
    r = client.get("/api/skills")
    assert r.status_code == 200
    by_id = {s["id"]: s for s in r.json()["skills"]}
    locked = by_id["数据接入/mysql数据接入"]
    assert locked["preinstalled"] is True
    assert locked["uninstall_disabled"] is True
    plain = by_id["数据接入/vanilla"]
    assert plain["preinstalled"] is False
    assert plain["uninstall_disabled"] is False


def test_list_orgs_response_is_string_array(client: TestClient):
    r = client.get("/api/skills/orgs")
    assert r.status_code == 200
    assert r.json() == {"orgs": ["数据接入"]}


def test_get_skill_detail_carries_flags(client: TestClient):
    r = client.get("/api/skills/数据接入/mysql数据接入")
    assert r.status_code == 200
    body = r.json()
    assert body["preinstalled"] is True
    assert body["uninstall_disabled"] is True
    # No org_display_name on the response any more
    assert "org_display_name" not in body

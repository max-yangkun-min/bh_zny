from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from skill_registry.auth import deps as auth_deps
from skill_registry.models import SkillInfo
from skill_registry.registry import registry
from skill_registry.routers.skills import router as skills_router


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(auth_deps, "get_auth", lambda: None)
    monkeypatch.setattr(registry, "_org_map", {})
    monkeypatch.setattr(registry, "_user_orgs", set())
    monkeypatch.setattr(registry, "_skills", {})

    app = FastAPI()
    app.include_router(skills_router, prefix="/api")
    with TestClient(app) as test_client:
        yield test_client


def _seed_skill(tmp_path: Path, org: str, skill_name: str) -> Path:
    skills_dir = tmp_path / org / "skills"
    version_dir = skills_dir / skill_name / "versions" / "1.0.0"
    version_dir.mkdir(parents=True)
    (version_dir / "SKILL.md").write_text(
        f"---\nname: {skill_name}\ndescription: test skill\n---\n# {skill_name}\n",
        encoding="utf-8",
    )

    registry._org_map[org] = skills_dir
    registry._skills[f"{org}/{skill_name}"] = SkillInfo(
        id=f"{org}/{skill_name}",
        name=skill_name,
        description="test skill",
        content=f"# {skill_name}",
        path=version_dir,
        version="1.0.0",
    )
    return version_dir


def test_download_skill_uses_skill_basename_and_top_level_common(
    client: TestClient,
    tmp_path: Path,
):
    version_dir = _seed_skill(tmp_path, "acme", "skill_a")
    (version_dir / "data").mkdir()
    (version_dir / "data" / "item.txt").write_text("skill data\n", encoding="utf-8")

    common_dir = tmp_path / "acme" / "skills" / "_common"
    (common_dir / "nested").mkdir(parents=True)
    (common_dir / "utils.py").write_text("VALUE = 1\n", encoding="utf-8")
    (common_dir / "nested" / "config.yaml").write_text("enabled: true\n", encoding="utf-8")

    response = client.get("/api/skills/acme/skill_a/download")

    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        names = sorted(zf.namelist())
        top_level = {name.split("/", 1)[0] for name in names}

        assert top_level == {"_common", "skill_a"}
        assert "skill_a/SKILL.md" in names
        assert "skill_a/data/item.txt" in names
        assert "_common/utils.py" in names
        assert "_common/nested/config.yaml" in names
        assert "skill_a/_common/utils.py" not in names
        assert "acme__skill_a/SKILL.md" not in names
        assert zf.read("_common/utils.py") == b"VALUE = 1\n"


def test_download_skill_without_common_omits_common_root(
    client: TestClient,
    tmp_path: Path,
):
    _seed_skill(tmp_path, "acme", "solo")

    response = client.get("/api/skills/acme/solo/download")

    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:
        names = sorted(zf.namelist())
        top_level = {name.split("/", 1)[0] for name in names}

        assert top_level == {"solo"}
        assert "solo/SKILL.md" in names
        assert not any(name.startswith("_common/") for name in names)

"""迁移执行器单测——用 fake Gitea client + 内存 ledger，验证打包/冲突/续跑/记账。"""

from __future__ import annotations

import importlib.util
import sqlite3
import zipfile
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

_FIXTURE_PY = Path(__file__).resolve().parent.parent / "scripts" / "build_legacy_fixture.py"
_spec = importlib.util.spec_from_file_location("build_legacy_fixture", _FIXTURE_PY)
_fixture_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixture_mod)  # type: ignore[union-attr]
build_v1_fixture = _fixture_mod.build_v1_fixture

from skill_registry.migration import executor, ledger
from skill_registry.migration.scanner import scan_legacy


class FakeGiteaClient:
    """记录调用、可配置 get_repo 命中（模拟冲突）。"""

    def __init__(self, existing_repos: set[str] | None = None):
        self.existing = existing_repos or set()
        self.created: list[str] = []
        self.synced: list[str] = []
        self.starred: list[str] = []

    async def get_repo(self, owner, name, *, token):
        return object() if name in self.existing else None

    async def create_user_repo(self, repo_name, *, token, description, auto_init):
        self.created.append(repo_name)
        self.existing.add(repo_name)

    async def star_repo(self, owner, repo, *, token):
        self.starred.append(repo)


def _access(client):
    return SimpleNamespace(
        client=client,
        token="fake-token",
        gitea_username="newuser",
        user=SimpleNamespace(id="newuser-id"),
    )


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    ledger.ensure_ledger_table(c)
    yield c
    c.close()


@pytest.fixture
def user_skill(tmp_path):
    root = build_v1_fixture(tmp_path / "legacy")
    cat = scan_legacy(root)
    return next(s for s in cat.skills if s.skill_name == "我的爬虫")


def test_build_zip_contains_skill_md(user_skill):
    data = executor.build_zip_from_dir(user_skill.latest_dir)
    with zipfile.ZipFile(BytesIO(data)) as zf:
        names = zf.namelist()
    assert "SKILL.md" in names
    assert "tools.py" in names


@pytest.mark.asyncio
async def test_migrate_skill_creates_repo_and_stars(monkeypatch, conn, user_skill):
    client = FakeGiteaClient()
    synced = []

    async def fake_sync(access, *, org, repo_name, zip_bytes, branch, message):
        synced.append(repo_name)

    monkeypatch.setattr("skill_registry.routers.skills._sync_skill_to_branch", fake_sync)
    res = await executor.migrate_skill(_access(client), user_skill, conn)
    assert res.status == ledger.STATUS_DONE
    assert client.created and synced and client.starred
    # 记账已落（ledger 用目标 slug 身份 ledger_key,非旧路径 item_key）
    assert ledger.is_done(
        conn, generation_from=1, generation_to=2, item_kind="skill",
        item_key=user_skill.ledger_key, target_owner="newuser",
    )


@pytest.mark.asyncio
async def test_migrate_skill_skips_on_conflict(monkeypatch, conn, user_skill):
    from skill_registry.gitea import service as gitea_service

    slug = gitea_service.pinyin_slug(user_skill.display_name)
    repo_name = gitea_service.to_gitea_repo(slug)
    client = FakeGiteaClient(existing_repos={repo_name})  # 预置冲突

    async def fake_sync(*a, **k):
        raise AssertionError("冲突时不该 sync")

    monkeypatch.setattr("skill_registry.routers.skills._sync_skill_to_branch", fake_sync)
    res = await executor.migrate_skill(_access(client), user_skill, conn)
    assert res.status == ledger.STATUS_SKIPPED
    assert not client.created


@pytest.mark.asyncio
async def test_migrate_skill_idempotent(monkeypatch, conn, user_skill):
    client = FakeGiteaClient()

    async def fake_sync(*a, **k):
        pass

    monkeypatch.setattr("skill_registry.routers.skills._sync_skill_to_branch", fake_sync)
    first = await executor.migrate_skill(_access(client), user_skill, conn)
    assert first.status == ledger.STATUS_DONE
    # 第二次：ledger 已 done → 跳过，不再建 repo
    client.created.clear()
    second = await executor.migrate_skill(_access(client), user_skill, conn)
    assert second.status == ledger.STATUS_SKIPPED
    assert not client.created

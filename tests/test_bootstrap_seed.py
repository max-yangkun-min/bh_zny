"""bootstrap 种子文件遍历的过滤逻辑 + 单 commit 灌库/回滚。"""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from blade_hub.bootstrap import _ensure_repo_with_seed, _iter_repo_files
from blade_hub.gitea.errors import GiteaError


def _fake_client() -> AsyncMock:
    c = AsyncMock()
    c.get_repo.return_value = None  # repo 不存在 → 走创建+灌库
    return c


def test_iter_repo_files_skips_appledouble_and_noise(tmp_path: Path):
    (tmp_path / "SKILL.md").write_text("x")
    (tmp_path / "tools.py").write_text("y")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "foo.py").write_text("z")
    # macOS AppleDouble 伴随文件——必须被丢弃
    (tmp_path / "._SKILL.md").write_bytes(b"\x00")
    (tmp_path / "._tools.py").write_bytes(b"\x00")
    (tmp_path / "scripts" / "._foo.py").write_bytes(b"\x00")
    # 既有 noise
    (tmp_path / ".DS_Store").write_bytes(b"\x00")

    got = sorted(rel for rel, _ in _iter_repo_files(tmp_path))
    assert got == ["SKILL.md", "scripts/foo.py", "tools.py"]


async def _seed(client, tmp_path):
    return await _ensure_repo_with_seed(
        client,
        admin_token="t",
        org="org",
        name="repo",
        description="d",
        topics=[],
        source_dir=tmp_path,
    )


@pytest.mark.asyncio
async def test_seed_pushes_all_files_in_one_commit(tmp_path: Path):
    (tmp_path / "SKILL.md").write_text("x")
    (tmp_path / "tools.py").write_text("y")
    client = _fake_client()

    assert await _seed(client, tmp_path) is True
    # 单 commit：batch_contents 恰好一次，带全部文件，都是 create
    client.batch_contents.assert_awaited_once()
    files = client.batch_contents.await_args.kwargs["files"]
    assert sorted(f["path"] for f in files) == ["SKILL.md", "tools.py"]
    assert all(f["operation"] == "create" for f in files)
    client.delete_repo.assert_not_awaited()  # 没回滚


@pytest.mark.asyncio
async def test_seed_never_creates_a_repo_without_valid_files(tmp_path: Path):
    """种子先读齐再建仓：没有有效文件时压根不创建，也就没有要回滚的东西。

    早先是先建仓、发现不对再删。那个顺序的问题在于删除失败时会留下一个空仓库，而它
    会被下次 bootstrap 的"已存在跳过"永久卡住，源头修好也不会自愈。
    """
    (tmp_path / "._SKILL.md").write_bytes(b"\x00")  # 全被过滤
    client = _fake_client()

    assert await _seed(client, tmp_path) is False
    client.create_repo_in_org.assert_not_awaited()
    client.batch_contents.assert_not_awaited()


@pytest.mark.asyncio
async def test_seed_rolls_back_on_batch_error(tmp_path: Path):
    (tmp_path / "SKILL.md").write_text("x")
    client = _fake_client()
    client.batch_contents.side_effect = GiteaError(500, "boom")

    assert await _seed(client, tmp_path) is False
    client.delete_repo.assert_awaited_once()  # 回滚

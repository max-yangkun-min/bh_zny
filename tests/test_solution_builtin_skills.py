"""_collect_builtin_skills 布局兼容测试：skills/builtin/<id>/ 与 skills/<id>/ 都计入。"""
import base64

import pytest

from blade_hub.solutions.parser import (
    SolutionReader,
    _collect_builtin_skills,
    _enumerate_skill_dirs,
)

_SKILL = "---\nname: 技能\ndescription: 示例\n---\n正文"


class _FakeContent:
    def __init__(self, text: str):
        raw = text.encode()
        self.encoding = "base64"
        self.content = base64.b64encode(raw).decode()
        self.size = len(raw)


class _FakeClient:
    def __init__(self, files: dict[str, str]):
        self._files = files

    async def get_tree(self, owner, repo, ref, token=None):
        return [{"path": p} for p in self._files]

    async def get_file(self, owner, repo, path, ref=None, token=None):
        text = self._files.get(path)
        return _FakeContent(text) if text is not None else None


def _reader(files: dict[str, str]) -> SolutionReader:
    return SolutionReader(_FakeClient(files), "o", "r", ref="main", token="t")


@pytest.mark.asyncio
async def test_counts_both_builtin_and_flat_layout():
    files = {
        "solution.yaml": "id: demo\n",
        "skills/builtin/foo/SKILL.md": _SKILL,  # builtin 布局
        "skills/bar/SKILL.md": _SKILL,          # 扁平布局
        "skills/builtin/deep/nested/SKILL.md": _SKILL,  # 非直接子目录，忽略
        "roles/default/role.yaml": "id: default\n",     # 非技能，忽略
    }
    ids, skills = await _collect_builtin_skills(_reader(files))
    assert ids == ["bar", "builtin/foo"]  # 按 sid 排序：bar < foo
    assert {s.id for s in skills} == {"bar", "builtin/foo"}


@pytest.mark.asyncio
async def test_builtin_layout_wins_on_same_id():
    files = {
        "skills/builtin/foo/SKILL.md": _SKILL,
        "skills/foo/SKILL.md": _SKILL,  # 同名扁平，应被 builtin 覆盖
    }
    ids, _ = await _collect_builtin_skills(_reader(files))
    assert ids == ["builtin/foo"]


@pytest.mark.asyncio
async def test_no_skills_returns_empty():
    ids, skills = await _collect_builtin_skills(_reader({"solution.yaml": "id: demo\n"}))
    assert ids == [] and skills == []


# _enumerate_skill_dirs 是 detail 与 list(summary) 两条路径共用的纯枚举器——
# 直接测它，锁住列表卡片计数（parse_summary_only）也认扁平布局。
def _tree(*paths: str) -> list[dict]:
    return [{"path": p} for p in paths]


def test_enumerate_counts_both_layouts():
    found = _enumerate_skill_dirs(_tree(
        "skills/builtin/foo/SKILL.md",
        "skills/bar/SKILL.md",
        "skills/builtin/deep/nested/SKILL.md",  # 非直接子目录，忽略
        "roles/default/role.yaml",              # 非技能，忽略
    ))
    assert set(found) == {"foo", "bar"}
    assert found["foo"][0] == "builtin/foo"
    assert found["bar"][0] == "bar"


def test_enumerate_builtin_wins_regardless_of_order():
    assert _enumerate_skill_dirs(
        _tree("skills/builtin/foo/SKILL.md", "skills/foo/SKILL.md")
    )["foo"][0] == "builtin/foo"
    assert _enumerate_skill_dirs(
        _tree("skills/foo/SKILL.md", "skills/builtin/foo/SKILL.md")
    )["foo"][0] == "builtin/foo"

"""软件工厂模板：manifest 校验、可见性字段隔离、preset org 归属。"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import zipfile

import pytest

from blade_hub.config import settings
from blade_hub.gitea import service as gitea_service
from blade_hub.gitea.access import SkillsAccess
from blade_hub.gitea.errors import GiteaError
from blade_hub.gitea.models import GiteaContent, GiteaPermissions, GiteaRepo
from blade_hub.software_factory import reader, router
from blade_hub.software_factory.manifest import ManifestError, parse_upload

OWNER = "software-factory"


# ---------------------------------------------------------------------------
# manifest：建仓之前必须挡住不合格的包
# ---------------------------------------------------------------------------


def _zip_files(manifest: object) -> dict[str, bytes]:
    return {"manifest.json": json.dumps(manifest, ensure_ascii=False).encode()}


def test_parse_upload_requires_manifest_and_title():
    with pytest.raises(ManifestError, match="缺 manifest.json"):
        parse_upload({"README.md": b"hi"})
    with pytest.raises(ManifestError, match="不是合法的 UTF-8 JSON"):
        parse_upload({"manifest.json": b"not json"})
    with pytest.raises(ManifestError, match="缺 title"):
        parse_upload(_zip_files({"summary": "没有 title"}))


def test_parse_upload_rejects_shapes_the_response_model_cannot_load():
    """只查 title 的话，这种包会建仓成功却既列不出也打不开，白占一个 slug。"""
    with pytest.raises(ManifestError, match="schema"):
        parse_upload(_zip_files({"title": "x", "meta": "bad"}))


def test_parse_upload_accepts_shorthand_lists():
    """裸字符串简写在真实模板里很常见，不该让整个详情页校验失败。"""
    ok = parse_upload(
        _zip_files({
            "title": "正常模板",
            "meta": {"stack": ["FastAPI"], "difficulty": "easy"},
            "usage_steps": ["第一步", "第二步"],
            "agents": ["协作智能体"],
        })
    )
    assert ok["title"] == "正常模板"


def test_parse_upload_rejects_oversized_manifest():
    """manifest 会被解析成 dict 放进缓存，不设闸就是一个内存入口。"""
    with pytest.raises(ManifestError, match="过大"):
        parse_upload({"manifest.json": b"{" + b" " * (2 * 1024 * 1024) + b"}"})


# ---------------------------------------------------------------------------
# reader：内容可共享，权限判定不可
# ---------------------------------------------------------------------------


def _repos(count: int, *, admin: bool = False) -> list[GiteaRepo]:
    return [
        GiteaRepo(
            id=i,
            name=f"template--t{i:02d}",
            full_name=f"{OWNER}/template--t{i:02d}",
            owner={"id": 1, "login": OWNER},
            permissions=GiteaPermissions(admin=admin),
        )
        for i in range(count)
    ]


class FakeClient:
    def __init__(self):
        self.calls = 0

    async def get_file(self, owner, repo, path, *, ref, token):
        self.calls += 1
        await asyncio.sleep(0)
        body = json.dumps({"title": f"模板 {repo}"}).encode()
        return GiteaContent(
            name=path, path=path, size=len(body), encoding="base64",
            content=base64.b64encode(body).decode(),
        )

    async def get_tree(self, owner, repo, ref, *, token):
        self.calls += 1
        await asyncio.sleep(0)
        return [{"type": "blob", "path": "manifest.json"}]


def _access(client, *, user=True, username: str | None = "alice") -> SkillsAccess:
    return SkillsAccess(client, "tok", object() if user else None, username)


@pytest.fixture
def client():
    reader.reset_caches()
    yield FakeClient()
    reader.reset_caches()


async def test_summaries_expose_two_segment_ids(client):
    items = await reader.summaries(_access(client), _repos(3))
    assert [t.id for t in items] == [f"{OWNER}/{t.slug}" for t in items]
    assert [t.slug for t in items] == sorted(t.slug for t in items)


async def test_anonymous_never_gets_can_admin(client):
    """匿名走 admin token，gitea 对每个仓库都回 permissions.admin=true——照抄那个位，
    未登录访客就会看到删除入口，点了必然 401。"""
    items = await reader.summaries(_access(client, user=False, username=None), _repos(2, admin=True))
    assert items and not any(t.can_admin or t.is_mine for t in items)


async def test_logged_in_without_pat_also_gets_no_can_admin(client):
    """已登录但 PAT 未配发同样降级到 admin token——只判 is_authenticated 会漏掉这类。"""
    items = await reader.summaries(_access(client, username=None), _repos(2, admin=True))
    assert items and not any(t.can_admin for t in items)


async def test_viewer_fields_are_not_shared_via_cache(client):
    """内容缓存是跨用户共享的，因人而异的字段绝不能跟着缓存走。"""
    mine = await reader.summaries(_access(client, username=OWNER), _repos(2, admin=True))
    assert all(t.is_mine and t.can_admin for t in mine)

    calls = client.calls
    theirs = await reader.summaries(_access(client, username="bob"), _repos(2, admin=False))
    assert client.calls == calls  # 内容确实走了缓存
    assert not any(t.is_mine or t.can_admin for t in theirs)


async def test_concurrent_cold_misses_hit_gitea_once(client):
    repos = _repos(3)
    results = await asyncio.gather(
        *(reader.summaries(_access(client), repos) for _ in range(10))
    )
    assert all(len(r) == 3 for r in results)
    assert client.calls == 6  # 3 个仓库 × 2 次调用，而不是 ×10


async def test_degraded_read_is_served_but_not_cached(client, monkeypatch):
    """文件树读失败时仍要展示（只是可能少素材），但不能缓存成 60s 的权威值。"""
    async def boom(*a, **kw):
        raise GiteaError(502, "boom")

    monkeypatch.setattr(client, "get_tree", boom)
    first = await reader.summaries(_access(client), _repos(1))
    assert len(first) == 1  # 没有整条消失

    monkeypatch.undo()
    calls = client.calls
    await reader.summaries(_access(client), _repos(1))
    assert client.calls > calls  # 重新回源，说明没被缓存


# ---------------------------------------------------------------------------
# 归属：模板 org 与 skill / solution 互不干扰
# ---------------------------------------------------------------------------


@pytest.fixture
def presets(tmp_path, monkeypatch):
    path = tmp_path / "presets.yaml"
    path.write_text(
        "preset_orgs:\n"
        "  - name: featured\n"
        "  - name: software-factory\n"
        "    repo_prefix: template--\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "presets_yaml_path", str(path))
    gitea_service.reset_presets_cache()
    yield
    gitea_service.reset_presets_cache()


def test_preset_orgs_are_partitioned_by_resource_kind(presets):
    assert gitea_service.preset_org_names("skill--") == ["featured"]
    assert gitea_service.preset_org_names("template--") == ["software-factory"]
    assert gitea_service.all_preset_orgs() == ["featured", "software-factory"]
    # solution 没有专属 preset org，散在通用那批里——按 solution-- 过滤会返回空，
    # 拿它当"solution 的 org"用会让 solution 从所有人的列表里消失。
    assert gitea_service.preset_org_names("solution--") == []


def test_template_orgs_fall_back_to_the_configured_legacy_org(tmp_path, monkeypatch):
    """presets.yaml 没声明模板 org 时回退到历史配置值——必须读配置而不是写死默认名，
    否则自定义过 software_factory_org 的环境升级后模板会全部消失。"""
    empty = tmp_path / "presets.yaml"
    empty.write_text("preset_orgs: []\n", encoding="utf-8")
    monkeypatch.setattr(settings, "presets_yaml_path", str(empty))
    monkeypatch.setattr(settings, "software_factory_org", "my-custom-templates")
    gitea_service.reset_presets_cache()
    monkeypatch.setattr(router, "_warned_legacy_org", False)

    assert router._preset_orgs() == ["my-custom-templates"]
    gitea_service.reset_presets_cache()


def test_declared_template_org_disables_the_fallback(presets, monkeypatch):
    monkeypatch.setattr(settings, "software_factory_org", "my-custom-templates")
    assert router._preset_orgs() == ["software-factory"]


# ---------------------------------------------------------------------------
# 归档：压缩与解压两道闸
# ---------------------------------------------------------------------------


def _zip_bomb(entries: int, size: int) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for i in range(entries):
            z.writestr(f"top/pad{i}.bin", b"\0" * size)  # 全零 → 压缩比极高
    return buf.getvalue()


async def test_archive_rejects_high_compression_ratio_payloads(client, monkeypatch):
    """压缩后很小、解压后巨大——只卡压缩尺寸挡不住它。"""
    blob = _zip_bomb(entries=4, size=reader.MAX_ARCHIVE_UNPACKED_BYTES // 2)
    assert len(blob) < reader.MAX_ARCHIVE_BYTES  # 压缩输入这一关是过得去的

    async def fake_repo(*a, **kw):
        return _repos(1)[0]

    monkeypatch.setattr(reader, "_repo", fake_repo)
    monkeypatch.setattr(reader.transfer, "fetch_bounded", lambda *a, **kw: _done(blob))
    monkeypatch.setattr(
        client, "archive_url", lambda *a, **kw: "http://x/a.zip", raising=False
    )

    assert await reader.archive(_access(client), OWNER, "t00") is None


def _done(value):
    fut: asyncio.Future = asyncio.get_event_loop().create_future()
    fut.set_result(value)
    return fut

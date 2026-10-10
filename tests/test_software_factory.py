"""软件工厂模板：manifest 校验、可见性字段隔离、preset org 归属。"""

from __future__ import annotations

import asyncio
import io
import json
import zipfile

import pytest

from blade_hub.config import settings
from blade_hub.gitea import service as gitea_service
from blade_hub.gitea.access import SkillsAccess
from blade_hub.gitea.errors import GiteaError
from blade_hub.gitea.models import GiteaPermissions, GiteaRepo
from blade_hub.software_factory import preset_orgs, reader
from blade_hub.software_factory.manifest import ManifestError, parse_upload
from blade_hub.software_factory.router import _page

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
    """只实现 reader 真正用到的那几个方法。

    manifest 走的是 `media_url` + `transfer.fetch_bounded`（原始字节 + 有界读），
    不是 Contents API——这正是"读用户内容只有一个有界入口"的体现，fake 也照这个来。
    """

    def __init__(self):
        self.calls = 0
        self.fail_tree = False

    def media_url(self, owner, repo, path, *, ref=None):
        return f"http://fake/{owner}/{repo}/{path}"

    async def get_tree(self, owner, repo, ref, *, token):
        self.calls += 1
        await asyncio.sleep(0)
        if self.fail_tree:
            raise GiteaError(502, "boom")
        return [{"type": "blob", "path": "manifest.json"}]


def _access(client, *, user=True, username: str | None = "alice") -> SkillsAccess:
    return SkillsAccess(client, "tok", object() if user else None, username)


@pytest.fixture
def client(monkeypatch):
    reader.reset_caches()
    fake = FakeClient()

    async def fake_fetch(url, *, token, max_bytes):
        fake.calls += 1
        await asyncio.sleep(0)
        repo = url.rsplit("/", 2)[-2]
        return json.dumps({"title": f"模板 {repo}"}).encode()

    monkeypatch.setattr(reader.transfer, "fetch_bounded", fake_fetch)
    yield fake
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


async def test_degraded_read_is_served_but_not_cached(client):
    """文件树读失败时仍要展示（只是可能少素材），但不能缓存成 60s 的权威值。"""
    client.fail_tree = True
    first = await reader.summaries(_access(client), _repos(1))
    assert len(first) == 1  # 没有整条消失

    client.fail_tree = False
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
    import blade_hub.software_factory as sf

    monkeypatch.setattr(sf, "_warned_legacy_org", False)
    assert preset_orgs() == ["my-custom-templates"]
    gitea_service.reset_presets_cache()


def test_declared_template_org_disables_the_fallback(presets, monkeypatch):
    monkeypatch.setattr(settings, "software_factory_org", "my-custom-templates")
    assert preset_orgs() == ["software-factory"]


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


async def test_oversized_manifest_is_refused_before_parsing(client, monkeypatch):
    """作者可以绕过上传接口、直接 git push 一个巨大的 manifest.json。有界读必须在
    解析之前把它挡下，而不是先收完再判——收完的时候内存已经吃进去了。"""
    from blade_hub.gitea import transfer

    seen: dict[str, int] = {}

    async def huge(url, *, token, max_bytes):
        seen["max_bytes"] = max_bytes
        raise transfer.UpstreamTooLarge(f"> {max_bytes}")

    monkeypatch.setattr(reader.transfer, "fetch_bounded", huge)
    items = await reader.summaries(_access(client), _repos(1))

    assert items == []  # 读不出 manifest 的模板不进列表
    assert seen["max_bytes"] == 1024 * 1024  # 用的是 manifest 的上限，不是归档那个


async def test_repos_without_a_usable_manifest_are_cached_as_absent(client, monkeypatch):
    """「查过了、确实没有可用 manifest」是个稳定事实，必须缓存下来。

    否则一个塞满畸形仓库的 org 会让每次列表请求都把它们重读一遍——每个仓库最多
    传满 manifest 上限。"""
    async def no_manifest(url, *, token, max_bytes):
        client.calls += 1
        return json.dumps({"summary": "没有 title"}).encode()

    monkeypatch.setattr(reader.transfer, "fetch_bounded", no_manifest)

    assert await reader.summaries(_access(client), _repos(1)) == []
    calls = client.calls
    assert await reader.summaries(_access(client), _repos(1)) == []
    assert client.calls == calls  # 第二次没有再回源


def test_reserved_orgs_cover_both_declared_and_fallback(presets):
    """「这个 org 名是不是平台的」必须只有一个答案——建 org、上传守卫、归属选择器
    三处共用它。分开算已经错过三次。"""
    from blade_hub.reserved_orgs import is_reserved_org, reserved_org_names

    assert reserved_org_names() == {"featured", "software-factory", "bh-archive", "bh-departure-staging"}
    assert is_reserved_org("featured")          # skill 的预置 org
    assert is_reserved_org("software-factory")  # 模板的预置 org
    assert not is_reserved_org("alice")


def test_reserved_orgs_include_the_legacy_fallback(tmp_path, monkeypatch):
    """兜底 org 同样对匿名可见（走 admin token），所以同样不许被占——否则抢注者
    直接 git push 进去的内容就会以「官方预置」的身份出现在未登录访客面前。"""
    import blade_hub.software_factory as sf
    from blade_hub.reserved_orgs import is_reserved_org

    empty = tmp_path / "presets.yaml"
    empty.write_text("preset_orgs: []\n", encoding="utf-8")
    monkeypatch.setattr(settings, "presets_yaml_path", str(empty))
    monkeypatch.setattr(settings, "software_factory_org", "my-custom-templates")
    monkeypatch.setattr(sf, "_warned_legacy_org", False)
    gitea_service.reset_presets_cache()

    assert is_reserved_org("my-custom-templates")
    gitea_service.reset_presets_cache()


async def test_unknown_manifest_fields_are_not_cached(client, monkeypatch):
    """manifest 是用户可控的，extra="ignore" 只让响应模型忽略未知字段，不影响我们
    缓存的那个 dict。不裁的话，作者塞进来的大块无用字段会原样长期驻留。"""
    async def bloated(url, *, token, max_bytes):
        client.calls += 1
        return json.dumps({"title": "t", "junk": "x" * 50_000}).encode()

    monkeypatch.setattr(reader.transfer, "fetch_bounded", bloated)
    await reader.summaries(_access(client), _repos(1))

    cached = list(reader._manifests._entries.values())[0][1]
    assert "junk" not in cached
    assert cached["title"] == "t"


async def test_listed_slugs_are_all_openable(client, monkeypatch):
    """列表准入与路由校验必须同一套：`template--_demo` 早先能列出来，点进去却一律
    400——列得出但打不开是最难查的一种不一致。"""
    from blade_hub.software_factory import is_valid_slug

    bad = GiteaRepo(
        id=99,
        name="template--_demo",
        full_name=f"{OWNER}/template--_demo",
        owner={"id": 1, "login": OWNER},
    )
    assert not is_valid_slug("_demo")
    assert await reader.summaries(_access(client), [bad]) == []


def test_reserved_org_check_is_case_insensitive(presets):
    """Gitea 解析 org 名不区分大小写——逐字比较的话，建个 Software-Factory 就绕过去了。"""
    from blade_hub.reserved_orgs import is_reserved_org

    assert is_reserved_org("software-factory")
    assert is_reserved_org("Software-Factory")
    assert is_reserved_org("SOFTWARE-FACTORY")
    assert not is_reserved_org("software-factory-2")


async def test_detail_only_fields_stay_out_of_the_cache(client, monkeypatch):
    """详情走 cached=False，所以缓存里存详情字段纯属浪费——而 creation 还是个不受
    schema 约束的 dict，作者能往里塞近 1MB 的嵌套 JSON。"""
    async def with_creation(url, *, token, max_bytes):
        client.calls += 1
        return json.dumps({
            "title": "t",
            "creation": {"blob": "x" * 50_000},
            "usage_steps": ["一步"],
        }).encode()

    monkeypatch.setattr(reader.transfer, "fetch_bounded", with_creation)
    await reader.summaries(_access(client), _repos(1))

    cached = list(reader._manifests._entries.values())[0][1]
    assert "creation" not in cached
    assert "usage_steps" not in cached
    assert cached["title"] == "t"


def test_media_normalization_matches_the_serving_whitelist():
    """接口宣称的素材必须真能被 /media 服务出去，否则界面上是裂图——比不显示更糟。"""
    from blade_hub.software_factory.manifest import normalize_media

    raw = {
        "media": {
            "cover": {"path": "media/cover.svg"},          # 存在，但扩展名不在白名单
            "screenshots": [
                {"path": "media/a.png"},                    # 好的
                {"path": "media/b.svg"},                    # 存在但服务不出去
                {"path": "media/missing.png"},              # 白名单内但不存在
            ],
        }
    }
    present = {"media/cover.svg", "media/a.png", "media/b.svg"}
    normalize_media(raw, present.__contains__)

    assert raw["cover"] is None                              # svg 封面被裁掉
    assert "cover" not in raw["media"]
    assert [s["path"] for s in raw["media"]["screenshots"]] == ["media/a.png"]


def test_anonymous_read_allowlists_are_resource_specific(presets):
    """读白名单必须按资源类型分，写/保留判据才与类型无关。

    合并成一个的话：模板的预置 org 里若躺着一个私有的 skill-- 仓库（维护者直接
    git push 进去的），skill 的匿名白名单会放行该 org，请求随后走 admin token，
    私有仓库就被端给了未登录访客。
    """
    from blade_hub.reserved_orgs import is_reserved_org

    skill_readable = gitea_service.preset_org_names(gitea_service.SKILL_REPO_PREFIX)
    template_readable = gitea_service.preset_org_names("template--")

    # 读：各看各的
    assert skill_readable == ["featured"]
    assert template_readable == ["software-factory"]
    assert "software-factory" not in skill_readable
    assert "featured" not in template_readable

    # 写/保留：两个都算平台的
    assert is_reserved_org("featured")
    assert is_reserved_org("software-factory")

    # is_any_preset_org 只回答「是不是用户自己的 org」这个第三类问题
    assert gitea_service.is_any_preset_org("software-factory")
    assert not gitea_service.is_any_preset_org("alice")


def test_slug_validator_rejects_non_ascii():
    r"""默认的 `\w` 认 Unicode——`a模板` 会被判合法、原样送去建仓库，被 Gitea 拒掉
    之后还以「重名冲突」的面目报给用户。必须 re.ASCII。"""
    from blade_hub.software_factory import is_valid_slug

    assert is_valid_slug("react-dashboard")
    assert is_valid_slug("a.b_c-1")
    assert not is_valid_slug("a模板")
    assert not is_valid_slug("aé")
    assert not is_valid_slug("_demo")


# ---------------------------------------------------------------------------
# 列表：一次请求要读多少、要留多少，都得有闸
# ---------------------------------------------------------------------------


def test_list_slices_candidates_before_reading_any_content():
    """先分页再读内容。反过来的话 limit=1 也会把可见仓库全读一遍。"""
    others = [
        GiteaRepo(
            id=900 + i,
            name=f"template--z{i:02d}",
            full_name=f"bob/template--z{i:02d}",
            owner={"id": 9, "login": "bob"},
            permissions=GiteaPermissions(admin=True),
        )
        for i in range(50)
    ]
    noise = GiteaRepo(
        id=1, name="skill--x", full_name="bob/skill--x", owner={"id": 9, "login": "bob"}
    )
    page, total = _page(
        [*others, noise, *_repos(30)], offset=0, limit=5, presets={OWNER}
    )

    assert len(page) == 5                      # 读的就是这 5 个，不是 80 个
    assert total == 80                         # 但 total 仍是候选总数
    assert all(r.owner_login == OWNER for r in page)   # 预置组织排前面，精选落第一页
    assert all(r.name.startswith("template--") for r in page)


def test_summary_fields_have_hard_bounds():
    """1MB 的 manifest 上限只管一次解析多大，管不住缓存里留下多少。"""
    with pytest.raises(ManifestError, match="meta.tags"):
        parse_upload(_zip_files({"title": "x", "meta": {"tags": ["t"] * 500}}))
    with pytest.raises(ManifestError, match="summary"):
        parse_upload(_zip_files({"title": "x", "summary": "很长" * 5000}))
    with pytest.raises(ManifestError, match="title"):
        parse_upload(_zip_files({"title": "标" * 500}))
    # 正常模板离这些上限很远
    assert parse_upload(
        _zip_files({"title": "正常", "summary": "一句话", "meta": {"tags": ["a", "b"]}})
    )["title"] == "正常"

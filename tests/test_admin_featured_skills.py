"""平台管理员管理精选 skill：提权范围 + 预装开关 + 首登预装按 preset topic 过滤。"""

from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from blade_hub.auth import gitea_provisioning
from blade_hub.config import settings
from blade_hub.gitea.access import SkillsAccess
from blade_hub.gitea.errors import GiteaError
from blade_hub.routers import skills


class _FakeClient:
    def __init__(self, topics: dict[str, list[str]]):
        self.topics = topics  # repo_name -> topics
        self.calls: list[tuple] = []  # (op, repo, token)
        self.starred: list[str] = []
        self.star_tokens: list[str] = []
        self.fail_topics = False

    async def get_repo(self, org, name, *, token):
        return SimpleNamespace(name=name) if name in self.topics else None

    async def get_repo_topics(self, org, name, *, token):
        if self.fail_topics:
            raise GiteaError(500, "boom")
        return list(self.topics.get(name, []))

    async def create_repo_in_org(self, org, name, *, token, **kw):
        self.calls.append(("create", name, token))
        self.topics[name] = []

    async def delete_repo(self, org, name, *, token):
        self.calls.append(("delete", name, token))

    async def replace_repo_topics(self, org, name, topics, *, token):
        self.calls.append(("replace", name, token))
        self.topics[name] = list(topics)

    async def list_repos_in_org(self, org, *, token, page, limit):
        if page > 1:
            return []
        return [SimpleNamespace(name=n, topics=t) for n, t in self.topics.items()]

    async def star_repo(self, org, name, *, token):
        self.starred.append(name)
        self.star_tokens.append(token)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(skills, "_skill_presets", lambda: ["featured"])
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")


def _access(client, *, is_admin: bool) -> SkillsAccess:
    return SkillsAccess(client, "USERPAT", SimpleNamespace(id="u1"), "alice", is_admin)


def test_elevation_scope():
    c = _FakeClient({})
    admin, user = _access(c, is_admin=True), _access(c, is_admin=False)
    assert skills._elevate_for_preset(admin, "Featured").token == "ADMIN"  # casefold
    # 非精选 org：管理员也不提权，仍由 Gitea 按个人 PAT 判
    assert skills._elevate_for_preset(admin, "someorg") is admin
    assert skills._elevate_for_preset(user, "featured") is user
    # 已登录但 PAT 未配发（gitea_username=None）不算可写，不能提权
    no_pat = SkillsAccess(c, "ADMIN", SimpleNamespace(id="u1"), None, True)
    assert skills._elevate_for_preset(no_pat, "featured") is no_pat


@pytest.mark.asyncio
async def test_set_preinstalled_toggles_preset_topic_only():
    c = _FakeClient({"skill--a": ["has-tools"]})
    body = skills.PreinstalledRequest
    await skills.set_preinstalled("featured", "a", body(preinstalled=True), _access(c, is_admin=True))
    assert c.topics["skill--a"] == ["has-tools", "preset"]
    assert c.calls == [("replace", "skill--a", "ADMIN")]
    await skills.set_preinstalled("featured", "a", body(preinstalled=False), _access(c, is_admin=True))
    assert c.topics["skill--a"] == ["has-tools"]


@pytest.mark.asyncio
async def test_set_preinstalled_rejects():
    c = _FakeClient({"skill--a": []})
    body = skills.PreinstalledRequest(preinstalled=True)
    for org, access, code in [
        ("featured", _access(c, is_admin=False), 403),
        ("someorg", _access(c, is_admin=True), 400),
        ("featured", _access(c, is_admin=True), 404),  # skill 不存在
    ]:
        name = "missing" if code == 404 else "a"
        with pytest.raises(HTTPException) as exc:
            await skills.set_preinstalled(org, name, body, access)
        assert exc.value.status_code == code
    assert c.calls == []


@pytest.mark.asyncio
async def test_first_login_installs_only_preset_topic(monkeypatch):
    c = _FakeClient({"skill--pre": ["preset"], "skill--shelf": [], "solution--x": ["preset"]})
    marked: list[str] = []
    udb = SimpleNamespace(
        has_installed_presets=lambda uid: False,
        get_gitea_credentials=lambda uid: ("alice", "enc"),
        mark_presets_installed=marked.append,
    )
    monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    monkeypatch.setattr(gitea_provisioning, "decrypt_pat", lambda enc: "USERPAT")
    monkeypatch.setattr(
        "blade_hub.gitea.service.preset_org_names", lambda prefix: ["featured"]
    )
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u1"), udb=udb)
    assert c.starred == ["skill--pre"]
    assert marked == ["u1"]


@pytest.mark.asyncio
async def test_first_login_topic_fetch_failure_does_not_mark(monkeypatch):
    """列表没带 topics（None）→ 回捞；回捞失败必须不置标志位，下次登录重试。"""
    c = _FakeClient({"skill--pre": ["preset"]})

    async def _list(org, *, token, page, limit):
        return [SimpleNamespace(name="skill--pre", topics=None)] if page == 1 else []

    c.list_repos_in_org = _list
    marked: list[str] = []
    udb = SimpleNamespace(
        has_installed_presets=lambda uid: False,
        get_gitea_credentials=lambda uid: ("alice", "enc"),
        mark_presets_installed=marked.append,
    )
    monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    monkeypatch.setattr(gitea_provisioning, "decrypt_pat", lambda enc: "USERPAT")
    monkeypatch.setattr("blade_hub.gitea.service.preset_org_names", lambda prefix: ["featured"])

    c.fail_topics = True
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u1"), udb=udb)
    assert (c.starred, marked) == ([], [])

    c.fail_topics = False  # 回捞成功 → 走 None 分支也能装上，且用的是用户自己的 PAT
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u1"), udb=udb)
    assert (c.starred, c.star_tokens, marked) == (["skill--pre"], ["USERPAT"], ["u1"])


@pytest.mark.asyncio
async def test_set_preinstalled_off_rejected_for_locked():
    c = _FakeClient({"skill--a": ["preset", "locked"]})
    with pytest.raises(HTTPException) as exc:
        await skills.set_preinstalled(
            "featured", "a", skills.PreinstalledRequest(preinstalled=False), _access(c, is_admin=True)
        )
    assert exc.value.status_code == 400
    assert c.topics["skill--a"] == ["preset", "locked"]


def _zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("SKILL.md", "---\nname: x\ndescription: d\n---\nbody")
    return buf.getvalue()


@pytest.mark.asyncio
async def test_create_in_featured_elevates_write_but_stars_as_user(monkeypatch):
    synced: list[str] = []

    async def _sync(access, **kw):
        synced.append(access.token)

    monkeypatch.setattr(skills, "_sync_skill_to_branch", _sync)
    monkeypatch.setattr(skills, "is_reserved_org", lambda org: org == "featured")
    upload = SimpleNamespace(read=lambda: _aread(_zip()))

    c = _FakeClient({})
    await skills.create_skill("demo", None, "featured", upload, _access(c, is_admin=True))
    assert [(op, tok) for op, _, tok in c.calls] == [("create", "ADMIN")]
    assert synced == ["ADMIN"]
    assert c.star_tokens == ["USERPAT"]  # star 按人记，绝不能用 admin token

    c2 = _FakeClient({})
    with pytest.raises(HTTPException) as exc:
        await skills.create_skill("demo", None, "featured", upload, _access(c2, is_admin=False))
    assert exc.value.status_code == 403
    assert c2.calls == []


async def _aread(data: bytes) -> bytes:
    return data


@pytest.mark.asyncio
async def test_delete_seeded_featured_skill_refused(monkeypatch):
    monkeypatch.setattr(
        "blade_hub.gitea.service.preset_skill_rank", lambda: {("featured", "skill--seeded"): 0}
    )
    c = _FakeClient({"skill--seeded": ["preset"], "skill--uploaded": []})
    with pytest.raises(HTTPException) as exc:
        await skills.delete_skill("Featured", "Seeded", _access(c, is_admin=True), session=None)
    assert exc.value.status_code == 409
    assert c.calls == []

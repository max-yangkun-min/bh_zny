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

    async def add_repo_topic(self, org, name, topic, *, token):
        self.calls.append(("add", name, token))
        self.topics[name].append(topic)

    async def remove_repo_topic(self, org, name, topic, *, token):
        self.calls.append(("remove", name, token))
        self.topics[name].remove(topic)

    async def list_repos_in_org(self, org, *, token, page, limit):
        if page > 1:
            return []
        # id 稳定取自名字，测试里同名 = 同仓
        return [SimpleNamespace(id=sum(map(ord, n)), name=n, topics=t) for n, t in self.topics.items()]

    async def star_repo(self, org, name, *, token):
        self.starred.append(name)
        self.star_tokens.append(token)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(skills, "_skill_presets", lambda: ["featured"])
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")


def _access(client, *, is_admin: bool) -> SkillsAccess:
    return SkillsAccess(client, "USERPAT", SimpleNamespace(id="u1"), "alice", is_admin)


async def test_elevation_scope():
    c = _FakeClient({})
    admin, user = _access(c, is_admin=True), _access(c, is_admin=False)
    assert (await skills._elevate_for_preset(admin, "Featured")).token == "ADMIN"  # casefold
    # 非精选 org：管理员也不提权，仍由 Gitea 按个人 PAT 判
    assert await skills._elevate_for_preset(admin, "someorg") is admin
    assert await skills._elevate_for_preset(user, "featured") is user
    # 已登录但 PAT 未配发（gitea_username=None）不算可写，不能提权
    no_pat = SkillsAccess(c, "ADMIN", SimpleNamespace(id="u1"), None, True)
    assert await skills._elevate_for_preset(no_pat, "featured") is no_pat


@pytest.mark.asyncio
async def test_set_preinstalled_toggles_preset_topic_only():
    c = _FakeClient({"skill--a": ["has-tools"]})
    body = skills.PreinstalledRequest
    gitea_provisioning._preset_sync_at["u1:p:o"] = 1.0
    await skills.set_preinstalled("featured", "a", body(preinstalled=True), _access(c, is_admin=True))
    assert c.topics["skill--a"] == ["has-tools", "preset"]
    # 打开预装：清掉节流，所有人下一个请求就补装
    assert gitea_provisioning._preset_sync_at == {}
    gitea_provisioning._preset_sync_at["u1:p:o"] = 1.0
    # 单 topic 端点，不整份替换——否则会盖掉发布路径同时写的 has-flow
    assert c.calls == [("add", "skill--a", "ADMIN")]
    await skills.set_preinstalled("featured", "a", body(preinstalled=False), _access(c, is_admin=True))
    assert c.topics["skill--a"] == ["has-tools"]
    assert c.calls[-1] == ("remove", "skill--a", "ADMIN")
    assert "u1:p:o" not in gitea_provisioning._preset_sync_at  # 继承渠道的公司也要同步减法
    gitea_provisioning._preset_sync_at.clear()
    # 已经是目标状态：不写
    await skills.set_preinstalled("featured", "a", body(preinstalled=False), _access(c, is_admin=True))
    assert c.calls[-1] == ("remove", "skill--a", "ADMIN") and len(c.calls) == 2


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


class _FakeUdb:
    """preset_installs 表 + 旧标志位的内存版。"""

    def __init__(self, *, legacy_done: bool = False):
        self.seen: set[str] = set()
        self.legacy_done = legacy_done

    def has_installed_presets(self, uid):
        return self.legacy_done

    def get_gitea_credentials(self, uid):
        return ("alice", "enc")

    def preset_installs_seen(self, uid):
        return set(self.seen)

    def mark_preset_installs(self, uid, repos, *, set_legacy_flag=False):
        self.seen.update(repos)
        if set_legacy_flag:
            self.legacy_done = True


@pytest.fixture
def _preset_env(monkeypatch):
    monkeypatch.setattr(gitea_provisioning, "decrypt_pat", lambda enc: "USERPAT")
    monkeypatch.setattr("blade_hub.gitea.service.preset_org_names", lambda prefix: ["featured"])
    gitea_provisioning._preset_sync_at.clear()
    return monkeypatch


def _k(name: str, id_=None) -> str:
    return str(sum(map(ord, name)) if id_ is None else id_)


async def _sync(c, udb, uid="u1"):
    gitea_provisioning._preset_sync_at.clear()  # 测试里跳过节流
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id=uid), udb=udb)


@pytest.mark.asyncio
async def test_preset_sync_installs_only_preset_topic_and_catches_up(_preset_env):
    c = _FakeClient({"skill--pre": ["preset"], "skill--shelf": [], "solution--x": ["preset"]})
    _preset_env.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    udb = _FakeUdb()
    await _sync(c, udb)
    assert (c.starred, c.star_tokens) == (["skill--pre"], ["USERPAT"])
    # 新用户第一次记账：哨兵 + 旧标志位一起写上，滚动升级时旧副本不会再给他重装
    assert udb.seen == {_k("skill--pre"), "*"}
    assert udb.legacy_done is True

    # 用户卸载后再同步：已登记，不重装
    await _sync(c, udb)
    assert c.starred == ["skill--pre"]

    # 管理员之后新增/新标一个预装 → 老用户下次同步补装
    c.topics["skill--new"] = ["Preset"]  # 大小写不敏感
    await _sync(c, udb)
    assert c.starred == ["skill--pre", "skill--new"]
    assert udb.seen == {_k("skill--pre"), _k("skill--new"), "*"}


@pytest.mark.asyncio
async def test_preset_sync_legacy_user_cutover_registers_without_star(_preset_env):
    c = _FakeClient({"skill--pre": ["preset"], "skill--shelf": []})
    _preset_env.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    udb = _FakeUdb(legacy_done=True)
    await _sync(c, udb)
    assert c.starred == []  # 老用户可能主动卸载过，不重装
    assert udb.seen == {_k("skill--pre"), "*"}  # 哨兵 = 切换完成；旧标志位保留
    assert udb.legacy_done is True
    # 切换之后新出现的预装照常补装
    c.topics["skill--new"] = ["preset"]
    await _sync(c, udb)
    assert c.starred == ["skill--new"]


@pytest.mark.asyncio
async def test_preset_sync_legacy_cutover_with_no_presets_still_transitions(_preset_env):
    """切换时精选 org 里一个开预装的都没有 → 标志位也得清，之后新标的才会补装。"""
    c = _FakeClient({"skill--shelf": []})
    _preset_env.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    udb = _FakeUdb(legacy_done=True)
    await _sync(c, udb)
    assert udb.seen == {"*"}
    c.topics["skill--new"] = ["preset"]
    await _sync(c, udb)
    assert c.starred == ["skill--new"]


@pytest.mark.asyncio
async def test_preset_sync_legacy_cutover_all_or_nothing(_preset_env):
    """切换中途 Gitea 出错：不登记、不清标志位，下次整批重来。"""
    c = _FakeClient({"skill--pre": ["preset"]})

    async def _list(org, *, token, page, limit):
        return [SimpleNamespace(id=1, name="skill--pre", topics=None)] if page == 1 else []

    c.list_repos_in_org = _list
    c.fail_topics = True
    _preset_env.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    udb = _FakeUdb(legacy_done=True)
    await _sync(c, udb)
    assert udb.seen == set()  # 连哨兵都不写


@pytest.mark.asyncio
async def test_preset_sync_throttled_per_user(_preset_env):
    c = _FakeClient({"skill--pre": ["preset"]})
    _preset_env.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    udb = _FakeUdb()
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u1"), udb=udb)
    c.topics["skill--new"] = ["preset"]
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u1"), udb=udb)
    assert c.starred == ["skill--pre"]  # 节流窗口内不再扫
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u2"), udb=_FakeUdb())
    assert c.starred == ["skill--pre", "skill--pre", "skill--new"]  # 另一个用户不受影响


@pytest.mark.asyncio
async def test_preset_sync_topic_fetch_failure_does_not_register(_preset_env):
    """列表没带 topics（None）→ 回捞；回捞失败必须不登记，下次重试。"""
    c = _FakeClient({"skill--pre": ["preset"]})

    async def _list(org, *, token, page, limit):
        return [SimpleNamespace(id=1, name="skill--pre", topics=None)] if page == 1 else []

    c.list_repos_in_org = _list
    _preset_env.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    udb = _FakeUdb()
    c.fail_topics = True
    await _sync(c, udb)
    assert (c.starred, udb.seen) == ([], {"*"})  # 扫了但没装上：只落哨兵
    c.fail_topics = False
    await _sync(c, udb)
    assert (c.starred, udb.seen) == (["skill--pre"], {_k("skill--pre", 1), "*"})


@pytest.mark.asyncio
async def test_preset_sync_partial_pass_registers_starred(_preset_env):
    """非切换：第二个 repo 回捞 topics 抛错，第一个已 star 的照样登记，不会每周期重 star。"""
    c = _FakeClient({"skill--a": ["preset"], "skill--b": ["preset"]})

    async def _list(org, *, token, page, limit):
        if page > 1:
            return []
        return [SimpleNamespace(id=1, name="skill--a", topics=["preset"]), SimpleNamespace(id=2, name="skill--b", topics=None)]

    c.list_repos_in_org = _list
    c.fail_topics = True
    _preset_env.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    udb = _FakeUdb()
    await _sync(c, udb)
    assert (c.starred, udb.seen) == (["skill--a"], {_k("skill--a", 1), "*"})


@pytest.mark.asyncio
async def test_preset_sync_bookkeeping_failure_does_not_raise(_preset_env):
    c = _FakeClient({"skill--a": ["preset"]})
    _preset_env.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    udb = _FakeUdb()

    def _boom(uid, repos, **kw):
        raise RuntimeError("db down")

    udb.mark_preset_installs = _boom
    await _sync(c, udb)  # 不抛
    assert c.starred == ["skill--a"]


@pytest.mark.asyncio
async def test_preset_sync_read_failure_writes_nothing(_preset_env):
    """记录都没读到（可能是老用户）→ 不能写哨兵，否则下次把他当新用户全装。"""
    c = _FakeClient({"skill--a": ["preset"]})
    _preset_env.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    udb = _FakeUdb(legacy_done=True)
    writes: list = []
    udb.preset_installs_seen = lambda uid: (_ for _ in ()).throw(RuntimeError("db down"))
    udb.mark_preset_installs = lambda uid, repos, **kw: writes.append(repos)
    await _sync(c, udb)
    assert (c.starred, writes) == ([], [])


@pytest.mark.asyncio
async def test_preset_sync_star_failure_retries_only_that_skill(_preset_env):
    c = _FakeClient({"skill--a": ["preset"], "skill--b": ["preset"]})
    _preset_env.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    real_star = c.star_repo

    async def _star(org, name, *, token):
        if name == "skill--b":
            raise GiteaError(500, "boom")
        await real_star(org, name, token=token)

    c.star_repo = _star
    udb = _FakeUdb()
    await _sync(c, udb)
    assert udb.seen == {_k("skill--a"), "*"}  # b 没登记
    c.star_repo = real_star
    await _sync(c, udb)
    assert c.starred == ["skill--a", "skill--b"]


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

    recorded: list[tuple] = []

    async def _record(*a):
        recorded.append(a)

    monkeypatch.setattr(skills.skill_owners, "record", _record)
    c = _FakeClient({})
    await skills.create_skill("demo", None, "featured", upload, _access(c, is_admin=True))
    assert recorded == []  # 精选的 owner 是渠道这个角色，不登记到个人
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
def test_userdb_preset_installs_roundtrip(tmp_path, monkeypatch):
    """真 sqlite：新表由 create_all 建出来；登记幂等、按用户隔离。"""
    monkeypatch.setattr(settings, "database_url", "", raising=False)
    from blade_hub.auth.db import UserDB

    udb = UserDB(tmp_path / "auth.db")
    assert udb.preset_installs_seen("u1") == set()
    udb.mark_preset_installs("u1", ["featured/skill--a", "featured/skill--b"])
    udb.mark_preset_installs("u1", ["featured/skill--b", "featured/skill--c"])  # 重复不炸
    assert udb.preset_installs_seen("u1") == {"featured/skill--a", "featured/skill--b", "featured/skill--c"}
    assert udb.preset_installs_seen("u2") == set()
    # set_legacy_flag 与登记同一事务落库
    real = udb.ensure_casdoor_user("sub-x", "alice", None)
    assert udb.has_installed_presets(real.id) is False
    udb.mark_preset_installs(real.id, ["*"], set_legacy_flag=True)
    assert udb.has_installed_presets(real.id) is True
    assert udb.preset_installs_seen(real.id) == {"*"}


def test_userdb_preset_installs_survives_concurrent_insert(tmp_path, monkeypatch):
    """另一路先写了重叠的行 → 本路回滚后补差集，独有的行不能丢。"""
    monkeypatch.setattr(settings, "database_url", "", raising=False)
    from blade_hub.auth import db as dbmod

    udb = dbmod.UserDB(tmp_path / "auth.db")
    orig_add = dbmod.Session.add
    raced = {"done": False}

    def racing_add(self, obj, *a, **kw):
        # 第一次 add 时模拟另一路已插入同一行：用独立连接写入，让本路 commit 撞主键
        if not raced["done"] and isinstance(obj, dbmod.PresetInstall):
            raced["done"] = True
            dbmod.UserDB(tmp_path / "auth.db").mark_preset_installs(obj.user_id, ["featured/skill--a"])
        return orig_add(self, obj, *a, **kw)

    monkeypatch.setattr(dbmod.Session, "add", racing_add)
    # set_legacy_flag=True 走 execute 的 autoflush 路径，撞主键点在 commit 之前
    real = udb.ensure_casdoor_user("sub-race", "bob", None)
    udb.mark_preset_installs(real.id, ["featured/skill--a", "featured/skill--b"], set_legacy_flag=True)
    assert udb.preset_installs_seen(real.id) == {"featured/skill--a", "featured/skill--b"}
    assert udb.has_installed_presets(real.id) is True


@pytest.mark.asyncio
async def test_preset_sync_throttle_evicts_expired(_preset_env):
    c = _FakeClient({})
    _preset_env.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    gitea_provisioning._preset_sync_at["stale"] = -1e9
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u1"), udb=_FakeUdb())
    assert set(gitea_provisioning._preset_sync_at) == {"u1::"}  # 键 = 用户:渠道:公司，没有时那段为空


@pytest.mark.asyncio
async def test_preset_sync_recreated_repo_gets_installed_again(_preset_env):
    """同名删了重建（delete_skill / 删仓后 bootstrap 重灌）= 新 repo id → 老登记失配，照常补装。"""
    c = _FakeClient({"skill--a": ["preset"]})
    _preset_env.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    udb = _FakeUdb()
    await _sync(c, udb)
    assert c.starred == ["skill--a"]

    async def _list(org, *, token, page, limit):
        return [SimpleNamespace(id=999, name="skill--a", topics=["preset"])] if page == 1 else []

    c.list_repos_in_org = _list
    await _sync(c, udb)
    assert c.starred == ["skill--a", "skill--a"]


@pytest.mark.asyncio
async def test_disabling_preinstall_that_another_admin_just_removed_is_fine():
    from blade_hub.gitea.errors import GiteaNotFound

    c = _FakeClient({"skill--a": ["preset"]})

    async def already_gone(org, name, topic, *, token):
        c.topics[name] = []
        raise GiteaNotFound(404, "topic not found")

    c.remove_repo_topic = already_gone
    # 两个管理员同时关预装:后到的 DELETE 拿到 404,目标状态已达成,不是 skill 不存在
    await skills.set_preinstalled(
        "featured", "a", skills.PreinstalledRequest(preinstalled=False), _access(c, is_admin=True)
    )
    assert c.topics["skill--a"] == []

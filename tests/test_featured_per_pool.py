"""P1：精选按渠道——登录用户看本渠道的 pool-<id> org；预装也扫它（设计稿 §7）。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from blade_hub.auth import gitea_provisioning
from blade_hub.gitea.access import SkillsAccess, Tenant
from blade_hub.gitea.errors import GiteaError, GiteaNotFound
from blade_hub.reserved_orgs import is_reserved_org
from blade_hub.gitea import service as gitea_service
from blade_hub.routers import skills


class _NoShares:
    """list_orgs 的 session 替身：默认没人分享给我。"""

    def __init__(self, first=None):
        self._first = first

    async def exec(self, stmt):
        first = self._first
        return SimpleNamespace(first=lambda: first)


class _OrgClient:
    def __init__(self, orgs: set[str], fail: bool = False, visibility: str = "private"):
        self.orgs, self.fail, self.calls, self.visibility = orgs, fail, 0, visibility

    async def get_org(self, name, *, token):
        self.calls += 1
        if self.fail:
            raise GiteaError(500, "boom")
        return SimpleNamespace(username=name, visibility=self.visibility) if name in self.orgs else None


def _access(client, tenant: Tenant | None, *, user=True) -> SkillsAccess:
    return SkillsAccess(client, "PAT", SimpleNamespace(id="u1") if user else None, "alice" if user else None, False, tenant or Tenant())


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(skills, "_skill_presets", lambda: ["featured"])
    gitea_service._pool_org_seen.clear()


async def test_presets_follow_the_users_pool_org_when_projected():
    c = _OrgClient({"pool-p1"})
    assert await skills._skill_presets_for(_access(c, Tenant(pool_id="p1"))) == ["pool-p1"]
    assert await skills._skill_presets_for(_access(c, Tenant(pool_id="p1"))) == ["pool-p1"]
    assert c.calls == 1  # 一分钟内按 pool 缓存


async def test_pool_org_cache_is_per_caller_token():
    # 私有 org 只对已投影成员可见：A 查不到不能替 B 缓存成"未投影"，反之亦然
    c = _OrgClient({"pool-p1"})
    assert await gitea_service.resolve_pool_org(c, "tok-a", "p1") == "pool-p1"
    assert await gitea_service.resolve_pool_org(c, "tok-b", "p1") == "pool-p1"
    assert c.calls == 2


async def test_presets_fall_back_to_yaml_for_anonymous_old_token_missing_org_or_error():
    assert await skills._skill_presets_for(_access(_OrgClient({"pool-p1"}), None, user=False)) == ["featured"]
    assert await skills._skill_presets_for(_access(_OrgClient({"pool-p1"}), Tenant())) == ["featured"]  # 老令牌
    assert await skills._skill_presets_for(_access(_OrgClient(set()), Tenant(pool_id="p9"))) == ["featured"]  # 未投影
    gitea_service._pool_org_seen.clear()
    assert await skills._skill_presets_for(_access(_OrgClient(set(), fail=True), Tenant(pool_id="p1"))) == ["featured"]
    # 存量用户自建的同名 org 是 public：不是 bo 投影的，不能当渠道精选
    gitea_service._pool_org_seen.clear()
    assert await skills._skill_presets_for(_access(_OrgClient({"pool-p1"}, visibility="public"), Tenant(pool_id="p1"))) == ["featured"]


def test_projected_org_prefixes_are_reserved():
    for name in ("pool-p1", "POOL-p1", "org-o28", "Org-x"):
        assert is_reserved_org(name)
    assert not is_reserved_org("alice")


class _PreinstallClient:
    def __init__(self, pool_visibility: str = "private"):
        self.listed: list[str] = []
        self.starred: list[str] = []
        self.pool_visibility = pool_visibility

    async def get_org(self, name, *, token):
        return SimpleNamespace(username=name, visibility=self.pool_visibility) if name == "pool-p1" else None

    async def list_repos_in_org(self, org, *, token, page, limit):
        self.listed.append(org)
        if org == "pool-p1":
            return [SimpleNamespace(id=7, name="skill--pool-pre", topics=["preset"]), SimpleNamespace(id=8, name="skill--pool-shelf", topics=[])] if page == 1 else []
        if org == "featured":
            return [SimpleNamespace(id=1, name="skill--global", topics=["preset"])] if page == 1 else []
        raise GiteaNotFound(404, "no org")

    async def star_repo(self, org, name, *, token):
        self.starred.append(f"{org}/{name}")


class _Udb:
    def __init__(self):
        self.seen: set[str] = set()

    def get_gitea_credentials(self, uid):
        return ("alice", "enc")

    def preset_installs_seen(self, uid):
        return set(self.seen)

    def has_installed_presets(self, uid):
        return False

    def mark_preset_installs(self, uid, keys, set_legacy_flag=False):
        self.seen.update(keys)


async def test_preinstall_scans_pool_org_too(monkeypatch):
    gitea_service._pool_org_seen.clear()
    monkeypatch.setattr(gitea_provisioning, "decrypt_pat", lambda enc: "USERPAT")
    monkeypatch.setattr("blade_hub.gitea.service.preset_org_names", lambda prefix: ["featured"])
    c = _PreinstallClient()
    monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    gitea_provisioning._preset_sync_at.clear()
    udb = _Udb()
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u1"), udb=udb, pool_id="p1")
    # 有渠道精选就只扫它（和「精选」页签一致）；平台精选不再扫，否则同一个 skill 装两遍
    assert c.listed == ["pool-p1"]
    assert c.starred == ["pool-p1/skill--pool-pre"]  # 渠道 org 里只装带 preset topic 的

    # 渠道 org 还没投影（404）：不影响全局精选
    c2 = _PreinstallClient()
    monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: c2)
    gitea_provisioning._preset_sync_at.clear()
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u2"), udb=_Udb(), pool_id="p-missing")
    assert c2.starred == ["featured/skill--global"]

    # 同名但 public 的 org（升级前用户自建）：不是 bo 投影的，不扫、不预装
    gitea_service._pool_org_seen.clear()
    c4 = _PreinstallClient(pool_visibility="public")
    monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: c4)
    gitea_provisioning._preset_sync_at.clear()
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u4"), udb=_Udb(), pool_id="p1")
    assert c4.listed == ["featured"]
    gitea_service._pool_org_seen.clear()

    # 老令牌没带 pool_id：只扫全局——哪怕用户表里存着旧渠道，也以本次令牌为准
    c3 = _PreinstallClient()
    monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: c3)
    gitea_provisioning._preset_sync_at.clear()
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u3", pool_id="p1"), udb=_Udb(), pool_id=None)
    assert c3.listed == ["featured"]


async def test_legacy_cutover_still_installs_channel_presets(monkeypatch):
    """老用户切换只对旧的全局精选"只登记不装"；渠道精选是新引入的，照常装。"""
    gitea_service._pool_org_seen.clear()
    monkeypatch.setattr(gitea_provisioning, "decrypt_pat", lambda enc: "USERPAT")
    monkeypatch.setattr("blade_hub.gitea.service.preset_org_names", lambda prefix: ["featured"])
    c = _PreinstallClient()
    monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    gitea_provisioning._preset_sync_at.clear()

    class LegacyUdb(_Udb):
        def has_installed_presets(self, uid):
            return True  # 旧标志位在、没有哨兵 = 老用户首次走新逻辑

    udb = LegacyUdb()
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="old"), udb=udb, pool_id="p1")
    assert c.starred == ["pool-p1/skill--pool-pre"]  # 渠道管理员自己建的（不是副本）：真装
    assert "7" in udb.seen


class _CopyClient(_PreinstallClient):
    """渠道精选里是平台精选的副本：id 不同，parent 指向原件。"""

    def __init__(self, parent_starred: bool):
        super().__init__()
        self.parent_starred = parent_starred
        self.unstarred: list[str] = []
        self.fail_unstar = False

    async def list_repos_in_org(self, org, *, token, page, limit):
        self.listed.append(org)
        if org != "pool-p1" or page != 1:
            return []
        parent = SimpleNamespace(id=1, name="skill--global", owner_login="featured")
        return [SimpleNamespace(id=70, name="skill--global", topics=["preset"], parent=parent)]

    async def is_starred(self, owner, name, *, token):
        return self.parent_starred

    async def unstar_repo(self, owner, name, *, token):
        if self.fail_unstar:
            raise GiteaError(500, "boom")
        self.unstarred.append(f"{owner}/{name}")
        self.parent_starred = False


async def test_copies_inherit_the_users_verdict_on_the_original(monkeypatch):
    monkeypatch.setattr(gitea_provisioning, "decrypt_pat", lambda enc: "USERPAT")
    monkeypatch.setattr("blade_hub.gitea.service.preset_org_names", lambda prefix: ["featured"])

    async def run(client, udb):
        gitea_service._pool_org_seen.clear()
        gitea_provisioning._preset_sync_at.clear()
        monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: client)
        await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u"), udb=udb, pool_id="p1")

    class LegacyUdb(_Udb):
        def has_installed_presets(self, uid):
            return True

    def handled_original():
        u = _Udb()
        u.seen = {"1"}
        return u

    for udb in (handled_original(), LegacyUdb()):  # 有逐个记录的用户、只有总标志的老用户
        # 原件还装着：改装副本，原件卸掉——「已安装」里不会出现两份
        c = _CopyClient(parent_starred=True)
        await run(c, udb)
        assert c.starred == ["pool-p1/skill--global"] and c.unstarred == ["featured/skill--global"]
        assert "70" in udb.seen
    for udb in (handled_original(), LegacyUdb()):
        # 原件被他卸载了：副本不装回来
        c = _CopyClient(parent_starred=False)
        await run(c, udb)
        assert c.starred == [] and c.unstarred == [] and "70" in udb.seen

    # 副本装上了、原件没卸掉：不登记，下次同步接着卸——否则两份永远都装着
    udb = handled_original()
    c = _CopyClient(parent_starred=True)
    c.fail_unstar = True
    await run(c, udb)
    assert c.starred == ["pool-p1/skill--global"] and "70" not in udb.seen
    c.fail_unstar = False
    await run(c, udb)
    assert c.unstarred == ["featured/skill--global"] and "70" in udb.seen

    # "搬过了"要在卸原件之前落库：卸完后这一轮在别处失败、登记作废，重试时才不会当成他自己卸的
    class SeesBooksAtUnstar(_CopyClient):
        async def unstar_repo(self, owner, name, *, token):
            self.books = set(self.udb.seen)
            await super().unstar_repo(owner, name, token=token)

    for udb in (handled_original(), LegacyUdb()):
        c = SeesBooksAtUnstar(parent_starred=True)
        c.udb = udb
        await run(c, udb)
        assert {"moved:1", "1"} <= c.books

    # 老用户卸原件失败：不能写"已切换"，否则下次不再走这条路，两份永远都装着
    from blade_hub import featured_seed

    monkeypatch.setattr(featured_seed, "_done", {"pool-p1"})  # 渠道精选已灌完，切换不因为它推迟
    udb = LegacyUdb()
    c = _CopyClient(parent_starred=True)
    c.fail_unstar = True
    await run(c, udb)
    assert gitea_provisioning.LEGACY_CUTOVER_DONE not in udb.seen and "70" not in udb.seen
    c.fail_unstar = False
    await run(c, udb)
    assert c.unstarred == ["featured/skill--global"] and {"70", gitea_provisioning.LEGACY_CUTOVER_DONE} <= udb.seen

    # 换渠道：原件是上次搬迁卸掉的，不是他自己卸的——新渠道的副本照装；他卸载过的照旧不装
    class OtherChannel(_CopyClient):
        async def list_repos_in_org(self, org, *, token, page, limit):
            repos = await super().list_repos_in_org(org, token=token, page=page, limit=limit)
            for r in repos:
                r.id = 71  # 另一个渠道里的另一份副本
            return repos

    for make, was_installed in ((handled_original, True), (LegacyUdb, True), (handled_original, False), (LegacyUdb, False)):
        udb = make()
        await run(_CopyClient(parent_starred=was_installed), udb)  # 第一个渠道
        c = OtherChannel(parent_starred=False)
        await run(c, udb)
        assert c.starred == (["pool-p1/skill--global"] if was_installed else []) and "71" in udb.seen
    monkeypatch.setattr(featured_seed, "_done", set())

    # 列表没带 parent（只说它是 fork）：要单独取一次，不然副本会被当成新 skill 装上
    class NoParentInList(_CopyClient):
        async def list_repos_in_org(self, org, *, token, page, limit):
            repos = await super().list_repos_in_org(org, token=token, page=page, limit=limit)
            self._full = list(repos)
            return [SimpleNamespace(id=r.id, name=r.name, topics=r.topics, fork=True, parent=None) for r in repos]

        async def get_repo(self, org, name, *, token):
            return next((r for r in self._full if r.name == name), None)

    for udb in (handled_original(), LegacyUdb()):
        c = NoParentInList(parent_starred=False)  # 他卸载过原件
        await run(c, udb)
        assert c.starred == [] and "70" in udb.seen

    # 管理员从别处（不是平台精选）fork 来当预装的：不是副本，走正常安装
    class ForkOfSomethingElse(_CopyClient):
        async def list_repos_in_org(self, org, *, token, page, limit):
            repos = await super().list_repos_in_org(org, token=token, page=page, limit=limit)
            for r in repos:
                r.parent = SimpleNamespace(id=999, name="skill--global", owner_login="someone")
            return repos

    for udb in (handled_original(), LegacyUdb()):
        c = ForkOfSomethingElse(parent_starred=False)
        await run(c, udb)
        assert c.starred == ["pool-p1/skill--global"] and "70" in udb.seen

    # 全新用户：直接装副本，不去管原件
    c = _CopyClient(parent_starred=False)
    fresh = _Udb()
    await run(c, fresh)
    assert c.starred == ["pool-p1/skill--global"] and c.unstarred == [] and "70" in fresh.seen


def test_pool_org_skills_classified_as_preset_not_user_owned():
    from blade_hub.gitea.models import GiteaRepo
    from blade_hub.gitea.service import repo_to_summary

    repo = GiteaRepo(id=1, name="skill--x", full_name="pool-p1/skill--x", owner={"id": 1, "login": "pool-p1"})
    s = repo_to_summary(repo, topics=[], gitea_username="alice", starred_repo_ids=set(), pool_orgs=["pool-p1"])
    assert s.is_preset is True and s.owner_user_id is None
    # 存量个人账号恰好叫 pool-x：它分享出来的仓库对别人也不是精选——只认解析出来的那个渠道 org
    legacy = GiteaRepo(id=2, name="skill--y", full_name="pool-x/skill--y", owner={"id": 2, "login": "pool-x"})
    s2 = repo_to_summary(legacy, topics=[], gitea_username="bob", starred_repo_ids=set(), pool_orgs=["pool-p1"])
    assert s2.is_preset is False and s2.owner_user_id == "pool-x"


def test_personal_username_never_takes_projected_org_prefix():
    from blade_hub.auth.gitea_provisioning import _slug_from_email

    assert _slug_from_email("pool-sales@example.com", "x") == "u-pool-sales"
    assert _slug_from_email(None, "org-28") == "u-org-28"
    assert _slug_from_email("alice@example.com", "x") == "alice"


def test_personal_namespace_wins_over_prefix_classification():
    from blade_hub.gitea.models import GiteaRepo
    from blade_hub.gitea.service import repo_to_summary

    # 存量里若真有个叫 pool-x 的个人账号：他自己名下的仓库仍按"我的"分类
    repo = GiteaRepo(id=1, name="skill--x", full_name="pool-x/skill--x", owner={"id": 1, "login": "pool-x"})
    s = repo_to_summary(repo, topics=[], gitea_username="pool-x", starred_repo_ids=set())
    assert s.is_preset is False and s.owner_user_id == "pool-x" and s.is_owner is True


async def test_solution_org_selector_hides_projected_orgs():
    from blade_hub.solutions.routers.solutions import list_solution_orgs

    class Client:
        async def list_my_orgs(self, *, token):
            return [SimpleNamespace(username=u, full_name=u.upper()) for u in ("org-o28", "pool-p1", "legacy-team")]

    resp = await list_solution_orgs(_access(Client(), Tenant(pool_id="p1", org_id="o28")))
    assert resp["orgs"] == ["legacy-team", "alice"]  # 投影 org 不出现，个人空间兜底
    assert all(o["writable"] for o in resp["org_options"])


async def test_solution_selector_keeps_legacy_prefixed_personal_namespace_writable():
    from blade_hub.solutions.routers.solutions import list_solution_orgs

    class Client:
        async def list_my_orgs(self, *, token):
            return []

    access = SkillsAccess(Client(), "PAT", SimpleNamespace(id="u1"), "pool-x", False, Tenant())
    resp = await list_solution_orgs(access)
    assert resp["orgs"] == ["pool-x"] and resp["org_options"][0]["writable"] is True


async def test_preinstall_throttle_is_keyed_by_pool(monkeypatch):
    """令牌里的渠道变了，即使还在节流窗口内也要按新渠道补装。"""
    gitea_service._pool_org_seen.clear()
    monkeypatch.setattr(gitea_provisioning, "decrypt_pat", lambda enc: "USERPAT")
    monkeypatch.setattr("blade_hub.gitea.service.preset_org_names", lambda prefix: [])

    class TwoPools(_PreinstallClient):
        async def get_org(self, name, *, token):
            return SimpleNamespace(username=name, visibility="private")

        async def list_repos_in_org(self, org, *, token, page, limit):
            self.listed.append(org)
            return [SimpleNamespace(id=hash(org) % 10000, name="skill--x", topics=["preset"])] if page == 1 else []

    c = TwoPools()
    monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    gitea_provisioning._preset_sync_at.clear()
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u1"), udb=_Udb(), pool_id="p1")
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u1"), udb=_Udb(), pool_id="p1")  # 同渠道被节流
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u1"), udb=_Udb(), pool_id="p2")  # 换渠道立刻扫
    assert c.listed == ["pool-p1", "pool-p2"]


async def test_org_selector_never_marks_pool_org_admin_writable(monkeypatch):
    monkeypatch.setattr(skills, "_can_admin_presets", AsyncMock(return_value=True))
    monkeypatch.setattr(skills, "is_reserved_org", lambda org: org in ("featured", "pool-p1"))

    class Client:
        async def list_my_orgs(self, *, token):
            return [SimpleNamespace(username="pool-p1", full_name="军工")]

        async def get_org(self, name, *, token):
            return SimpleNamespace(username=name, full_name="军工", visibility="private")

    resp = await skills.list_orgs(_access(Client(), Tenant(pool_id="p1")), _NoShares())
    by_id = {o["id"]: o for o in resp["org_options"]}
    assert by_id["pool-p1"]["can_author_preset_skill"] is False  # 渠道 org 不提权，别标成可建
    assert by_id["pool-p1"]["can_author"] is False


async def test_org_selector_exposes_tenant_mode_and_company_org(monkeypatch):
    monkeypatch.setattr(skills, "is_reserved_org", lambda org: org.startswith(("pool-", "org-")))

    class Client:
        async def list_my_orgs(self, *, token):
            # Gitea 拼写与令牌 org_id 大小写不同也要认出来，且按 Gitea 拼写返回
            return [SimpleNamespace(username="pool-p1", full_name="军工"), SimpleNamespace(username="org-O28", full_name="28所")]

        async def get_org(self, name, *, token):
            return SimpleNamespace(username=name, full_name=None, visibility="private")

    resp = await skills.list_orgs(_access(Client(), Tenant(pool_id="p1", org_id="o28")), _NoShares())
    assert resp["tenant_mode"] is True and resp["has_shared"] is False
    by_id = {o["id"]: o for o in resp["org_options"]}
    assert by_id["pool-p1"]["kind"] == "preset"
    # fork / 模板上传拿 can_author 当选项，而那两条路对保留 org 403：公司 org 不能标可建
    assert by_id["org-O28"] == {
        "id": "org-O28", "display_name": "28所", "kind": "company", "is_mine": False,
        "can_author": False, "can_author_preset_skill": False,
    }
    assert by_id["alice"]["kind"] == "personal"

    # 有 org_id 但 bo 还没投影公司 org：租户模式照常，只是没有 company 选项
    class NotProjected(Client):
        async def list_my_orgs(self, *, token):
            return [SimpleNamespace(username="pool-p1", full_name="军工")]

    resp = await skills.list_orgs(_access(NotProjected(), Tenant(pool_id="p1", org_id="o28")), _NoShares(first=7))
    assert resp["tenant_mode"] is True and not [o for o in resp["org_options"] if o["kind"] == "company"]
    assert resp["has_shared"] is True  # 没公司 org 但有人分享给我：前端据此仍出「组织」页签

    # 老令牌 / 匿名：不是租户模式，选择器行为不变
    assert (await skills.list_orgs(_access(Client(), Tenant()), _NoShares()))["tenant_mode"] is False
    anon = await skills.list_orgs(_access(Client(), None, user=False), _NoShares(first=7))
    assert anon["tenant_mode"] is False and "org-O28" not in anon["orgs"]
    assert anon["has_shared"] is False  # 匿名不查表


async def test_legacy_cutover_waits_for_the_seed_to_finish(monkeypatch):
    from blade_hub import featured_seed
    from blade_hub.auth.gitea_provisioning import LEGACY_CUTOVER_DONE
    from blade_hub.config import settings

    monkeypatch.setattr(gitea_provisioning, "decrypt_pat", lambda enc: "USERPAT")
    monkeypatch.setattr("blade_hub.gitea.service.preset_org_names", lambda prefix: ["featured"])
    # 没配 admin token 也一样要等：以后配上了（或有人手工灌了），副本照样会进来
    monkeypatch.setattr(settings, "gitea_admin_token", "")
    monkeypatch.setattr(featured_seed, "seed_in_background", lambda *a, **kw: None)
    featured_seed._done.clear()

    class LegacyUdb(_Udb):
        def has_installed_presets(self, uid):
            return True

    async def run(client, udb):
        gitea_service._pool_org_seen.clear()
        gitea_provisioning._preset_sync_at.clear()
        monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: client)
        await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="old"), udb=udb, pool_id="p1")

    # 还在灌（或永远灌不完：平台精选是空的）：渠道管理员自己建的预装照常装，只是不写哨兵
    udb = LegacyUdb()
    own = _PreinstallClient()
    await run(own, udb)
    assert own.starred == ["pool-p1/skill--pool-pre"] and "7" in udb.seen
    assert LEGACY_CUTOVER_DONE not in udb.seen  # 下一轮仍按老用户对待

    # 灌完了：副本沿用原件的结论——他卸载过，就不装回来；这时才写哨兵
    featured_seed._done.add("pool-p1")
    c = _CopyClient(parent_starred=False)
    await run(c, udb)
    assert c.starred == [] and "70" in udb.seen and LEGACY_CUTOVER_DONE in udb.seen
    featured_seed._done.clear()


async def test_copies_that_are_not_presets_are_left_unrecorded(monkeypatch):
    monkeypatch.setattr(gitea_provisioning, "decrypt_pat", lambda enc: "USERPAT")
    monkeypatch.setattr("blade_hub.gitea.service.preset_org_names", lambda prefix: ["featured"])

    class ShelfOnly(_CopyClient):
        topics: list[str] = []

        async def list_repos_in_org(self, org, *, token, page, limit):
            repos = await super().list_repos_in_org(org, token=token, page=page, limit=limit)
            for r in repos:
                r.topics = list(self.topics)
            return repos

    class LegacyUdb(_Udb):
        def has_installed_presets(self, uid):
            return True

    udb = LegacyUdb()
    c = ShelfOnly(parent_starred=True)

    async def run():
        gitea_service._pool_org_seen.clear()
        gitea_provisioning._preset_sync_at.clear()
        monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
        await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u"), udb=udb, pool_id="p1")

    await run()
    assert c.starred == [] and "70" not in udb.seen  # 只上架不预装：不装、也不登记
    c.topics = ["preset"]  # 管理员后来把它标成预装
    await run()
    assert c.starred == ["pool-p1/skill--global"] and "70" in udb.seen  # 能补装


async def test_preinstall_looks_again_soon_when_the_pool_org_is_not_projected_yet(monkeypatch):
    monkeypatch.setattr(gitea_provisioning, "decrypt_pat", lambda enc: "USERPAT")
    monkeypatch.setattr("blade_hub.gitea.service.preset_org_names", lambda prefix: ["featured"])
    gitea_service._pool_org_seen.clear()
    gitea_provisioning._preset_sync_at.clear()

    class NotYet(_PreinstallClient):
        async def get_org(self, name, *, token):
            return None

    c = NotYet()
    monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    clock = [1000.0]
    monkeypatch.setattr(gitea_provisioning.time, "monotonic", lambda: clock[0])
    sync = lambda: gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u"), udb=_Udb(), pool_id="p1")  # noqa: E731
    await sync()
    clock[0] += 30
    await sync()
    assert c.listed.count("featured") == 1  # 一分钟内不重扫
    clock[0] += 40
    await sync()
    assert c.listed.count("featured") == 2  # 过了一分钟就再看，不等满十分钟


async def test_preinstall_looks_again_soon_while_the_pool_is_still_being_seeded(monkeypatch):
    from blade_hub import featured_seed
    from blade_hub.config import settings

    monkeypatch.setattr(gitea_provisioning, "decrypt_pat", lambda enc: "USERPAT")
    monkeypatch.setattr("blade_hub.gitea.service.preset_org_names", lambda prefix: ["featured"])
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    monkeypatch.setattr(featured_seed, "seed_in_background", lambda *a, **kw: None)  # 这个实例灌失败了
    monkeypatch.setattr(featured_seed, "_done", set())
    gitea_service._pool_org_seen.clear()
    gitea_provisioning._preset_sync_at.clear()
    c = _PreinstallClient()
    monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    clock = [1000.0]
    monkeypatch.setattr(gitea_provisioning.time, "monotonic", lambda: clock[0])
    sync = lambda: gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u"), udb=_Udb(), pool_id="p1")  # noqa: E731
    await sync()
    clock[0] += 70  # 这期间别的实例灌完了：它清不到这个进程的节流，得自己一分钟后再看
    await sync()
    assert c.listed.count("pool-p1") == 2
    monkeypatch.setattr(featured_seed, "_done", {"pool-p1"})
    clock[0] += 70
    await sync()
    clock[0] += 70
    await sync()
    assert c.listed.count("pool-p1") == 3  # 灌完之后回到十分钟一次

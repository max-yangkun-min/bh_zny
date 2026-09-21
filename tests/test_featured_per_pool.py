"""P1：精选按渠道——登录用户看本渠道的 pool-<id> org；预装也扫它（设计稿 §7）。"""

from __future__ import annotations

from types import SimpleNamespace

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
    assert c.listed == ["featured", "pool-p1"]
    assert c.starred == ["featured/skill--global", "pool-p1/skill--pool-pre"]  # 渠道 org 里只装带 preset topic 的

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
    assert c.starred == ["pool-p1/skill--pool-pre"]  # 全局的只登记，渠道的真装
    assert {"1", "7"} <= udb.seen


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
    monkeypatch.setattr(skills, "_can_admin_presets", lambda access: True)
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

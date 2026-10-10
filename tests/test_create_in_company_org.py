"""P1：组织用户新建 skill 落公司的 Gitea org（docs/BH重构设计-skill权限 §3）。"""

from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from blade_hub.config import settings
from blade_hub.gitea.access import SkillsAccess, Tenant
from blade_hub.gitea.errors import GiteaError
from blade_hub.routers import skills


def _zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("SKILL.md", "---\nname: demo\ndescription: d\n---\n")
    return buf.getvalue()


_owners: list[tuple] = []  # create_skill 登记的 owner（真表的读写见 test_skill_owners.py）


async def _aread() -> bytes:
    return _zip()


class _Client:
    def __init__(self, orgs: set[str]):
        self.orgs = orgs
        self.calls: list[tuple] = []
        self.fail_collab = False

    async def get_org(self, name, *, token):
        self.calls.append(("get_org", name, token))
        return SimpleNamespace(username=name) if name in self.orgs else None

    async def create_repo_in_org(self, org, name, *, token, **kw):
        self.calls.append(("create_in_org", org, name, token, kw.get("private")))
        return SimpleNamespace(id=42)

    async def get_repo(self, org, name, *, token):
        return SimpleNamespace(id=42)  # 回滚前复核：名字下还是刚建的那个

    async def create_user_repo(self, name, *, token, **kw):
        self.calls.append(("create_user", name, token))

    async def add_collaborator(self, owner, repo, username, *, permission, token):
        if self.fail_collab:
            raise GiteaError(500, "boom")
        self.calls.append(("collab", owner, repo, username, permission, token))

    async def delete_repo(self, org, name, *, token):
        self.calls.append(("delete", org, name, token))

    async def star_repo(self, org, name, *, token):
        self.calls.append(("star", org, name, token))


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    monkeypatch.setattr(skills, "_skill_presets", lambda: ["featured"])
    monkeypatch.setattr(skills, "is_reserved_org", lambda org: org == "featured")

    async def _sync(access, **kw):
        pass

    monkeypatch.setattr(skills, "_sync_skill_to_branch", _sync)
    _owners.clear()

    async def _record(session, repo_id, org, name, user_id, origin):
        _owners.append((repo_id, org, name, user_id, origin))

    monkeypatch.setattr(skills.skill_owners, "record", _record)


def _access(client, tenant: Tenant) -> SkillsAccess:
    return SkillsAccess(client, "USERPAT", SimpleNamespace(id="u1"), "alice", False, tenant)


async def test_org_user_creates_in_company_org_as_private_with_admin_collaborator():
    c = _Client({"org-o28"})
    upload = SimpleNamespace(read=_aread)
    resp = await skills.create_skill("demo", None, "", upload, _access(c, Tenant(pool_id="p1", org_id="o28")))
    assert resp.id == "org-o28/demo"
    ops = [x[0] for x in c.calls]
    assert ops == ["get_org", "create_in_org", "collab", "star"]
    assert c.calls[1] == ("create_in_org", "org-o28", "skill--demo", "ADMIN", True)  # admin token、私有
    assert c.calls[2] == ("collab", "org-o28", "skill--demo", "alice", "admin", "ADMIN")
    assert c.calls[3][-1] == "USERPAT"  # star 按人
    assert _owners == [(42, "org-o28", "demo", "u1", "org")]  # bh 自己记 owner，带仓库 id


async def test_org_param_naming_own_company_or_personal_still_lands_in_company():
    for org_param in ("org-o28", "alice", "ALICE"):
        c = _Client({"org-o28"})
        resp = await skills.create_skill("demo", None, org_param, SimpleNamespace(read=_aread), _access(c, Tenant(org_id="o28")))
        assert resp.id == "org-o28/demo", org_param


async def test_individual_user_keeps_personal_namespace():
    c = _Client({"org-o28"})
    resp = await skills.create_skill("demo", None, "", SimpleNamespace(read=_aread), _access(c, Tenant(pool_id="p1", org_id="")))
    assert resp.id == "alice/demo"
    assert [x[0] for x in c.calls] == ["create_user", "star"]  # 没去查公司 org
    assert _owners == []  # 个人空间不登记：仓库在谁名下就是谁的


async def test_falls_back_to_personal_when_company_org_missing_or_no_admin_token(monkeypatch):
    c = _Client(set())  # bo 还没投影出来
    resp = await skills.create_skill("demo", None, "", SimpleNamespace(read=_aread), _access(c, Tenant(org_id="o28")))
    assert resp.id == "alice/demo"

    monkeypatch.setattr(settings, "gitea_admin_token", "")
    c2 = _Client({"org-o28"})
    resp = await skills.create_skill("demo", None, "", SimpleNamespace(read=_aread), _access(c2, Tenant(org_id="o28")))
    assert resp.id == "alice/demo"
    assert "get_org" not in [x[0] for x in c2.calls]


async def test_explicit_other_org_keeps_old_path():
    c = _Client({"org-o28"})
    with pytest.raises(HTTPException) as exc:
        await skills.create_skill("demo", None, "featured", SimpleNamespace(read=_aread), _access(c, Tenant(org_id="o28")))
    assert exc.value.status_code == 403  # 普通用户不能往精选建，和以前一样


async def test_collaborator_failure_rolls_back_repo():
    c = _Client({"org-o28"})
    c.fail_collab = True
    with pytest.raises(HTTPException) as exc:
        await skills.create_skill("demo", None, "", SimpleNamespace(read=_aread), _access(c, Tenant(org_id="o28")))
    assert exc.value.status_code == 500
    assert ("delete", "org-o28", "skill--demo", "ADMIN") in c.calls  # 不留孤儿仓库；用 admin token 删
    assert not any(x[0] == "star" for x in c.calls)


async def test_company_org_name_is_matched_case_insensitively():
    c = _Client({"org-o28"})
    resp = await skills.create_skill("demo", None, "ORG-O28", SimpleNamespace(read=_aread), _access(c, Tenant(org_id="o28")))
    assert resp.id == "org-o28/demo"
    assert c.calls[1] == ("create_in_org", "org-o28", "skill--demo", "ADMIN", True)  # 走的是私有公司路径


def test_creator_is_owner_of_company_org_skill():
    from blade_hub.gitea.models import GiteaPermissions, GiteaRepo
    from blade_hub.gitea.service import repo_to_summary

    def repo(owner: str, *, admin: bool, push: bool = False) -> GiteaRepo:
        return GiteaRepo(id=1, name="skill--demo", full_name=f"{owner}/skill--demo",
                         owner={"id": 1, "login": owner}, permissions=GiteaPermissions(admin=admin, push=push))

    # 公司 org 里的仓库：admin 协作者 = 创建者 = owner；只有 push（可写者）不是
    assert repo_to_summary(repo("org-o28", admin=True), topics=[], gitea_username="alice", starred_repo_ids=set()).is_owner is True
    assert repo_to_summary(repo("org-o28", admin=False, push=True), topics=[], gitea_username="alice", starred_repo_ids=set()).is_owner is False
    # 个人空间照旧按名字
    assert repo_to_summary(repo("alice", admin=False), topics=[], gitea_username="alice", starred_repo_ids=set()).is_owner is True
    # 精选 org 里 admin token 会把 admin 报成 true，但它不是公司 org，不算 owner
    assert repo_to_summary(repo("featured", admin=True), topics=[], gitea_username="alice", starred_repo_ids=set()).is_owner is False
    # 匿名：None
    assert repo_to_summary(repo("org-o28", admin=True), topics=[], gitea_username=None, starred_repo_ids=None).is_owner is None


async def test_listing_includes_company_org_repos_visible_to_me():
    from blade_hub.gitea.access import fetch_repos_for_listing
    from blade_hub.gitea.errors import GiteaNotFound

    class Lister:
        def __init__(self, company_exists=True):
            self.company_exists = company_exists
            self.orgs_listed: list[str] = []

        async def list_repos_in_org(self, org, *, token, page, limit):
            self.orgs_listed.append(org)
            if org.startswith("org-") and not self.company_exists:
                raise GiteaNotFound(404, "nope")
            # 固定 id：hash(str) 每个进程随机，偶尔 %1000 == 1 会和 skill--mine 撞 id 被去重
            return [SimpleNamespace(id=100 + len(self.orgs_listed), name="skill--x")] if page == 1 else []

        async def list_my_repos(self, *, token, page, limit):
            return [SimpleNamespace(id=1, name="skill--mine")] if page == 1 else []

    lst = Lister()
    repos = await fetch_repos_for_listing(_access(lst, Tenant(org_id="o28")), org=None, preset_orgs=["featured"])
    assert lst.orgs_listed == ["featured", "org-o28"]
    assert {r.name for r in repos} == {"skill--x", "skill--mine"}

    # 个人用户：不去查公司 org
    lst2 = Lister()
    await fetch_repos_for_listing(_access(lst2, Tenant(org_id="")), org=None, preset_orgs=["featured"])
    assert lst2.orgs_listed == ["featured"]

    # 公司 org 还没投影：跳过不报错
    lst3 = Lister(company_exists=False)
    repos = await fetch_repos_for_listing(_access(lst3, Tenant(org_id="o28")), org=None, preset_orgs=["featured"])
    assert {r.name for r in repos} == {"skill--x", "skill--mine"}


async def test_owner_record_failure_does_not_fail_the_create(monkeypatch):
    async def _boom(*a, **kw):
        raise RuntimeError("db down")

    rolled: list[int] = []

    async def _rollback():
        rolled.append(1)

    monkeypatch.setattr(skills.skill_owners, "record", _boom)
    c = _Client({"org-o28"})
    resp = await skills.create_skill(
        "demo", None, "", SimpleNamespace(read=_aread), _access(c, Tenant(org_id="o28")),
        SimpleNamespace(rollback=_rollback),
    )
    assert resp.id == "org-o28/demo" and rolled  # 登记失败回滚了（假会话连审计也写不进去，还会再回滚一次）
    assert "delete" not in [x[0] for x in c.calls]  # 仓库是好的，不回滚

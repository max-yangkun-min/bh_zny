"""P2：skill owner 由 bh 自己记（issue #293）。真表读写 + is_owner 判定。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from blade_hub import skill_owners
from blade_hub.gitea import service as gitea_service
from blade_hub.routers import skills
from blade_hub.gitea.access import Tenant
from blade_hub.skill_acl_models import CompanyPresetPolicy, SkillOwner, SkillScope
from blade_hub.skill_share_models import SkillShare


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[SkillOwner.__table__, SkillShare.__table__, SkillScope.__table__, CompanyPresetPolicy.__table__])
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()


def _repo(owner: str, rid: int = 1, admin: bool = False):
    return SimpleNamespace(id=rid, owner_login=owner, name="skill--demo", permissions=SimpleNamespace(admin=admin))


class _Broken:
    rolled = False

    async def exec(self, stmt):
        raise RuntimeError("db down")

    async def rollback(self):
        self.rolled = True


async def test_record_and_forget_are_case_insensitive(session):
    await skill_owners.record(session, 1, "Org-O28", "Demo", "u1", "org")
    assert await skill_owners.mine(session, [1, 2], "u1") == {1: True}
    assert await skill_owners.mine(session, [1], "u2") == {1: False}
    assert await skill_owners.mine(session, [], "u1") == {}

    await skill_owners.forget(session, 1)
    assert await skill_owners.mine(session, [1], "u1") == {}
    await skill_owners.forget(session, 1)  # 没有也不报错


async def test_same_name_recreate_never_inherits_the_old_owner(session):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    # 仓库在 bh 之外被删了重建：同名、新 id，旧行还在——按 id 对不上，新仓库不算 u1 的
    assert await skill_owners.mine(session, [2], "u1") == {}
    # 经 bh 重建：旧行原地改成新仓库的（不撞唯一约束）
    await skill_owners.record(session, 2, "org-o28", "demo", "u2", "org")
    assert await skill_owners.mine(session, [1, 2], "u2") == {2: True}
    assert await skill_owners.mine(session, [1, 2], "u1") == {2: False}



async def _passthrough(detail, access, org=None):
    return detail

def test_is_owner_trusts_the_table_over_the_admin_bit():
    # 登记过：以表为准。管理员代行拿到 admin 位不算 owner；owner 被降成 write 仍是 owner
    assert gitea_service._is_owner(_repo("org-o28", 1, admin=True), "alice", {1: False}) is False
    assert gitea_service._is_owner(_repo("Org-O28", 1, admin=False), "alice", {1: True}) is True
    # 没登记（表上线前建的 / bh 之外建的）：退回 admin 协作者位
    assert gitea_service._is_owner(_repo("org-o28", 9, admin=True), "alice", {1: False}) is True
    assert gitea_service._is_owner(_repo("org-o28", 9, admin=False), "alice", {1: True}) is False
    assert gitea_service._is_owner(_repo("org-o28", 1, admin=True), "alice", None) is True
    # 个人空间、别人的空间、匿名：不看表
    assert gitea_service._is_owner(_repo("alice", 1), "alice", {1: False}) is True
    assert gitea_service._is_owner(_repo("bob", 1, admin=True), "alice", {1: True}) is False
    assert gitea_service._is_owner(_repo("org-o28", 1), None, {1: True}) is None


async def test_owners_for_looks_up_by_repo_not_by_the_callers_company(session):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    repos = [_repo("org-o28", 1), _repo("alice", 5), _repo("pool-p1", 6)]
    # 调用者有没有 org_id 无关：管理员看别家公司的 skill 也以表为准
    assert await skills.owners_for(session, repos, "admin-uid") == {1: False}
    assert await skills.owners_for(session, repos, "u1") == {1: True}
    assert await skills.owners_for(session, repos, None) == {}  # 匿名

    # 没有公司 org 的仓库就不查库；查库失败退回兜底
    b = _Broken()
    assert await skills.owners_for(b, [_repo("alice", 5)], "u1") == {} and not b.rolled
    assert await skills.owners_for(b, repos, "u1") == {} and b.rolled


async def test_delete_clears_the_record_and_survives_a_db_failure(session, monkeypatch):
    monkeypatch.setattr(gitea_service, "preset_skill_rank", lambda: {})
    monkeypatch.setattr(skills, "_elevate_for_preset", AsyncMock(side_effect=lambda access, org: access))
    deleted: list[tuple] = []

    class Client:
        async def get_repo(self, org, name, *, token):
            # 清理按仓库 id 走，和仓库在谁名下无关；这里用个人名下的，不牵扯公司 skill 的 owner 判定
            return SimpleNamespace(id=1, owner_login=org, name=name)

        async def delete_repo(self, org, name, *, token):
            deleted.append((org, name))

    access = SimpleNamespace(tenant=Tenant(), client=Client(), token="PAT", user=SimpleNamespace(id="u1"))
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    await skills.delete_skill("Alice", "demo", access, session)
    assert deleted == [("Alice", "skill--demo")]
    assert await skill_owners.mine(session, [1], "u1") == {}

    # 清登记失败：仓库已经删了，接口不能报 500
    real_exec = session.exec
    calls = {"n": 0}

    async def flaky(stmt):
        calls["n"] += 1
        if calls["n"] >= 2:  # 第 1 次是清点对点分享，之后是清 owner、清分享范围
            raise RuntimeError("db down")
        return await real_exec(stmt)

    monkeypatch.setattr(session, "exec", flaky)
    await skills.delete_skill("alice", "demo", access, session)
    assert len(deleted) == 2


async def test_version_detail_route_passes_owners(session, monkeypatch):
    # 回归：这条路由曾漏声明 session 依赖，每次请求都 NameError → 500
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    view = SimpleNamespace(repo=_repo("org-o28", 1, admin=False), skill_md_text="x")
    seen: dict = {}

    async def _fetch(client, **kw):
        return view

    def _detail(v, **kw):
        seen.update(kw)
        return "detail"

    async def _none(access):
        return None

    async def _presets(access):
        return []

    monkeypatch.setattr(gitea_service, "fetch_skill_view", _fetch)
    monkeypatch.setattr(gitea_service, "view_to_detail", _detail)
    monkeypatch.setattr(skills, "_maybe_starred_ids", _none)
    monkeypatch.setattr(skills, "_skill_presets_for", _presets)
    monkeypatch.setattr(skills, "_enforce_anonymous_org_allowlist", lambda org, access: None)
    monkeypatch.setattr(skills, "_mark_admin_manageable", _passthrough)

    async def _same(d, session, org, name):
        return d

    monkeypatch.setattr(skills, "_limit_legacy_share", _same)
    monkeypatch.setattr(skills, "_limit_scope_panel", _passthrough)

    access = SimpleNamespace(tenant=Tenant(), client=None, token="PAT", gitea_username="alice", user=SimpleNamespace(id="u1"))
    assert await skills.get_skill_version("org-o28", "demo", "v1", access, session) == "detail"
    assert seen["owners"] == {1: True}


async def test_org_admin_opens_a_company_skill_nobody_shared_with_him(session, monkeypatch):
    """他自己的 PAT 读不到就换 admin token 再读（代行转让 / 删除的按钮在详情页上），
    但 admin token 对谁都是 admin——得按只读呈现，别把管理员当成 owner。普通员工照旧 404。"""
    from fastapi import HTTPException

    from blade_hub.gitea.access import Tenant
    from blade_hub.config import settings
    from blade_hub.gitea.models import GiteaOrg, GiteaRepo

    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    repo = GiteaRepo(id=1, name="skill--demo", full_name="org-o28/skill--demo", owner=GiteaOrg(id=7, username="org-o28"),
                     permissions={"admin": True, "push": True, "pull": True})
    view = gitea_service.SkillView(repo=repo, topics=[], latest_release=None, skill_md_text="x", skill_md_ref="main",
                                   has_tools_file=False)
    seen: dict = {}

    async def _fetch(client, *, token, owner, name, version=None):
        return None if token == "PAT" else view

    from blade_hub.models import SkillDetail

    detail = SkillDetail(id="org-o28/demo", name="demo", display_name="demo", description="", content="", is_installed=False)

    def _detail(v, **kw):
        seen["perms"] = v.repo.permissions
        seen.update(kw)
        return detail

    async def _none(access):
        return None

    async def _presets(access):
        return []

    async def _same(d, session, org, name):
        return d

    monkeypatch.setattr(gitea_service, "fetch_skill_view", _fetch)
    monkeypatch.setattr(gitea_service, "view_to_detail", _detail)
    monkeypatch.setattr(skills, "_maybe_starred_ids", _none)
    monkeypatch.setattr(skills, "_skill_presets_for", _presets)
    monkeypatch.setattr(skills, "_enforce_anonymous_org_allowlist", lambda org, access: None)
    monkeypatch.setattr(skills, "_mark_admin_manageable", _passthrough)
    monkeypatch.setattr(skills, "_limit_legacy_share", _same)
    monkeypatch.setattr(skills, "_limit_scope_panel", _passthrough)

    def _who(org_id="o28", org_admin=True):
        return SimpleNamespace(client=SimpleNamespace(get_file=AsyncMock(return_value=None)), token="PAT", gitea_username="carol", user=SimpleNamespace(id="u3"),
                               tenant=Tenant(pool_id="p1", org_id=org_id, is_org_admin=org_admin))

    got = await skills.get_skill("org-o28", "demo", False, _who(), session)
    assert got.admin_view is True and got is not detail
    assert (seen["perms"].admin, seen["perms"].push, seen["perms"].pull) == (False, False, True)
    assert seen["owners"] == {1: False}
    for who in (_who(org_admin=False), _who(org_id="o15")):  # 普通员工、别家公司的管理员
        with pytest.raises(HTTPException) as exc:
            await skills.get_skill("org-o28", "demo", False, who, session)
        assert exc.value.status_code == 404

    # 令牌还说他是管理员、bo 已经不这么说了（授权被撤、令牌还没过期）：不提权
    from blade_hub import skill_authz
    from blade_hub.auth.bo_directory import Memberships

    from blade_hub.auth.bo_directory import Assignment

    now = {}

    async def _bo(sub, force=False, **_):
        return Memberships(sub=sub, pool_id="p1", user_type="org", status="active", teams=(), **now)

    monkeypatch.setattr(skill_authz.bo_directory, "directory_enabled", lambda: True)
    monkeypatch.setattr(skill_authz.bo_directory, "get_memberships_checked", _bo)
    monkeypatch.setattr(skill_authz, "get_user_db", lambda: SimpleNamespace(get_provider_sub=lambda uid: f"sub-{uid}"))
    admin_of_o28 = (Assignment(role="org_admin", scope_type="org", scope_id="o28"),)
    for now_ in (
        {"org_id": "o28", "assignments": ()},  # 授权被撤
        {"org_id": "o15", "assignments": admin_of_o28},  # 人调去别家公司了，旧授权还挂着
    ):
        now.clear()
        now.update(now_)
        with pytest.raises(HTTPException) as exc:
            await skills.get_skill("org-o28", "demo", False, _who(), session)
        assert exc.value.status_code == 404
    now.update({"org_id": "o28", "assignments": admin_of_o28})  # bo 确认：还是这家公司的管理员
    assert (await skills.get_skill("org-o28", "demo", False, _who(), session)).admin_view is True


async def test_subresources_read_with_the_same_fallback(monkeypatch):
    """版本 / 文件 / 下载和详情走同一条回退：PAT 读不到 → 组织管理员换 admin token，别人 404。"""
    from fastapi import HTTPException

    from blade_hub.config import settings
    from blade_hub.gitea.access import Tenant

    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    repo = _repo("org-o28")

    async def _resolve(client, org, name, *, token):
        return repo if token == "ADMIN" else None

    monkeypatch.setattr(gitea_service, "resolve_owner_name", _resolve)

    def _who(org_admin):
        return SimpleNamespace(client=None, token="PAT", user=SimpleNamespace(id="u3"),
                               tenant=Tenant(pool_id="p1", org_id="o28", is_org_admin=org_admin))

    assert await skills._resolve_readable(_who(True), "org-o28", "demo") == (repo, "ADMIN")
    with pytest.raises(HTTPException) as exc:
        await skills._resolve_readable(_who(False), "org-o28", "demo")
    assert exc.value.status_code == 404
    # Gitea 按旧路径重定向到搬去别家公司的仓库：路径对不上就不给读
    repo.owner_login = "org-o15"
    with pytest.raises(HTTPException) as exc:
        await skills._resolve_readable(_who(True), "org-o28", "demo")
    assert exc.value.status_code == 404

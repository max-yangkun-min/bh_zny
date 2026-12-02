"""skill 权限动作的审计（设计稿 §11 skill_audit）。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from blade_hub import database, skill_audit, skill_authz, skill_owners
from blade_hub.auth.bo_directory import Assignment, Memberships
from blade_hub.config import settings
from blade_hub.gitea.access import SkillsAccess, Tenant
from blade_hub.gitea.errors import GiteaError
from blade_hub.routers import skill_sharing as api
from blade_hub.routers import skills as skills_api
from blade_hub.skill_acl_models import SkillAudit, SkillOwner, SkillScope
from blade_hub.skill_share_models import SkillShare

TEAM = "3f2a9c1e-7b44-4d10-9a6e-0c5d8e2b1f77"


@pytest.fixture
async def session(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[
            SkillAudit.__table__, SkillOwner.__table__, SkillScope.__table__, SkillShare.__table__,
        ])
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(database, "async_session_factory", factory)
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    monkeypatch.setattr(skill_authz, "get_user_db", lambda: SimpleNamespace(get_provider_sub=lambda uid: f"sub-{uid}"))
    monkeypatch.setattr(skill_authz.bo_directory, "directory_enabled", lambda: True)

    async def _checked(sub, *, force=False, **_):
        return _dir[sub]

    monkeypatch.setattr(skill_authz.bo_directory, "get_memberships_checked", _checked)
    _dir.clear()
    _dir["sub-u1"] = _member()
    _dir["sub-u2"] = _member()
    async with factory() as s:
        yield s
    await engine.dispose()


_dir: dict[str, Memberships] = {}


def _member(org_id="o28", admin_of=None):
    assignments = (Assignment(role="org_admin", scope_type="org", scope_id=admin_of),) if admin_of else ()
    return Memberships(sub="s", pool_id="p1", org_id=org_id, user_type="org", status="active", teams=(), assignments=assignments)


class _Client:
    def __init__(self):
        self.fail_add = False

    async def get_repo(self, org, name, *, token):
        return SimpleNamespace(id=1, owner_login=org, name=name, permissions=SimpleNamespace(admin=False))

    async def get_org(self, name, *, token):
        return SimpleNamespace(username=name, full_name="28所")

    async def find_team_id(self, org, name, *, token):
        return 9

    async def add_team_repo(self, team_id, org, repo, *, token):
        if self.fail_add:
            raise GiteaError(500, "boom")

    async def remove_team_repo(self, team_id, org, repo, *, token):
        pass

    async def delete_repo(self, org, name, *, token):
        pass


def _access(uid="u1", org_id="o28", org_admin=False):
    return SkillsAccess(_Client(), "PAT", SimpleNamespace(id=uid), "alice", False,
                        Tenant(pool_id="p1", org_id=org_id, is_org_admin=org_admin))


async def _rows(session):
    rows = (await session.exec(select(SkillAudit).order_by(SkillAudit.id))).all()
    return [(r.action, r.result, r.actor_user_id, r.on_behalf, json.loads(r.detail) if r.detail else {}) for r in rows]


async def test_sharing_leaves_a_trail_including_refusals_and_failures(session):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    org = api.ScopeRequest(scope_type="org", scope_id="O28", permission="read")

    await api.grant_scope("org-o28", "demo", org, _access(), session)
    await api.revoke_scope("org-o28", "demo", "org", "o28", _access(), session)
    with pytest.raises(HTTPException):  # 不是 owner
        await api.grant_scope("org-o28", "demo", org, _access(uid="u2"), session)
    with pytest.raises(HTTPException):  # 不在那个 Team
        await api.grant_scope("org-o28", "demo", api.ScopeRequest(scope_type="team", scope_id=TEAM), _access(), session)
    broken = _access()
    broken.client.fail_add = True
    with pytest.raises(HTTPException):  # Gitea 出错
        await api.grant_scope("org-o28", "demo", org, broken, session)

    rows = await _rows(session)
    assert [(a, r, who) for a, r, who, _, _ in rows] == [
        ("skill.scope.grant", "ok", "u1"),
        ("skill.scope.revoke", "ok", "u1"),
        ("skill.scope.grant", "denied", "u2"),
        ("skill.scope.grant", "denied", "u1"),
        ("skill.scope.grant", "failed", "u1"),
    ]
    assert rows[0][4] == {"scope_type": "org", "scope_id": "o28", "permission": "read"}  # 记规范化后的
    assert rows[2][4]["reason"] == "not_owner" and rows[3][4]["reason"] == "not_in_team"
    assert "boom" in rows[4][4]["error"]
    stored = (await session.exec(select(SkillAudit))).first()
    assert (stored.skill_org, stored.skill_name, stored.repo_id) == ("org-o28", "demo", 1)

    # 只读的列表被拒也留痕，成功的读不记（太多）
    with pytest.raises(HTTPException):
        await api.list_scopes("org-o28", "demo", _access(uid="u2"), session)
    await api.list_scopes("org-o28", "demo", _access(), session)
    assert [(a, r) for a, r, *_ in await _rows(session)][5:] == [("skill.scope.list", "denied")]


async def test_org_admin_deletes_a_skill_nobody_shared_with_him(session, monkeypatch):
    """删除先拿他自己的 PAT 读仓库：没分享给组织管理员的读不到，换 admin token 再读；普通员工照旧 404。"""
    monkeypatch.setattr(skills_api, "_elevate_for_preset", AsyncMock(side_effect=lambda access, org: access))
    monkeypatch.setattr(skills_api.gitea_service, "preset_skill_rank", lambda: {})
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")

    class _Unshared(_Client):
        async def get_repo(self, org, name, *, token):
            return None if token == "PAT" else await super().get_repo(org, name, token=token)

    def _who(uid, org_admin):
        return SkillsAccess(_Unshared(), "PAT", SimpleNamespace(id=uid), "alice", False,
                            Tenant(pool_id="p1", org_id="o28", is_org_admin=org_admin))

    with pytest.raises(HTTPException) as exc:
        await skills_api.delete_skill("org-o28", "demo", _who("u3", False), session)
    assert exc.value.status_code == 404
    _dir["sub-u2"] = _member(admin_of="o28")
    await skills_api.delete_skill("org-o28", "demo", _who("u2", True), session)
    assert [(a, r, who, behalf) for a, r, who, behalf, _ in await _rows(session)] == [("skill.delete", "ok", "u2", True)]


async def test_delete_records_who_acted_on_whose_skill(session, monkeypatch):
    monkeypatch.setattr(skills_api, "_elevate_for_preset", AsyncMock(side_effect=lambda access, org: access))
    monkeypatch.setattr(skills_api.gitea_service, "preset_skill_rank", lambda: {})
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")

    with pytest.raises(HTTPException):  # 别家公司的人
        await skills_api.delete_skill("org-o28", "demo", _access(uid="u2", org_id="o15"), session)
    _dir["sub-u2"] = _member(admin_of="o28")
    await skills_api.delete_skill("org-o28", "demo", _access(uid="u2", org_admin=True), session)

    rows = await _rows(session)
    assert [(a, r, who, behalf) for a, r, who, behalf, _ in rows] == [
        ("skill.delete", "denied", "u2", False),
        ("skill.delete", "ok", "u2", True),  # 组织管理员代行
    ]
    assert rows[0][4]["reason"] == "not_in_company" and rows[1][4]["owner"] == "u1"

    # Gitea 那边删失败（admin token 被拒）：也留一行，超时之类的情况下仓库可能已经没了，这行是唯一的记录
    class Refused(_Client):
        async def delete_repo(self, org, name, *, token):
            raise GiteaError(403, "nope")

    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")  # 上面删成功时把登记清了
    access = SkillsAccess(Refused(), "PAT", SimpleNamespace(id="u2"), "alice", False,
                          Tenant(pool_id="p1", org_id="o28", is_org_admin=True))
    with pytest.raises(HTTPException):
        await skills_api.delete_skill("org-o28", "demo", access, session)
    a, r, who, behalf, detail = (await _rows(session))[-1]
    assert (a, r, who, behalf, detail["owner"]) == ("skill.delete", "failed", "u2", True, "u1") and detail["error"]

    # bo 说这个账号已停用：在判 owner 之前就被拒，也要留痕——这正是最该查的那种
    _dir["sub-u1"] = Memberships(sub="s", pool_id="p1", org_id="o28", user_type="org", status="disabled", teams=(), assignments=())
    with pytest.raises(HTTPException) as exc:
        await skills_api.delete_skill("org-o28", "demo", _access(uid="u1"), session)
    assert exc.value.status_code == 403
    a, r, who, _, detail = (await _rows(session))[-1]
    assert (a, r, who, detail["reason"]) == ("skill.delete", "denied", "u1", "identity")


async def test_audit_failure_never_breaks_the_action(session, monkeypatch):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")

    class Broken:
        def add(self, row):
            raise RuntimeError("db down")

        async def rollback(self):
            raise RuntimeError("still down")

    await skill_audit.record("skill.create", session=Broken(), actor="u1", org="org-o28", skill_name="demo")
    # 用的是请求自己的会话：审计写不进去（表被删了），分享照样成功
    async with session.bind.begin() as conn:
        await conn.run_sync(SkillAudit.__table__.drop)
    await api.grant_scope(
        "org-o28", "demo", api.ScopeRequest(scope_type="org", scope_id="o28"), _access(), session
    )


async def test_sharing_without_an_admin_token_is_recorded_as_a_failure(session, monkeypatch):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    monkeypatch.setattr(settings, "gitea_admin_token", "")
    body = api.ScopeRequest(scope_type="org", scope_id="o28", permission="read")
    with pytest.raises(HTTPException) as exc:
        await api.grant_scope("org-o28", "demo", body, _access(), session)
    assert exc.value.status_code == 503
    with pytest.raises(HTTPException):
        await api.revoke_scope("org-o28", "demo", "org", "o28", _access(), session)
    assert [(a, r) for a, r, *_ in await _rows(session)] == [("skill.scope.grant", "failed"), ("skill.scope.revoke", "failed")]


async def test_company_create_that_fails_midway_is_recorded(session):
    with pytest.raises(HTTPException):
        async with skills_api._audit_create_failure(session, "u1", "org-o28", "demo"):
            raise HTTPException(status_code=409, detail="该空间已有同名 skill：demo")
    async with skills_api._audit_create_failure(session, "u1", "org-o28", "demo"):
        pass  # 成功的不在这里记（成功的那行在登记 owner 之后写）
    assert [(a, r, d.get("error")) for a, r, _, _, d in await _rows(session)] == [
        ("skill.create", "failed", "该空间已有同名 skill：demo"),
    ]


async def test_personal_skill_deletion_is_recorded_too(session, monkeypatch):
    monkeypatch.setattr(skills_api, "_elevate_for_preset", AsyncMock(side_effect=lambda access, org: access))
    monkeypatch.setattr(skills_api.gitea_service, "preset_skill_rank", lambda: {})
    await skills_api.delete_skill("alice", "demo", _access(), session)

    class Refused(_Client):
        async def delete_repo(self, org, name, *, token):
            raise GiteaError(403, "nope")

    with pytest.raises(HTTPException):
        await skills_api.delete_skill("alice", "demo", SkillsAccess(
            Refused(), "PAT", SimpleNamespace(id="u1"), "alice", False, Tenant(pool_id="p1", org_id="o28")), session)
    assert [(a, r, who) for a, r, who, *_ in await _rows(session)] == [
        ("skill.delete", "ok", "u1"), ("skill.delete", "failed", "u1"),
    ]


async def test_scope_failure_that_poisons_the_transaction_is_still_recorded(session, monkeypatch):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")

    async def _poison(sess, *a, **kw):
        sess.add(SkillScope(repo_id=1))  # 缺必填列：commit 失败，事务坏掉
        await sess.commit()

    monkeypatch.setattr(api.skill_scopes, "grant", _poison)
    with pytest.raises(HTTPException):
        await api.grant_scope("org-o28", "demo", api.ScopeRequest(scope_type="org", scope_id="o28"), _access(), session)
    assert [(a, r) for a, r, *_ in await _rows(session)] == [("skill.scope.grant", "failed")]


async def test_blocked_deletion_of_a_seeded_preset_is_recorded(session, monkeypatch):
    monkeypatch.setattr(skills_api, "_elevate_for_preset", AsyncMock(side_effect=lambda access, org: access))
    monkeypatch.setattr(skills_api.gitea_service, "preset_skill_rank", lambda: {("featured", "skill--demo"): 0})
    with pytest.raises(HTTPException) as exc:
        await skills_api.delete_skill("featured", "demo", _access(), session)
    assert exc.value.status_code == 409
    assert [(a, r, d["reason"]) for a, r, _, _, d in await _rows(session)] == [("skill.delete", "denied", "seeded_preset")]


async def test_org_admin_reads_the_companys_trail_newest_first(session, monkeypatch):
    looked: list[list[str]] = []

    def _names(ids):
        looked.append(sorted(set(ids)))
        return {"u1": "alice"}

    monkeypatch.setattr(api, "get_user_db", lambda: SimpleNamespace(usernames_by_ids=_names))
    for i in range(3):
        await skill_audit.record("skill.scope.grant", session=session, actor="u1", org="Org-O28", skill_name=f"s{i}", scope_id="o28")
    await skill_audit.record("skill.delete", session=session, actor="gone", org="org-o28", skill_name="s0", result="denied")
    await skill_audit.record("skill.delete", session=session, actor="u1", org="org-o15", skill_name="x")  # 别家公司的

    _dir["sub-u2"] = _member(admin_of="o28")
    admin = _access(uid="u2", org_admin=True)
    page = await api.list_audit(None, None, 3, admin, session)
    assert [(e.skill_name, e.actor, e.result) for e in page.entries] == [("s0", "gone", "denied"), ("s2", "alice", "ok"), ("s1", "alice", "ok")]
    assert page.entries[1].detail == {"scope_id": "o28"} and page.next_before == page.entries[-1].id
    assert looked == [["gone", "u1"]]  # 一页一次查询，不逐行回捞
    rest = await api.list_audit(None, page.next_before, 3, admin, session)
    assert [e.skill_name for e in rest.entries] == ["s0"] and rest.next_before is None
    only = await api.list_audit("S0", None, 50, admin, session)
    assert [e.action for e in only.entries] == ["skill.delete", "skill.scope.grant"]

    # 不是组织管理员 / 令牌说是但 bo 说管的是别家 / 个人用户
    for a in (_access(uid="u1"), _access(uid="u1", org_admin=True), _access(uid="u2", org_id="")):
        with pytest.raises(HTTPException) as exc:
            await api.list_audit(None, None, 50, a, session)
        assert exc.value.status_code == 403
    _dir["sub-u2"] = _member(org_id="o15", admin_of="o15")  # 已经调去别家公司
    with pytest.raises(HTTPException):
        await api.list_audit(None, None, 50, admin, session)


async def test_audit_read_needs_login_but_not_a_gitea_pat(monkeypatch):
    from blade_hub.gitea import access as access_mod

    async def _user(request):
        return request.state.user

    monkeypatch.setattr(access_mod, "_resolve_current_user", _user)
    monkeypatch.setattr(access_mod, "get_gitea_client", lambda: None)
    claims = SimpleNamespace(pool_id="p1", org_id="o28", roles=["org_admin"], is_admin=False)
    req = SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(id="u7"), blade_auth_claims=claims))
    a = await access_mod.require_login(req)  # 没有 PAT 也拿得到租户信息，不会退成匿名
    assert a.user.id == "u7" and a.tenant.org_id == "o28" and a.token == ""
    req.state.user = None
    with pytest.raises(HTTPException) as exc:
        await access_mod.require_login(req)
    assert exc.value.status_code == 401


async def test_sqlite_upgrade_swaps_the_audit_index(tmp_path, monkeypatch):
    import sqlite3

    db_file = tmp_path / "old.db"
    con = sqlite3.connect(db_file)  # 老库：表已经在了，带的是旧索引
    con.execute("CREATE TABLE skill_audit (id INTEGER PRIMARY KEY, at TEXT, actor_user_id TEXT, action TEXT, result TEXT, "
                "on_behalf BOOLEAN NOT NULL DEFAULT 0, repo_id BIGINT, skill_org TEXT, skill_name TEXT, detail TEXT NOT NULL DEFAULT '')")
    con.execute("CREATE INDEX idx_skill_audit_org_at ON skill_audit (skill_org, at)")
    con.commit()
    con.close()
    database.configure_database(db_file)
    try:
        await database.init_db()
        await database.init_db()  # 再跑一遍也没事
    finally:
        await database.engine.dispose()
    con = sqlite3.connect(db_file)
    names = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='skill_audit'")}
    con.close()
    assert "idx_skill_audit_org_id" in names and "idx_skill_audit_org_at" not in names


async def test_audit_shows_team_name_when_bo_knows_it(session, monkeypatch):
    """分享到 Team 的记录带上 Team 名；bo 不认识的 Team 只留 id。"""
    monkeypatch.setattr(api, "get_user_db", lambda: SimpleNamespace(usernames_by_ids=lambda ids: {}))
    asked: list[str] = []

    async def _teams(ids):
        asked.extend(ids)
        return {"t-1": "验证小组"}

    monkeypatch.setattr(api.bo_directory, "team_names", _teams)
    await skill_audit.record("skill.scope.grant", session=session, actor="u1", org="org-o28", skill_name="a",
                             scope_type="team", scope_id="T-1")
    await skill_audit.record("skill.scope.grant", session=session, actor="u1", org="org-o28", skill_name="b",
                             scope_type="team", scope_id="t-gone")
    _dir["sub-u2"] = _member(admin_of="o28")
    page = await api.list_audit(None, None, 50, _access(uid="u2", org_admin=True), session)
    got = {e.skill_name: e.detail.get("scope_name") for e in page.entries}
    assert got == {"a": "验证小组", "b": None} and sorted(asked) == ["T-1", "t-gone"]  # 只查这一页出现的

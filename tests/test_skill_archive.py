"""删除进归档区、恢复、到期真删；清读不到的 star；#330 的三处收尾。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from blade_hub import database, skill_archive as arc, skill_authz, skill_lifecycle as lc, skill_owners, skill_stats, star_cleanup
from blade_hub.auth.bo_directory import Assignment, Memberships
from blade_hub.config import settings
from blade_hub.gitea.access import SkillsAccess, Tenant
from blade_hub.gitea.errors import GiteaError, GiteaNotFound
from blade_hub.gitea.models import GiteaRepo
from blade_hub.routers import skill_archive as arc_api
from blade_hub.routers import skill_sharing as sharing_api
from blade_hub.routers import skills as skills_api
from blade_hub.skill_acl_models import (
    CompanyPreset, CompanyPresetPolicy, PoolFeaturedItem, SkillAlias, SkillArchive, SkillAudit, SkillDeparture, SkillOwner, SkillScope,
)
from blade_hub.skill_share_models import SkillShare
from blade_hub.skill_stats_models import SkillCallDaily, SkillUserRecent

CO = "org-o28"
TEAM = "3f2a9c1e-7b44-4d10-9a6e-0c5d8e2b1f77"


def _repo(rid, owner, name, *, admin=False, stars=0):
    return GiteaRepo.model_validate({
        "id": rid, "name": name, "full_name": f"{owner}/{name}", "private": True, "stars_count": stars,
        "owner": {"login": owner, "id": 1},
        "permissions": {"admin": admin, "push": admin, "pull": True},
    })


class _Gitea:
    """按 id 存仓库，名字 / owner 可变；记协作者（档位）、团队授权、star。"""

    def __init__(self):
        self.repos: dict[int, GiteaRepo] = {}
        self.collabs: dict[int, dict[str, str]] = {}
        self.team_repos: dict[tuple[str, str], set[int]] = {}  # (org, team) → repo ids
        self.teams: set[tuple[str, str]] = set()
        self.orgs: set[str] = set()
        self.stars: dict[int, set[str]] = {}
        self.calls: list[tuple] = []
        self.fail_transfer = 0
        self.owners_admin = True

    def add(self, repo, collabs=None):
        self.repos[repo.id] = repo
        self.collabs[repo.id] = dict(collabs or {})

    def _find(self, owner, name):
        for r in self.repos.values():
            if r.owner_login.lower() == owner.lower() and r.name.lower() == name.lower():
                return r
        return None

    def _move(self, r, owner=None, name=None):
        nr = _repo(r.id, owner or r.owner_login, name or r.name, stars=r.stars_count)
        self.repos[r.id] = nr
        return nr

    async def get_repo(self, owner, name, *, token):
        return self._find(owner, name)

    async def list_repos_in_org(self, org, *, token, page=1, limit=50):
        rows = [r for r in self.repos.values() if r.owner_login.lower() == org.lower()]
        return rows[(page - 1) * limit: page * limit]

    async def is_collaborator(self, owner, name, user, *, token):
        r = self._find(owner, name)
        return bool(r) and user in self.collabs.get(r.id, {})

    async def get_repo_by_id(self, rid, *, token):
        return self.repos.get(rid)

    async def list_collaborators(self, owner, name, *, token):
        r = self._find(owner, name)
        return [SimpleNamespace(login=u) for u in self.collabs.get(r.id, {})] if r else []

    sneak: tuple = ()

    async def collaborator_permission(self, owner, name, user, *, token):
        r = self._find(owner, name)
        if r is None:
            raise GiteaNotFound(404, "x")
        perm = self.collabs.get(r.id, {}).get(user)
        for (org, team), ids in self.team_repos.items():
            if r.id in ids and org == r.owner_login and user in self.team_members.get((org, team), ()):
                eff = "write" if team.endswith("-rw") else "read"
                perm = perm if perm in ("admin", "write") else eff
        return perm or "none"

    team_members: dict = {}

    async def remove_collaborator(self, owner, name, user, *, token):
        self.calls.append(("uncollab", owner, name, user))
        r = self._find(owner, name)
        if r:
            self.collabs[r.id].pop(user, None)

    async def add_collaborator(self, owner, name, user, *, permission="read", token):
        self.calls.append(("collab", owner, name, user, permission))
        self.collabs[self._find(owner, name).id][user] = permission

    async def update_repo(self, owner, name, *, token, new_name=None, **kw):
        self.calls.append(("rename", owner, name, new_name))
        r = self._find(owner, name)
        if new_name and self._find(owner, new_name) is not None:
            raise GiteaError(422, "exists")
        return self._move(r, name=new_name)

    async def transfer_repo(self, owner, name, *, new_owner, token):
        self.calls.append(("transfer", owner, name, new_owner))
        if self.fail_transfer:
            self.fail_transfer -= 1
            raise GiteaError(502, "boom")
        r = self._find(owner, name)
        if self._find(new_owner, r.name) is not None:
            raise GiteaError(422, "repository already exists at destination")
        # Gitea：团队授权属于原 org，转走就没了；不是目标 org 成员的直接协作者转过去还在
        for ids in self.team_repos.values():
            ids.discard(r.id)
        self._move(r, owner=new_owner)
        if self.sneak and self.sneak[0] == r.id:
            self.collabs[r.id][self.sneak[1]] = "read"  # 快照之后有人被加成协作者

    async def get_user(self, name, *, token):
        if name.lower() in self.gone_users:
            return None
        return SimpleNamespace(id=self.user_ids.get(name.lower(), 1), login=name)

    gone_users: set = set()
    user_ids: dict = {}

    async def get_org(self, name, *, token):
        return SimpleNamespace(username=name, visibility="private") if name in self.orgs else None

    async def create_org(self, name, *, token, **kw):
        self.calls.append(("create_org", name, kw.get("visibility")))
        self.orgs.add(name)

    async def find_team_id(self, org, name, *, token):
        if name == "Owners":
            return 1 if org in self.orgs else None
        return f"{org}/{name}" if (org, name) in self.teams else None

    async def list_org_teams(self, org, *, token):
        if org not in self.orgs:
            return []
        return [{"id": 1, "name": "Owners"}] + ([{"id": 2, "name": "readers"}] if self.extra_team else [])

    async def list_team_members(self, team_id, *, token):
        if team_id == 2:
            return [SimpleNamespace(is_admin=False)]
        return [SimpleNamespace(is_admin=self.owners_admin)]

    extra_team = False

    async def add_team_repo(self, team_id, org, name, *, token):
        self.calls.append(("team", team_id, name))
        o, t = team_id.split("/", 1)
        self.team_repos.setdefault((o, t), set()).add(self._find(org, name).id)

    async def delete_repo(self, owner, name, *, token):
        self.calls.append(("delete", owner, name))
        r = self._find(owner, name)
        del self.repos[r.id]

    # star
    async def search_repos(self, *, token, page=1, limit=50, **kw):
        rows = sorted(self.repos.values(), key=lambda r: r.id)
        return rows[(page - 1) * limit: page * limit]

    async def list_stargazers(self, owner, name, *, token, page=1, limit=50):
        r = self._find(owner, name)
        users = sorted(self.stars.get(r.id, ()))
        return [SimpleNamespace(login=u) for u in users[(page - 1) * limit: page * limit]]

    async def unstar_repo(self, owner, name, *, token, sudo=None):
        self.calls.append(("unstar", owner, name, sudo))
        self.stars[self._find(owner, name).id].discard(sudo)


_dir: dict[str, Memberships] = {}
_where: dict[str, str] = {}  # uid → 现在在哪家公司（Gitea org 名，小写）；缺省 = 问不到


@pytest.fixture
async def env(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[
            t.__table__ for t in (SkillAlias, SkillArchive, SkillAudit, SkillDeparture, SkillOwner, SkillScope,
                                  SkillShare, PoolFeaturedItem, CompanyPreset, CompanyPresetPolicy, SkillCallDaily, SkillUserRecent)
        ])
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(database, "async_session_factory", factory)
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    monkeypatch.setattr(settings, "skill_archive_days", 30.0)
    monkeypatch.setattr(settings, "star_cleanup_delay", 0.0)
    g = _Gitea()
    g.team_members = {}
    g.gone_users, g.user_ids = set(), {}
    monkeypatch.setattr("blade_hub.gitea.runtime.get_gitea_client", lambda: g)
    logins = {"u1": "zhang", "u2": "li", "u3": "wang", "u4": "zhao"}
    udb = SimpleNamespace(
        get_gitea_username=lambda uid: logins.get(uid),
        find_gitea_username_owner=lambda login: {v: k for k, v in logins.items()}.get(login),
        get_provider_sub=lambda uid: f"sub-{uid}",
        usernames_by_ids=lambda ids: {i: logins.get(i, i) for i in ids},
    )
    for mod in (arc, lc, arc_api, sharing_api):
        monkeypatch.setattr(mod, "get_user_db", lambda: udb, raising=False)
    monkeypatch.setattr(skill_authz, "get_user_db", lambda: udb)
    monkeypatch.setattr(skill_authz.bo_directory, "directory_enabled", lambda: True)

    async def _checked(sub, *, force=False, **_):
        return _dir[sub]

    monkeypatch.setattr(skill_authz.bo_directory, "get_memberships_checked", _checked)

    async def _company(uid):
        return _where.get(uid, lc._UNKNOWN)

    monkeypatch.setattr(lc, "current_company", _company)
    _dir.clear()
    _where.clear()
    for uid in ("u1", "u2", "u3"):
        _dir[f"sub-{uid}"] = _member()
    async with factory() as s:
        yield SimpleNamespace(session=s, gitea=g)
    await engine.dispose()


def _member(org_id="o28", admin_of=None):
    assignments = (Assignment(role="org_admin", scope_type="org", scope_id=admin_of),) if admin_of else ()
    return Memberships(sub="s", pool_id="p1", org_id=org_id, user_type="org", status="active", teams=(), assignments=assignments)


def _access(g, uid="u1", login="zhang", org_id="o28", org_admin=False):
    return SkillsAccess(g, "PAT", SimpleNamespace(id=uid), login, False,
                        Tenant(pool_id="p1", org_id=org_id, is_org_admin=org_admin))


async def _company_skill(env, rid=7, name="memo", owner="u1"):
    s, g = env.session, env.gitea
    r = _repo(rid, CO, f"skill--{name}")
    # owner 是 admin 协作者；u2 是 bh 降成可写的前任；u3 是普通读协作者
    g.add(r, {"zhang": "admin", "li": "write", "wang": "read"})
    s.add(SkillOwner(repo_id=rid, skill_org=CO, skill_name=name, owner_user_id=owner, origin="transfer:;write:u2"))
    s.add(SkillScope(repo_id=rid, skill_org=CO, skill_name=name, scope_type="org", scope_id="o28",
                     permission="read", granted_by=owner))
    s.add(SkillScope(repo_id=rid, skill_org=CO, skill_name=name, scope_type="team", scope_id=TEAM,
                     permission="write", granted_by=owner))
    await s.commit()
    tslug = TEAM.replace("-", "")[:12]
    for t in ("all", f"t-{tslug}", f"t-{tslug}-rw"):
        g.teams.add((CO, t))
        g.team_repos.setdefault((CO, t), set()).add(rid)
    return r


# ---- 归档 / 恢复 -------------------------------------------------------------------


async def test_delete_archives_instead_of_deleting_and_restore_brings_everything_back(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)

    moved = g.repos[7]
    assert (moved.owner_login, moved.name) == (arc.ARCHIVE_ORG, "archived-7")
    assert g.collabs[7] == {}  # 直接协作者全收了
    assert all(7 not in ids for ids in g.team_repos.values())  # 团队授权随转移失效
    assert ("delete", CO, "skill--memo") not in g.calls
    row = await s.get(SkillArchive, 7)
    assert row.state == arc.ARCHIVED
    snap = {c["login"]: c["permission"] for c in json.loads(row.collaborators)}
    assert snap == {"zhang": "admin", "li": "write", "wang": "read"}
    # 登记都留着
    assert await skill_owners.owner_of(s, 7) == "u1"
    assert len((await s.exec(select(SkillScope))).all()) == 2
    audit = (await s.exec(select(SkillAudit.action))).all()
    assert "skill.archive" in audit and "skill.delete" not in audit

    # 恢复：u1 / u2 还在公司，u3 已离开
    _where.update({"u1": CO, "u2": CO, "u3": "org-other"})
    out = await arc_api.restore_archived(7, _access(g), s)
    assert out.skill_id == f"{CO}/memo"
    back = g.repos[7]
    assert (back.owner_login, back.name) == (CO, "skill--memo")
    assert g.collabs[7] == {"zhang": "admin", "li": "write"}  # 离开公司的 wang 不加回去
    tslug = TEAM.replace("-", "")[:12]
    assert {t for (o, t), ids in g.team_repos.items() if 7 in ids} == {"all", f"t-{tslug}", f"t-{tslug}-rw"}
    assert await s.get(SkillArchive, 7) is None
    assert "skill.restore" in (await s.exec(select(SkillAudit.action))).all()


async def test_restore_refuses_when_name_was_taken(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    g.add(_repo(99, CO, "skill--memo"))  # 同名新建了一个
    _where.update({"u1": CO, "u2": CO, "u3": CO})
    with pytest.raises(HTTPException) as exc:
        await arc_api.restore_archived(7, _access(g), s)
    assert exc.value.status_code == 409
    assert g.repos[7].owner_login == arc.ARCHIVE_ORG  # 原件没动
    assert (await s.get(SkillArchive, 7)).state == arc.ARCHIVED


async def test_second_restore_of_the_same_row_is_a_clean_conflict(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    _where.update({"u1": CO, "u2": CO, "u3": CO})
    stale = await s.get(SkillArchive, 7)
    await arc_api.restore_archived(7, _access(g), s)
    with pytest.raises(arc.Conflict):  # 拿着旧对象再恢复一次（并发的第二个请求）
        await arc.restore(s, g, "ADMIN", stale, actor="u1")


async def test_restore_waits_for_bo(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    # _where 为空：问不到 bo，不能凭猜测把人加回去或漏掉
    with pytest.raises(HTTPException) as exc:
        await arc_api.restore_archived(7, _access(g), s)
    assert exc.value.status_code == 503
    assert g.repos[7].owner_login == arc.ARCHIVE_ORG


async def test_only_owner_or_org_admin_can_see_and_restore(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    assert [e.repo_id for e in (await arc_api.list_archived(_access(g), s)).entries] == [7]
    other = _access(g, uid="u3", login="wang")
    assert (await arc_api.list_archived(other, s)).entries == []
    with pytest.raises(HTTPException) as exc:
        await arc_api.restore_archived(7, other, s)
    assert exc.value.status_code == 404
    _dir["sub-u2"] = _member(admin_of="o28")
    admin = _access(g, uid="u2", login="li", org_admin=True)
    assert [e.repo_id for e in (await arc_api.list_archived(admin, s)).entries] == [7]
    # 别家公司的组织管理员看不到
    _dir["sub-u3"] = _member(org_id="o99", admin_of="o99")
    assert (await arc_api.list_archived(_access(g, uid="u3", login="wang", org_id="o99", org_admin=True), s)).entries == []


async def test_interrupted_archive_is_finished_by_sweeper(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    g.fail_transfer = 1
    with pytest.raises(HTTPException):
        await skills_api.delete_skill(CO, "memo", _access(g), s)
    row = await s.get(SkillArchive, 7)
    assert row.state == arc.ARCHIVING
    assert g.repos[7].name == "archived-7" and g.repos[7].owner_login == CO  # 改名了、还没转走
    await arc.sweep_once()
    await s.refresh(row)
    assert row.state == arc.ARCHIVED and g.repos[7].owner_login == arc.ARCHIVE_ORG
    # 快照是第一次（协作者还在时）拍的，没被续做覆盖成空
    assert {c["login"] for c in json.loads(row.collaborators)} == {"zhang", "li", "wang"}


async def test_unusable_archive_org_touches_nothing(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    g.orgs.add(arc.ARCHIVE_ORG)
    g.owners_admin = False  # 同名 org 被别人抢注了
    with pytest.raises(HTTPException) as exc:
        await skills_api.delete_skill(CO, "memo", _access(g), s)
    assert exc.value.status_code == 503
    assert (g.repos[7].owner_login, g.repos[7].name) == (CO, "skill--memo")
    assert g.collabs[7] == {"zhang": "admin", "li": "write", "wang": "read"}
    assert await s.get(SkillArchive, 7) is None


async def test_half_done_archive_can_be_restored(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    g.fail_transfer = 1
    with pytest.raises(HTTPException):
        await skills_api.delete_skill(CO, "memo", _access(g), s)
    _where.update({"u1": CO, "u2": CO, "u3": CO})
    await arc_api.restore_archived(7, _access(g), s)
    assert (g.repos[7].owner_login, g.repos[7].name) == (CO, "skill--memo")
    assert g.collabs[7] == {"zhang": "admin", "li": "write", "wang": "read"}


async def test_sqlite_upgrade_adds_copy_error(tmp_path, monkeypatch):
    from sqlalchemy.ext.asyncio import create_async_engine as _cae

    url = f"sqlite+aiosqlite:///{tmp_path}/old.db"
    eng = _cae(url)
    async with eng.begin() as conn:
        await conn.exec_driver_sql(
            "CREATE TABLE skill_departures (repo_id BIGINT PRIMARY KEY, company_org TEXT NOT NULL, "
            "skill_name TEXT NOT NULL, former_owner_user_id TEXT NOT NULL, copy_name TEXT, copy_temp TEXT, "
            "copied BOOLEAN NOT NULL DEFAULT 0, created_at TEXT NOT NULL)"
        )
    monkeypatch.setattr(database, "engine", eng)
    monkeypatch.setattr(database, "database_url", url)
    await database.init_db()
    async with eng.connect() as conn:
        cols = {r[1] for r in await conn.exec_driver_sql("PRAGMA table_info(skill_departures)")}
    await eng.dispose()
    assert "copy_error" in cols


async def test_personal_skill_needs_admin_to_archive(env):
    s, g = env.session, env.gitea
    g.add(_repo(5, "zhang", "skill--note", admin=True), {"li": "read"})

    # 别人（没有 admin）删不了
    g.repos[5] = _repo(5, "zhang", "skill--note", admin=False)
    with pytest.raises(HTTPException) as exc:
        await skills_api.delete_skill("zhang", "note", _access(g, uid="u2", login="li"), s)
    assert exc.value.status_code == 403
    assert g.repos[5].owner_login == "zhang"
    # 本人可以，归档后他能在已归档里看到并恢复
    g.repos[5] = _repo(5, "zhang", "skill--note", admin=True)
    me = _access(g, uid="u1", login="zhang", org_id=None)
    await skills_api.delete_skill("zhang", "note", me, s)
    assert g.repos[5].owner_login == arc.ARCHIVE_ORG
    assert [e.skill_id for e in (await arc_api.list_archived(me, s)).entries] == ["zhang/note"]
    await arc_api.restore_archived(5, me, s)
    assert (g.repos[5].owner_login, g.repos[5].name) == ("zhang", "skill--note")
    assert g.collabs[5] == {"li": "read"}


async def test_archive_disabled_means_real_delete(env, monkeypatch):
    s, g = env.session, env.gitea
    monkeypatch.setattr(settings, "skill_archive_days", 0.0)
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    assert 7 not in g.repos
    assert await skill_owners.owner_of(s, 7) is None
    assert (await s.exec(select(SkillArchive))).all() == []


async def test_archive_org_with_a_non_admin_team_is_refused(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    g.orgs.add(arc.ARCHIVE_ORG)
    g.extra_team = True  # 归档 org 里多了个带普通成员的团队（可能开了「所有仓库」）
    with pytest.raises(HTTPException) as exc:
        await skills_api.delete_skill(CO, "memo", _access(g), s)
    assert exc.value.status_code == 503
    assert g.repos[7].owner_login == CO


async def test_restore_does_not_need_temp_name_free_at_destination(env):
    s, g = env.session, env.gitea
    g.add(_repo(5, "zhang", "skill--note", admin=True))
    me = _access(g, uid="u1", login="zhang", org_id=None)
    await skills_api.delete_skill("zhang", "note", me, s)
    g.add(_repo(77, "zhang", "archived-5"))  # 他名下碰巧有个同名的无关仓库
    await arc_api.restore_archived(5, me, s)
    assert (g.repos[5].owner_login, g.repos[5].name) == ("zhang", "skill--note")
    assert g.repos[77].name == "archived-5"


async def test_failed_restore_still_expires(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    _where.update({"u1": CO, "u2": CO, "u3": CO})
    g.fail_transfer = 1
    with pytest.raises(HTTPException):
        await arc_api.restore_archived(7, _access(g), s)
    async with database.async_session_factory() as fresh:
        assert (await fresh.get(SkillArchive, 7)).state == arc.RESTORING
    await _age(s, 7, 31)
    await arc.sweep_once()
    assert 7 not in g.repos
    async with database.async_session_factory() as fresh:
        assert await fresh.get(SkillArchive, 7) is None


async def test_restore_refuses_when_original_owner_was_replaced(env):
    s, g = env.session, env.gitea
    g.add(_repo(5, "zhang", "skill--note", admin=True))
    me = _access(g, uid="u1", login="zhang", org_id=None)
    await skills_api.delete_skill("zhang", "note", me, s)
    g.user_ids["zhang"] = 999  # zhang 被删了，名字被别人重新注册
    with pytest.raises(HTTPException) as exc:
        await arc_api.restore_archived(5, me, s)
    assert exc.value.status_code == 409
    assert g.repos[5].owner_login == arc.ARCHIVE_ORG


async def test_restore_rechecks_permission_under_lock(env, monkeypatch):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    _where.update({"u1": CO, "u2": CO, "u3": CO})
    real = arc.can_manage
    seen = {"n": 0}

    async def _flaky(session, access, row, *, fresh):
        seen["n"] += 1
        return seen["n"] == 1 and await real(session, access, row, fresh=fresh)  # 第二次（锁里）权限已撤

    monkeypatch.setattr(arc, "can_manage", _flaky)
    with pytest.raises(HTTPException) as exc:
        await arc_api.restore_archived(7, _access(g), s)
    assert exc.value.status_code == 404
    assert g.repos[7].owner_login == arc.ARCHIVE_ORG


async def test_collaborator_added_during_archival_is_removed(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    g.sneak = (7, "zhao")
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    assert g.repos[7].owner_login == arc.ARCHIVE_ORG
    assert g.collabs[7] == {}


async def test_disabling_archive_still_expires_existing_ones(env, monkeypatch):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    monkeypatch.setattr(settings, "skill_archive_days", 0.0)
    await _age(s, 7, 29)
    await arc.sweep_once()
    assert 7 in g.repos
    await _age(s, 7, 31)
    await arc.sweep_once()
    assert 7 not in g.repos


def test_archive_list_uses_the_same_identity_as_restore():
    import inspect

    from blade_hub.gitea.access import require_skills_write

    for fn in (arc_api.list_archived, arc_api.restore_archived):
        assert inspect.signature(fn).parameters["access"].default.dependency is require_skills_write


async def test_curator_sees_and_restores_archived_featured(env, monkeypatch):
    s, g = env.session, env.gitea
    from blade_hub import pool_featured

    g.add(_repo(6, "pool-p1", "skill--hello"))
    s.add(SkillArchive(repo_id=6, org="pool-p1", skill_name="hello", repo_name="skill--hello",
                       state=arc.ARCHIVED, archived_by="u2"))
    await s.commit()

    async def _curator(access, org=None, *, fresh):
        return access.can_write and org == "pool-p1"

    monkeypatch.setattr(pool_featured, "is_curator", _curator)
    assert [e.repo_id for e in (await arc_api.list_archived(_access(g), s)).entries] == [6]


async def test_curator_elevation_is_rechecked_under_the_lock(env, monkeypatch):
    s, g = env.session, env.gitea
    from blade_hub import pool_featured

    g.add(_repo(6, "pool-p1", "skill--hello"))
    calls = {"n": 0}

    async def _elevate(access, org):
        from dataclasses import replace
        return replace(access, token="ADMIN")

    async def _curator(access, org=None, *, fresh):
        calls["n"] += 1
        return False  # 锁里再判时授权已经撤了

    monkeypatch.setattr(skills_api, "_elevate_featured", _elevate)
    monkeypatch.setattr(pool_featured, "is_curator", _curator)
    with pytest.raises(HTTPException) as exc:
        await skills_api.delete_skill("pool-p1", "hello", _access(g), s)
    assert exc.value.status_code == 403 and calls["n"] == 1
    assert g.repos[6].owner_login == "pool-p1"


# ---- 到期真删 ----------------------------------------------------------------------


async def _age(s, rid, days):
    row = await s.get(SkillArchive, rid)
    row.archived_at = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    s.add(row)
    await s.commit()


async def test_purge_after_expiry_only(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    s.add(SkillShare(skill_org=CO, skill_name="memo", sharer_user_id="u1", recipient_user_id="u4"))
    s.add(CompanyPreset(company_org=CO, repo_id=7, skill_org=CO, skill_name="memo", set_by="u1"))
    await s.commit()
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    await _age(s, 7, 29)
    await arc.sweep_once()
    assert 7 in g.repos
    await _age(s, 7, 31)
    await arc.sweep_once()
    assert 7 not in g.repos and ("delete", arc.ARCHIVE_ORG, "archived-7") in g.calls
    async with database.async_session_factory() as fresh:
        assert await fresh.get(SkillArchive, 7) is None
        assert await skill_owners.owner_of(fresh, 7) is None
        assert (await fresh.exec(select(SkillScope))).all() == []
        assert (await fresh.exec(select(SkillShare))).all() == []
        assert (await fresh.exec(select(CompanyPreset))).all() == []
        assert "skill.purge" in (await fresh.exec(select(SkillAudit.action))).all()


async def test_purge_never_deletes_a_repo_outside_the_archive(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    g._move(g.repos[7], name="kept-by-ops")  # 有人在 Gitea 里把它改了名（例如运维想留着）
    await _age(s, 7, 31)
    await arc.sweep_once()
    assert 7 in g.repos
    assert await s.get(SkillArchive, 7) is not None


async def test_purge_keeps_legacy_shares_of_a_new_repo_with_the_same_name(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    g.add(_repo(99, CO, "skill--memo"))
    s.add(SkillShare(skill_org=CO, skill_name="memo", sharer_user_id="u1", recipient_user_id="u4"))
    await s.commit()
    await _age(s, 7, 31)
    await arc.sweep_once()
    async with database.async_session_factory() as fresh:
        assert len((await fresh.exec(select(SkillShare))).all()) == 1


# ---- 与生命周期 / 待处理 -----------------------------------------------------------------


async def test_owner_leaving_while_archived_keeps_registration(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    await lc.handle_departure("u1", [CO])
    assert await skill_owners.owner_of(s, 7) == "u1"  # 没被当成「仓库没了」清掉
    assert g.repos[7].owner_login == arc.ARCHIVE_ORG


async def test_pending_list_hides_archived(env):
    s, g = env.session, env.gitea
    s.add(SkillOwner(repo_id=8, skill_org=CO, skill_name="gone", owner_user_id=lc.departed("u3"), origin="org"))
    s.add(SkillDeparture(repo_id=8, company_org=CO, skill_name="gone", former_owner_user_id="u3"))
    s.add(SkillArchive(repo_id=8, org=CO, skill_name="gone", repo_name="skill--gone", state=arc.ARCHIVED, archived_by="u2"))
    await s.commit()
    _dir["sub-u2"] = _member(admin_of="o28")
    out = await sharing_api.list_pending(_access(g, uid="u2", login="li", org_admin=True), s)
    assert out.entries == []


# ---- 清读不到的 star -----------------------------------------------------------------


async def test_star_cleanup_removes_only_unreadable_stars(env, monkeypatch):
    g = env.gitea
    monkeypatch.setattr(star_cleanup, "_cursor", {"offset": 0})
    g.add(_repo(7, CO, "skill--memo", stars=3), {"zhang": "admin", "li": "read"})
    g.stars[7] = {"zhang", "li", "wang"}
    g.add(_repo(8, arc.ARCHIVE_ORG, "archived-8", stars=1))
    g.stars[8] = {"wang"}
    g.add(_repo(9, CO, "not-a-skill", stars=1))
    g.stars[9] = {"wang"}
    n = await star_cleanup.cleanup_once(g, "ADMIN")
    assert n == 1
    assert g.stars[7] == {"zhang", "li"}  # 读不到的 wang 被清
    assert g.stars[8] == {"wang"} and g.stars[9] == {"wang"}  # 归档区、非 skill 仓库不碰
    assert ("unstar", CO, "skill--memo", "wang") in g.calls


async def test_star_cleanup_works_in_batches(env, monkeypatch):
    g = env.gitea
    monkeypatch.setattr(star_cleanup, "_cursor", {"offset": 0})
    monkeypatch.setattr(settings, "star_cleanup_batch", 50)
    for i in range(1, 121):
        g.add(_repo(i, CO, f"skill--s{i}", stars=1))
        g.stars[i] = {"wang"}
    await star_cleanup.cleanup_once(g, "ADMIN")
    assert sum(1 for i in range(1, 121) if not g.stars[i]) == 50
    await star_cleanup.cleanup_once(g, "ADMIN")
    await star_cleanup.cleanup_once(g, "ADMIN")
    assert all(not g.stars[i] for i in range(1, 121))


async def test_star_cleanup_does_not_skip_users_when_a_page_shrinks(env, monkeypatch):
    g = env.gitea
    monkeypatch.setattr(star_cleanup, "_cursor", {"offset": 0})
    g.add(_repo(7, CO, "skill--memo", stars=101), {"keep": "read"})
    g.stars[7] = {f"u{i:03d}" for i in range(100)} | {"keep"}
    n = await star_cleanup.cleanup_once(g, "ADMIN")
    assert n == 100 and g.stars[7] == {"keep"}


async def test_archive_org_is_rechecked_every_time(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await _company_skill(env, rid=8, name="todo")
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    g.owners_admin = False  # 之后 Owners 里被加了个普通人
    with pytest.raises(HTTPException) as exc:
        await skills_api.delete_skill(CO, "todo", _access(g), s)
    assert exc.value.status_code == 503
    assert g.repos[8].owner_login == CO


async def test_star_cleanup_batch_limit_is_exact_and_resumes_mid_page(env, monkeypatch):
    g = env.gitea
    monkeypatch.setattr(star_cleanup, "_cursor", {"offset": 0})
    monkeypatch.setattr(settings, "star_cleanup_batch", 7)
    for i in range(1, 21):
        g.add(_repo(i, CO, f"skill--s{i}", stars=1))
        g.stars[i] = {"wang"}
    await star_cleanup.cleanup_once(g, "ADMIN")
    assert [i for i in range(1, 21) if not g.stars[i]] == list(range(1, 8))
    await star_cleanup.cleanup_once(g, "ADMIN")
    assert [i for i in range(1, 21) if not g.stars[i]] == list(range(1, 15))


def test_infra_orgs_are_reserved():
    from blade_hub import reserved_orgs

    assert reserved_orgs.is_reserved_org(arc.ARCHIVE_ORG)
    assert reserved_orgs.is_reserved_org(lc.STAGING_ORG.upper())


async def test_personal_archive_rechecks_callers_own_permission_under_lock(env, monkeypatch):
    s, g = env.session, env.gitea
    g.add(_repo(5, "zhang", "skill--note", admin=True))
    me = _access(g, uid="u1", login="zhang", org_id=None)
    real_get = g.get_repo
    calls = {"n": 0}

    async def _get(owner, name, *, token):
        r = await real_get(owner, name, token=token)
        if token == "PAT":
            calls["n"] += 1
            if calls["n"] > 1:  # 第一次判过之后 admin 被撤了
                return _repo(r.id, r.owner_login, r.name, admin=False)
        return r

    monkeypatch.setattr(g, "get_repo", _get)
    with pytest.raises(HTTPException) as exc:
        await skills_api.delete_skill("zhang", "note", me, s)
    assert exc.value.status_code == 403
    assert g.repos[5].owner_login == "zhang"


# ---- #330 ----------------------------------------------------------------------


def test_copy_names_fit_gitea_limit():
    base = "skill--" + "x" * 93  # 100 字符
    assert len(lc._fit(base, "-leave-123456")) == 100
    assert lc._fit(base, "-leave-123456").endswith("-leave-123456")
    assert lc._fit("skill--a", "-copy") == "skill--a-copy"


async def test_no_gitea_account_stays_undelivered_and_is_retried(env, monkeypatch):
    s = env.session
    dep = SkillDeparture(repo_id=7, company_org=CO, skill_name="memo", former_owner_user_id="u9")
    s.add(dep)
    await s.commit()
    await lc._deliver_copy(s, env.gitea, "ADMIN", "u9", None, dep)
    await lc._deliver_copy(s, env.gitea, "ADMIN", "u9", None, dep)
    await s.refresh(dep)
    assert dep.copied is False and dep.copy_error == lc.NO_GITEA_ACCOUNT
    audits = (await s.exec(select(SkillAudit).where(SkillAudit.action == "skill.leave.copy"))).all()
    assert len(audits) == 1  # 每轮重试不重复记
    # 账号映射回来了，但这一轮后面的步骤暂时失败：原因要清掉，页面不再说他没有账号
    env.gitea.orgs.add(lc.STAGING_ORG)
    env.gitea.owners_admin = False  # 中转区暂不可用 → 这轮送不成

    async def _none(*a, **k):
        return None

    env.gitea.get_repo = _none
    await lc._deliver_copy(s, env.gitea, "ADMIN", "u9", "nine", dep)
    await s.refresh(dep)
    assert dep.copied is False and dep.copy_error is None


def test_strip_grantee_keeps_transfer_semantics():
    assert lc._strip_grantee("transfer:;write:u2", "u2") == "transfer"
    assert lc._strip_grantee("transfer:u1;pending:u1,u3;write:u2", "u1") == "transfer:;pending:u3;write:u2"
    assert lc._strip_grantee("transfer:u1;pending:u1", "u1") == "transfer"
    assert lc._strip_grantee("transfer:;write:u2,u4", "u2") == "transfer:;write:u4"


async def test_revoked_writer_is_struck_from_origin(env):
    g = env.gitea
    await _company_skill(env)
    _where["u2"] = "org-other"
    await lc._revoke_direct_grants("u2", {(CO, "memo")})
    assert "li" not in g.collabs[7]
    async with database.async_session_factory() as fresh:
        row = (await fresh.exec(select(SkillOwner).where(SkillOwner.repo_id == 7))).first()
        assert row.origin == "transfer"
        assert await lc._direct_grants(fresh) == {}  # 下一轮不再为他问 bo


# ---- 归档期间同名新建（#333 / #332）------------------------------------------------------


async def _delete_then_recreate(env):
    """u1 的 memo 被删进归档，u2 又建了同名的新 skill（新仓库 99，owner 登记按名字唯一被改成它的）。"""
    s, g = env.session, env.gitea
    await _company_skill(env)
    s.add(SkillShare(skill_org=CO, skill_name="memo", sharer_user_id="u1", recipient_user_id="u4"))
    await s.commit()
    await skill_stats.record_call(s, f"{CO}/memo")
    await skill_stats.record_recent(s, "u1", f"{CO}/memo", "备忘")
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    g.add(_repo(99, CO, "skill--memo"))
    await skill_owners.record(s, 99, CO, "memo", "u2", "org")


async def test_same_name_new_skill_does_not_hide_the_old_archive(env):
    s, g = env.session, env.gitea
    await _delete_then_recreate(env)
    # 原 owner 仍看得到（以前按现在的 owner 登记判，登记被新建改走后就看不到了）
    assert [r.repo_id for r in await arc.visible_to(s, _access(g))] == [7]
    listed = await arc_api.list_archived(_access(g), s)
    assert [e.repo_id for e in listed.entries] == [7]
    assert listed.entries[0].display_name  # 展示名快照
    _dir["sub-u3"] = _member(admin_of="o28")
    assert [r.repo_id for r in await arc.visible_to(s, _access(g, uid="u3", login="wang", org_admin=True))] == [7]
    # 新 skill 的 owner 看不到别人的归档
    assert await arc.visible_to(s, _access(g, uid="u2", login="li")) == []
    # 名字被占：恢复返回 409，归档原样留着
    _where.update({"u1": CO, "u2": CO, "u3": CO})
    with pytest.raises(HTTPException) as exc:
        await arc_api.restore_archived(7, _access(g), s)
    assert exc.value.status_code == 409
    assert (await s.get(SkillArchive, 7)).state == arc.ARCHIVED


async def test_same_name_new_skill_does_not_inherit_name_keyed_records(env):
    s = env.session
    await _delete_then_recreate(env)
    # 老点对点分享、调用量、最近使用都不挂在原名下了：新 skill 拿不到，首页最近使用也不再显示归档的
    assert (await s.exec(select(SkillShare).where(SkillShare.skill_name == "memo"))).all() == []
    assert (await skill_stats.call_counts(s, [f"{CO}/memo"])).get(f"{CO}/memo", 0) == 0
    assert await skill_stats.recent_skills(s, "u1", 10) == []


async def test_restore_after_same_name_skill_is_gone_brings_back_owner_and_records(env):
    s, g = env.session, env.gitea
    await _delete_then_recreate(env)
    del g.repos[99]  # 同名的新 skill 后来没了（名字让出来了），登记还指着它
    _where.update({"u1": CO, "u2": CO, "u3": CO})
    await arc_api.restore_archived(7, _access(g), s)
    owner = (await s.exec(select(SkillOwner).where(SkillOwner.repo_id == 7))).first()
    assert owner is not None and owner.owner_user_id == "u1"
    assert owner.origin == "transfer:;write:u2"  # 按快照原样登记回来
    shares = (await s.exec(select(SkillShare))).all()
    assert [(sh.skill_name, sh.recipient_user_id) for sh in shares] == [("memo", "u4")]
    assert (await skill_stats.call_counts(s, [f"{CO}/memo"]))[f"{CO}/memo"] == 1
    assert [r["skill_id"] for r in await skill_stats.recent_skills(s, "u1", 10)] == [f"{CO}/memo"]


async def test_cancelling_preset_of_new_same_name_skill_keeps_archived_ones(env, monkeypatch):
    from blade_hub.routers import featured as featured_api

    s, g = env.session, env.gitea
    g.orgs.add("pool-p1")
    await _delete_then_recreate(env)
    s.add(CompanyPreset(company_org=CO, repo_id=7, skill_org=CO, skill_name="memo", set_by="u3"))
    s.add(CompanyPreset(company_org=CO, repo_id=99, skill_org=CO, skill_name="memo", set_by="u3"))
    await s.commit()

    async def _admin(access, fresh=False):
        return CO

    monkeypatch.setattr(featured_api.skill_authz, "require_org_admin", _admin)
    await featured_api.remove_company_preset(CO, "memo", _access(g, uid="u3", login="wang", org_admin=True), s)
    # 取消的是现在这个路径上的新 skill；归档里的旧仓库那行留给它恢复
    assert [p.repo_id for p in (await s.exec(select(CompanyPreset))).all()] == [7]


async def test_late_stats_for_an_archived_repo_go_to_the_parked_key(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    # 归档前读到仓库、归档后才写统计的请求
    await skill_stats.record_call(s, f"{CO}/memo", repo_id=7)
    await skill_stats.record_recent(s, "u1", f"{CO}/memo", "备忘", repo_id=7)
    assert (await skill_stats.call_counts(s, [f"{CO}/memo"])).get(f"{CO}/memo", 0) == 0
    assert await skill_stats.recent_skills(s, "u1", 10) == []
    _where.update({"u1": CO, "u2": CO, "u3": CO})
    await arc_api.restore_archived(7, _access(g), s)
    assert (await skill_stats.call_counts(s, [f"{CO}/memo"]))[f"{CO}/memo"] == 1


async def _legacy_archive(env):
    """修复之前归档的：账还在原名下。"""
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    s.add(SkillShare(skill_org=CO, skill_name="memo", sharer_user_id="u1", recipient_user_id="u4"))
    await s.commit()
    await skill_stats.record_call(s, f"{CO}/memo")


async def test_sweeper_parks_records_of_legacy_archives_when_name_is_free(env):
    s = env.session
    await _legacy_archive(env)
    await arc.sweep_once()
    async with database.async_session_factory() as fresh:
        assert [sh.skill_org for sh in (await fresh.exec(select(SkillShare))).all()] == [arc.ARCHIVE_ORG]
        assert (await skill_stats.call_counts(fresh, [f"{CO}/memo"])).get(f"{CO}/memo", 0) == 0
    assert s is not None


async def test_sweeper_leaves_legacy_records_when_name_is_already_taken(env):
    g = env.gitea
    await _legacy_archive(env)
    g.add(_repo(99, CO, "skill--memo"))  # 升级前就同名新建了：原名下的账分不清是谁的，不动
    await arc.sweep_once()
    async with database.async_session_factory() as fresh:
        assert [sh.skill_org for sh in (await fresh.exec(select(SkillShare))).all()] == [CO]


async def test_parked_write_landing_after_restore_is_moved_back(env, monkeypatch):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    _where.update({"u1": CO, "u2": CO, "u3": CO})
    # 这个请求改道时仓库还在归档区，写进去时恢复已经做完
    real = skill_stats._current_id
    stale = [True]

    async def _stale_route(session, skill_id, repo_id):
        if stale and repo_id == 7 and skill_id == f"{CO}/memo":
            stale.clear()  # 只有改道那一次是旧结果
            return f"{skill_stats.PARKED_PREFIX}archived-7"
        return await real(session, skill_id, repo_id)

    await arc_api.restore_archived(7, _access(g), s)
    monkeypatch.setattr(skill_stats, "_current_id", _stale_route)
    await skill_stats.record_call(s, f"{CO}/memo", repo_id=7)
    monkeypatch.setattr(skill_stats, "_current_id", real)
    assert (await skill_stats.call_counts(s, [f"{CO}/memo"]))[f"{CO}/memo"] == 1


async def test_hard_delete_clears_name_keyed_stats(env, monkeypatch):
    s, g = env.session, env.gitea
    monkeypatch.setattr(settings, "skill_archive_days", 0.0)
    await _company_skill(env)
    await skill_stats.record_call(s, f"{CO}/memo")
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    assert (await skill_stats.call_counts(s, [f"{CO}/memo"])).get(f"{CO}/memo", 0) == 0


async def test_sqlite_upgrade_backfills_archive_owner_origin(tmp_path, monkeypatch):
    from sqlalchemy.ext.asyncio import create_async_engine as _cae

    url = f"sqlite+aiosqlite:///{tmp_path}/old.db"
    eng = _cae(url)
    async with eng.begin() as conn:
        await conn.exec_driver_sql(
            "CREATE TABLE skill_archives (repo_id BIGINT PRIMARY KEY, org TEXT NOT NULL, owner_gitea_id BIGINT, "
            "skill_name TEXT NOT NULL, repo_name TEXT NOT NULL, state TEXT NOT NULL, collaborators TEXT NOT NULL, "
            "owner_user_id TEXT, archived_by TEXT NOT NULL, archived_at TEXT NOT NULL)"
        )
        await conn.exec_driver_sql(
            "INSERT INTO skill_archives VALUES (7, 'org-o28', 1, 'memo', 'skill--memo', 'archived', '[]', 'u1', 'u1', 'x')"
        )
        await conn.exec_driver_sql(
            "CREATE TABLE skill_owners (id INTEGER PRIMARY KEY, repo_id BIGINT NOT NULL, skill_org TEXT NOT NULL, "
            "skill_name TEXT NOT NULL, owner_user_id TEXT NOT NULL, origin TEXT NOT NULL, created_at TEXT NOT NULL, "
            "UNIQUE (skill_org, skill_name))"
        )
        await conn.exec_driver_sql(
            "INSERT INTO skill_owners VALUES (1, 7, 'org-o28', 'memo', 'u1', 'transfer:;write:u2', 'x')"
        )
    monkeypatch.setattr(database, "engine", eng)
    monkeypatch.setattr(database, "database_url", url)
    await database.init_db()
    async with eng.connect() as conn:
        origin = (await conn.exec_driver_sql("SELECT owner_origin FROM skill_archives WHERE repo_id = 7")).scalar()
    await eng.dispose()
    assert origin == "transfer:;write:u2"


async def test_parked_recent_keeps_the_real_org_label(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    await skill_stats.record_recent(s, "u1", f"{CO}/memo", "备忘", "验证公司甲", repo_id=7)
    _where.update({"u1": CO, "u2": CO, "u3": CO})
    await arc_api.restore_archived(7, _access(g), s)
    assert [r["org_display"] for r in await skill_stats.recent_skills(s, "u1", 10)] == ["验证公司甲"]


async def test_purge_drops_parked_stats(env):
    s, g = env.session, env.gitea
    await _company_skill(env)
    await skill_stats.record_call(s, f"{CO}/memo")
    await skills_api.delete_skill(CO, "memo", _access(g), s)
    await _age(s, 7, 31)
    await arc.sweep_once()
    async with database.async_session_factory() as fresh:
        assert await skill_stats.total_calls(fresh) == 0


async def test_sweeper_leaves_legacy_records_when_several_archives_share_the_path(env):
    s = env.session
    await _legacy_archive(env)
    # 升级前同名删了重建又删：同一原路径两条归档
    s.add(SkillArchive(repo_id=55, org=CO, skill_name="memo", repo_name="skill--memo", state=arc.ARCHIVED,
                       collaborators="[]", owner_user_id="u2", archived_by="u2"))
    await s.commit()
    await arc.sweep_once()
    async with database.async_session_factory() as fresh:
        assert [sh.skill_org for sh in (await fresh.exec(select(SkillShare))).all()] == [CO]

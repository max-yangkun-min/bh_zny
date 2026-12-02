"""P3 生命周期：owner 离开公司（没分享过的搬回、分享过的留公司待处理 + 送副本）、Team 解散。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from blade_hub import database, skill_aliases, skill_lifecycle as lc
from blade_hub.auth import bo_directory
from blade_hub.auth.bo_directory import Memberships
from blade_hub.config import settings
from blade_hub.gitea.errors import GiteaError, GiteaNotFound
from blade_hub.gitea.models import GiteaRepo
from blade_hub.routers import skill_sharing as sharing_api
from blade_hub.skill_acl_models import SkillAlias, SkillArchive, SkillAudit, SkillDeparture, SkillOwner, SkillScope
from blade_hub.skill_share_models import SkillShare
from blade_hub.skill_stats_models import SkillCallDaily, SkillUserRecent

CO = "org-o28"


def _repo(rid: int, owner: str, name: str, *, fork_of: GiteaRepo | None = None) -> GiteaRepo:
    return GiteaRepo.model_validate({
        "id": rid, "name": name, "full_name": f"{owner}/{name}", "private": True,
        "owner": {"login": owner, "id": 1}, "fork": fork_of is not None,
        "parent": fork_of.model_dump() if fork_of is not None else None,
    })


class _Gitea:
    """按 (owner, name) 存仓库；transfer / fork 照 Gitea 的语义改这张表。"""

    def __init__(self):
        self.repos: dict[tuple[str, str], GiteaRepo] = {}
        self.collabs: dict[tuple[str, str], set[str]] = {}
        self.next_id = 1000
        self.calls: list[tuple] = []
        self.fail_transfers = 0
        self.orgs: set[str] = set()
        self.stage_owner_is_admin = True

    def add(self, repo: GiteaRepo, collaborators=()):
        self.repos[(repo.owner_login.lower(), repo.name.lower())] = repo
        self.collabs[(repo.owner_login.lower(), repo.name.lower())] = set(collaborators)

    async def get_repo(self, owner, name, *, token):
        return self.repos.get((owner.lower(), name.lower()))

    async def list_collaborators(self, owner, name, *, token):
        return [SimpleNamespace(login=u) for u in self.collabs.get((owner.lower(), name.lower()), ())]

    async def is_collaborator(self, owner, name, user, *, token):
        return user in self.collabs.get((owner.lower(), name.lower()), set())

    async def remove_collaborator(self, owner, name, user, *, token):
        self.calls.append(("uncollab", owner, name, user))
        self.collabs.get((owner.lower(), name.lower()), set()).discard(user)

    async def list_repos_in_org(self, org, *, token, page=1, limit=50):
        rows = [r for (o, _), r in self.repos.items() if o == org.lower()]
        return rows[(page - 1) * limit: page * limit]

    async def transfer_repo(self, owner, name, *, new_owner, token):
        self.calls.append(("transfer", owner, name, new_owner))
        if self.fail_transfers:
            self.fail_transfers -= 1
            raise GiteaError(502, "boom")
        r = self.repos.pop((owner.lower(), name.lower()))
        self.collabs.pop((owner.lower(), name.lower()), None)
        moved = _repo(r.id, new_owner, r.name, fork_of=r.parent)
        self.add(moved)

    async def get_org(self, name, *, token):
        return SimpleNamespace(username=name) if name in self.orgs else None

    async def create_org(self, name, *, token, **kw):
        self.calls.append(("create_org", name, kw.get("visibility")))
        self.orgs.add(name)

    async def find_team_id(self, org, name, *, token):
        return 1 if org in self.orgs else None

    async def list_org_teams(self, org, *, token):
        return [{"id": 1, "name": "Owners"}] if org in self.orgs else []

    async def list_team_members(self, team_id, *, token):
        return [SimpleNamespace(is_admin=self.stage_owner_is_admin)]

    async def fork_repo(self, owner, name, *, token, organization=None, fork_name=None):
        self.calls.append(("fork", owner, name, organization, fork_name))
        if organization and organization.lower() == owner.lower():
            raise GiteaError(409, "fork into same owner is not allowed")  # Gitea 默认
        parent = self.repos[(owner.lower(), name.lower())]
        self.next_id += 1
        copy = _repo(self.next_id, organization, fork_name or name, fork_of=parent)
        self.add(copy)
        return copy

    async def update_repo(self, owner, name, *, token, new_name=None, **kw):
        self.calls.append(("update", owner, name, new_name, kw))
        if new_name:
            r = self.repos.pop((owner.lower(), name.lower()))
            self.add(_repo(r.id, owner, new_name, fork_of=r.parent))


@pytest.fixture
async def env(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[
            t.__table__ for t in (SkillAlias, SkillArchive, SkillAudit, SkillDeparture, SkillOwner, SkillScope, SkillShare,
                                  SkillCallDaily, SkillUserRecent)
        ])
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(database, "async_session_factory", factory)
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    g = _Gitea()
    monkeypatch.setattr("blade_hub.gitea.runtime.get_gitea_client", lambda: g)
    udb = SimpleNamespace(
        get_gitea_username=lambda uid: {"u1": "zhang", "u2": "li"}.get(uid),
        get_provider_sub=lambda uid: f"sub-{uid}",
        usernames_by_ids=lambda ids: {i: {"u1": "zhang"}.get(i, i) for i in ids},
    )
    monkeypatch.setattr(lc, "get_user_db", lambda: udb)
    monkeypatch.setattr(sharing_api, "get_user_db", lambda: udb)
    skill_aliases._cache.clear()
    skill_aliases._occupied.clear()
    async with factory() as s:
        yield SimpleNamespace(session=s, gitea=g, factory=factory)
    await engine.dispose()


async def _own(s, repo: GiteaRepo, uid="u1", name=None):
    s.add(SkillOwner(repo_id=repo.id, skill_org=CO, skill_name=name or repo.name.removeprefix("skill--"),
                     owner_user_id=uid, origin="org"))
    await s.commit()


async def _rows(s, model):
    return (await s.exec(select(model))).all()


async def test_unshared_skill_moves_back_to_personal_with_alias(env):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang"})
    await _own(s, r)

    await lc.handle_departure("u1", [CO])

    moved = await g.get_repo("zhang", "skill--memo", token="x")
    assert moved is not None and moved.id == 7
    assert await g.get_repo(CO, "skill--memo", token="x") is None
    assert await _rows(s, SkillOwner) == []  # 个人名下不登记
    alias = (await _rows(s, SkillAlias))[0]
    assert (alias.old_org, alias.old_name, alias.new_org, alias.target_repo_id) == (CO, "memo", "zhang", 7)
    assert [a.action for a in await _rows(s, SkillAudit)] == ["skill.leave.return"]
    assert await _rows(s, SkillDeparture) == []


async def test_shared_skill_stays_pending_and_copy_is_delivered(env):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang"})
    await _own(s, r)
    s.add(SkillScope(repo_id=7, skill_org=CO, skill_name="memo", scope_type="org", scope_id="o28",
                     permission="read", granted_by="u1"))
    await s.commit()

    await lc.handle_departure("u1", [CO])

    # 原件留在公司，谁都不是 owner；他的协作者位收掉
    assert (await g.get_repo(CO, "skill--memo", token="x")).id == 7
    owner = (await _rows(s, SkillOwner))[0]
    assert owner.owner_user_id == "departed:u1"
    assert "zhang" not in g.collabs[(CO, "skill--memo")]
    # 副本：admin token 先 fork 进公司再 transfer 给他，私有
    copy = await g.get_repo("zhang", "skill--memo", token="x")
    assert copy is not None and copy.id != 7 and copy.parent.id == 7
    dep = (await _rows(s, SkillDeparture))[0]
    assert dep.copied and dep.former_owner_user_id == "u1"
    actions = [a.action for a in await _rows(s, SkillAudit)]
    assert actions == ["skill.leave.pending", "skill.leave.copy"]
    # 收协作者位在送副本之前（不需要他还能读原件）
    order = [c[0] for c in g.calls]
    assert order.index("uncollab") < order.index("fork")


async def test_other_collaborator_counts_as_shared(env):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang", "wang"})
    await _own(s, r)
    await lc.handle_departure("u1", [CO])
    assert (await _rows(s, SkillOwner))[0].owner_user_id == "departed:u1"


async def test_name_taken_in_personal_space_keeps_original_and_copies_under_new_name(env):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang"})
    g.add(_repo(50, "zhang", "skill--memo"))  # 他名下已有同名的
    await _own(s, r)

    await lc.handle_departure("u1", [CO])

    assert (await _rows(s, SkillOwner))[0].owner_user_id == "departed:u1"
    assert (await g.get_repo("zhang", "skill--memo", token="x")).id == 50  # 他自己的不动
    copy = await g.get_repo("zhang", "skill--memo-copy", token="x")
    assert copy is not None and copy.parent.id == 7


async def test_rerun_is_idempotent(env):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang", "wang"})
    await _own(s, r)
    await lc.handle_departure("u1", [CO])
    forks = [c for c in g.calls if c[0] == "fork"]
    await lc.handle_departure("u1", [CO])
    assert [c for c in g.calls if c[0] == "fork"] == forks
    assert len(await _rows(s, SkillDeparture)) == 1


async def test_copy_resumes_after_transfer_failed(env):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang", "wang"})
    await _own(s, r)
    g.fail_transfers = 2  # 这一轮里的两次尝试都失败
    await lc.handle_departure("u1", [CO])
    dep = (await _rows(s, SkillDeparture))[0]
    assert not dep.copied
    temp = await g.get_repo(lc.STAGING_ORG, dep.copy_temp, token="x")
    assert dep.copy_temp == "skill--memo-leave-7"
    assert temp is not None and temp.parent.id == 7  # 临时副本留在中转 org

    await lc.handle_departure("u1", [])  # 下一轮：只续送副本
    await s.refresh(dep)
    assert dep.copied
    assert len([c for c in g.calls if c[0] == "fork"]) == 1  # 没有再 fork 一次
    assert (await g.get_repo("zhang", "skill--memo", token="x")).parent.id == 7


async def test_only_writer_skills_are_untouched_but_collaborator_removed(env):
    s, g = env.session, env.gitea
    theirs = _repo(8, CO, "skill--other")
    g.add(theirs, collaborators={"li", "zhang"})  # 他只是可写协作者
    await _own(s, theirs, uid="u2")
    await lc.handle_departure("u1", [CO])
    assert (await _rows(s, SkillOwner))[0].owner_user_id == "u2"
    assert "zhang" not in g.collabs[(CO, "skill--other")]
    assert "li" in g.collabs[(CO, "skill--other")]


async def test_check_user_does_nothing_when_bo_cannot_answer(env, monkeypatch):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang"})
    await _own(s, r)
    monkeypatch.setattr(bo_directory, "directory_enabled", lambda: True)

    async def _down(sub, **_):
        raise bo_directory.DirectoryUnavailable

    monkeypatch.setattr(bo_directory, "get_memberships_checked", _down)
    await lc.check_user("u1", extra_orgs={CO})
    assert (await _rows(s, SkillOwner))[0].owner_user_id == "u1"

    async def _unknown(sub, **_):
        return None  # bo 不认识这个人：也不能当离职

    monkeypatch.setattr(bo_directory, "get_memberships_checked", _unknown)
    await lc.check_user("u1", extra_orgs={CO})
    assert (await _rows(s, SkillOwner))[0].owner_user_id == "u1"


def _member(org_id: str) -> Memberships:
    return Memberships(sub="s", pool_id="p", org_id=org_id, user_type="org" if org_id else "individual",
                       status="active", teams=(), assignments=())


async def test_check_user_acts_only_on_companies_he_left(env, monkeypatch):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang"})
    await _own(s, r)
    monkeypatch.setattr(bo_directory, "directory_enabled", lambda: True)
    now = {"org": "o28"}

    async def _m(sub, **_):
        return _member(now["org"])

    monkeypatch.setattr(bo_directory, "get_memberships_checked", _m)
    await lc.check_user("u1")
    assert (await _rows(s, SkillOwner))[0].owner_user_id == "u1"  # 还在 o28

    now["org"] = "o99"  # 调去别家
    await lc.check_user("u1")
    assert await _rows(s, SkillOwner) == []
    assert (await g.get_repo("zhang", "skill--memo", token="x")).id == 7


async def test_dissolved_team_scope_rows_are_removed(env, monkeypatch):
    s = env.session
    for tid in ("t-keep", "t-gone"):
        s.add(SkillScope(repo_id=7, skill_org=CO, skill_name="memo", scope_type="team", scope_id=tid,
                         permission="read", granted_by="u1"))
    s.add(SkillScope(repo_id=7, skill_org=CO, skill_name="memo", scope_type="org", scope_id="o28",
                     permission="read", granted_by="u1"))
    await s.commit()
    asked = []

    async def _gone(org_id, **_):
        asked.append(org_id)
        return {"t-gone"}

    monkeypatch.setattr(bo_directory, "dissolved_team_ids", _gone)
    assert await lc.sweep_dissolved_teams(s) == 1
    assert asked == ["o28"]
    left = sorted(r.scope_id for r in await _rows(s, SkillScope))
    assert left == ["o28", "t-keep"]
    assert [a.action for a in await _rows(s, SkillAudit)] == ["skill.scope.team_dissolved"]

    async def _unknown(org_id, **_):
        return None

    monkeypatch.setattr(bo_directory, "dissolved_team_ids", _unknown)
    assert await lc.sweep_dissolved_teams(s) == 0


async def test_pending_list_shows_only_unhandled_for_org_admin(env, monkeypatch):
    s = env.session
    for rid, owner in ((7, "departed:u1"), (8, "u3")):  # 8 已被转让给 u3
        s.add(SkillOwner(repo_id=rid, skill_org=CO, skill_name=f"s{rid}", owner_user_id=owner, origin="org"))
        s.add(SkillDeparture(repo_id=rid, company_org=CO, skill_name=f"s{rid}", former_owner_user_id="u1", copied=True))
    await s.commit()

    async def _admin(access, *, fresh):
        return CO

    monkeypatch.setattr(sharing_api.skill_authz, "require_org_admin", _admin)
    out = await sharing_api.list_pending(access=SimpleNamespace(), session=s)
    assert [(e.skill_id, e.former_owner) for e in out.entries] == [(f"{CO}/s7", "zhang")]

    async def _deny(access, *, fresh):
        raise HTTPException(status_code=403, detail="只有组织管理员可以查看")

    monkeypatch.setattr(sharing_api.skill_authz, "require_org_admin", _deny)
    with pytest.raises(HTTPException) as exc:
        await sharing_api.list_pending(access=SimpleNamespace(), session=s)
    assert exc.value.status_code == 403


async def test_company_overview_lists_every_company_skill_with_owner_and_scopes(env, monkeypatch):
    s, g = env.session, env.gitea
    for rid, name in ((7, "skill--memo"), (8, "skill--left"), (9, "skill--old"), (10, "software-x")):
        g.add(_repo(rid, CO, name))
    s.add(SkillOwner(repo_id=7, skill_org=CO, skill_name="memo", owner_user_id="u1", origin="org"))
    s.add(SkillOwner(repo_id=8, skill_org=CO, skill_name="left", owner_user_id="departed:u1", origin="org"))
    s.add(SkillScope(repo_id=7, skill_org=CO, skill_name="memo", scope_type="team", scope_id="t1",
                     permission="write", granted_by="u1"))
    s.add(SkillScope(repo_id=7, skill_org=CO, skill_name="memo", scope_type="org", scope_id="o28",
                     permission="read", granted_by="u1"))
    await s.commit()

    async def _admin(access, *, fresh):
        return CO

    async def _teams(ids):
        return {"t1": "验证小组"}

    async def _read_token(access, org, *, fresh=False):
        return token["value"]

    token = {"value": None}
    monkeypatch.setattr(sharing_api.skill_authz, "require_org_admin", _admin)
    monkeypatch.setattr(sharing_api.skill_authz, "admin_read_token", _read_token)
    monkeypatch.setattr(sharing_api.bo_directory, "team_names", _teams)
    # bo 没给出有效答复（令牌还写着组织管理员）：不能拿 admin token 列全公司
    with pytest.raises(HTTPException) as exc:
        await sharing_api.company_overview(access=SimpleNamespace(client=g), session=s)
    assert exc.value.status_code == 403
    token["value"] = "ADMIN"
    out = await sharing_api.company_overview(access=SimpleNamespace(client=g), session=s)
    by_id = {e.skill_id: e for e in out.entries}
    assert set(by_id) == {f"{CO}/memo", f"{CO}/left", f"{CO}/old"}  # 不是 skill 仓库的不列
    memo = by_id[f"{CO}/memo"]
    assert memo.owner == "zhang" and not memo.owner_left
    assert [(x.scope_type, x.name, x.permission) for x in memo.scopes] == [("org", None, "read"), ("team", "验证小组", "write")]
    assert by_id[f"{CO}/left"].owner == "zhang" and by_id[f"{CO}/left"].owner_left
    assert by_id[f"{CO}/old"].owner is None and by_id[f"{CO}/old"].scopes == []

    # 翻页中途 Gitea 出错：报错，不能把残缺的清单当成全公司
    async def _boom(org, *, token, page=1, limit=50):
        raise GiteaError(503, "down")

    g.list_repos_in_org = _boom
    with pytest.raises(HTTPException) as exc:
        await sharing_api.company_overview(access=SimpleNamespace(client=g), session=s)
    assert exc.value.status_code == 503


async def test_admin_roles_counts_pending_only_for_org_admins(env, monkeypatch):
    s = env.session
    s.add(SkillOwner(repo_id=7, skill_org=CO, skill_name="s7", owner_user_id="departed:u1", origin="org"))
    s.add(SkillDeparture(repo_id=7, company_org=CO, skill_name="s7", former_owner_user_id="u1", copied=True))
    await s.commit()

    async def _admin(access, *, fresh):
        if not access.tenant.is_org_admin:
            raise HTTPException(status_code=403, detail="denied")
        return CO

    async def _not_curator(access, org=None, *, fresh):
        return False

    async def _not_platform_curator(access):
        return False

    monkeypatch.setattr(sharing_api.skill_authz, "require_org_admin", _admin)
    monkeypatch.setattr(sharing_api.pool_featured, "is_curator", _not_curator)
    monkeypatch.setattr(sharing_api.pool_featured, "is_platform_curator", _not_platform_curator)
    admin = SimpleNamespace(is_authenticated=True, is_admin=False, tenant=SimpleNamespace(org_id="o28", is_org_admin=True))
    out = await sharing_api.admin_roles(access=admin, session=s)
    assert (out.org_admin, out.pool_curator, out.pending) == (True, False, 1)
    member = SimpleNamespace(is_authenticated=True, is_admin=False, tenant=SimpleNamespace(org_id="o28", is_org_admin=False))
    out = await sharing_api.admin_roles(access=member, session=s)
    assert (out.org_admin, out.pool_curator, out.pending) == (False, False, 0)
    out = await sharing_api.admin_roles(access=SimpleNamespace(is_authenticated=False, is_admin=False), session=s)
    assert (out.org_admin, out.pool_curator, out.pending) == (False, False, 0)


async def test_transfer_demotion_maps_departed_placeholder_to_former_owner(monkeypatch):
    seen = []

    async def _step(access, token, repo, uid):
        seen.append(uid)
        return "removed"

    monkeypatch.setattr(sharing_api, "_step_down", _step)
    left, wrote, removed = await sharing_api._demote_all(SimpleNamespace(), "T", None, ["departed:u1", "u1"])
    assert seen == ["u1"] and removed == ["u1"] and left == []


def test_on_tenant_changed_ignores_joining(monkeypatch):
    scheduled = []
    monkeypatch.setattr(lc.asyncio, "ensure_future", lambda coro: scheduled.append(coro) or coro.close())
    lc.on_tenant_changed("u1", None, "o28")  # 个人用户加入公司：不是离开
    lc.on_tenant_changed("u1", "o28", "o28")
    assert scheduled == []


def test_missing_repo_is_not_found_safe():
    # GiteaNotFound 是 GiteaError：_get 把它当"没有"，其它错误当"问不到"
    assert issubclass(GiteaNotFound, GiteaError)


async def test_dissolved_team_ids_reads_deleted_at_across_pages(monkeypatch):
    import httpx

    pages = {
        None: {"items": [{"id": "T-A", "updated_at": "1"}, {"id": "t-b", "deleted_at": "x", "updated_at": "2"}],
               "has_more": True},
        "2": {"items": [{"id": "t-b", "deleted_at": "x", "updated_at": "2"}, {"id": "t-c", "deleted_at": "y", "updated_at": "3"}],
              "has_more": False},
    }

    def handler(req: httpx.Request):
        assert req.url.params["org_id"] == "o28"
        return httpx.Response(200, json=pages[req.url.params.get("updated_since")])

    monkeypatch.setattr(bo_directory, "directory_enabled", lambda: True)
    monkeypatch.setattr(bo_directory, "optional_service_url", lambda name: "http://bo")
    monkeypatch.setattr(bo_directory, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert await bo_directory.dissolved_team_ids("o28") == {"t-b", "t-c"}

    # 404（渠道准入配错时 bo 也这么回）、5xx：一律"问不到"，不能当成全都解散 / 都没解散
    for status in (404, 503):
        monkeypatch.setattr(bo_directory, "_client",
                            lambda status=status: httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(status))))
        assert await bo_directory.dissolved_team_ids("o28") is None


async def test_access_removal_failure_leaves_owner_for_retry(env, monkeypatch):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang", "wang"})
    await _own(s, r)

    async def _fail(owner, name, user, *, token):
        raise GiteaError(502, "boom")

    monkeypatch.setattr(g, "remove_collaborator", _fail)
    await lc.handle_departure("u1", [CO])
    # 访问没收掉：登记不能先改成 departed，否则下一轮对账找不到他
    assert (await _rows(s, SkillOwner))[0].owner_user_id == "u1"
    assert await _rows(s, SkillDeparture) == []


async def test_ever_shared_skill_stays_even_if_all_scopes_revoked(env):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang"})
    await _own(s, r)
    # 分享过、离开前又全撤了：账上没有分享范围，但审计里有成功的分享
    s.add(SkillAudit(actor_user_id="u1", action="skill.scope.grant", result="ok", repo_id=7, skill_org=CO, skill_name="memo"))
    await s.commit()
    await lc.handle_departure("u1", [CO])
    assert (await _rows(s, SkillOwner))[0].owner_user_id == "departed:u1"
    assert (await g.get_repo(CO, "skill--memo", token="x")).id == 7


async def test_failed_share_attempt_does_not_count(env):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang"})
    await _own(s, r)
    s.add(SkillAudit(actor_user_id="u1", action="skill.scope.grant", result="failed", repo_id=7, skill_org=CO, skill_name="memo"))
    await s.commit()
    await lc.handle_departure("u1", [CO])
    assert (await g.get_repo("zhang", "skill--memo", token="x")).id == 7


async def test_disabled_account_counts_as_left(env, monkeypatch):
    monkeypatch.setattr(bo_directory, "directory_enabled", lambda: True)

    async def _m(sub, **_):
        return Memberships(sub="s", pool_id="p", org_id="o28", user_type="org", status="disabled", teams=(), assignments=())

    monkeypatch.setattr(bo_directory, "get_memberships_checked", _m)
    assert await lc.current_company("u1") == ""


async def test_stalled_team_cursor_returns_seen_deletions(monkeypatch):
    import httpx

    page = {"items": [{"id": "t-a", "deleted_at": "x", "updated_at": "1"}], "has_more": True}
    calls = []

    def handler(req: httpx.Request):
        calls.append(req.url.params.get("limit"))
        return httpx.Response(200, json=page)  # 永远同一页：游标推不动

    monkeypatch.setattr(bo_directory, "directory_enabled", lambda: True)
    monkeypatch.setattr(bo_directory, "optional_service_url", lambda name: "http://bo")
    monkeypatch.setattr(bo_directory, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert await bo_directory.dissolved_team_ids("o28") == {"t-a"}
    assert len(calls) == 2 and calls[0] == "2000"


async def test_departure_record_is_reset_for_a_later_owner(env):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"li", "wang"})
    await _own(s, r, uid="u2")  # 转给了 u2
    s.add(SkillDeparture(repo_id=7, company_org=CO, skill_name="memo", former_owner_user_id="u1",
                         copy_name="skill--memo", copied=True))
    await s.commit()
    await lc.handle_departure("u2", [CO])  # u2 也走了
    dep = (await _rows(s, SkillDeparture))[0]
    assert dep.former_owner_user_id == "u2" and dep.copied
    assert (await g.get_repo("li", "skill--memo", token="x")).parent.id == 7  # 副本送给了 u2


async def test_copy_name_falls_back_when_ten_names_taken(env):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang", "wang"})
    await _own(s, r)
    names = ["skill--memo", "skill--memo-copy", *(f"skill--memo-copy-{i}" for i in range(2, 10))]
    for i, n in enumerate(names):
        g.add(_repo(500 + i, "zhang", n))
    await lc.handle_departure("u1", [CO])
    dep = (await _rows(s, SkillDeparture))[0]
    assert dep.copied and dep.copy_name == "skill--memo-copy-r7"


async def test_reconcile_revokes_transfer_grants_but_keeps_legacy_p2p_shares(env, monkeypatch):
    s, g = env.session, env.gitea
    shared = _repo(7, CO, "skill--memo")
    transferred = _repo(8, CO, "skill--other")
    g.add(shared, collaborators={"zhang", "li"})
    g.add(transferred, collaborators={"li"})
    # u2 是 7 的老点对点分享接收者（迁入公司时带过来的，可能本来就是别家公司的人）；
    # 8 被 u3 接手、u2 作为前任降成了可写
    s.add(SkillShare(skill_org=CO, skill_name="memo", sharer_user_id="u1", recipient_user_id="u2"))
    s.add(SkillOwner(repo_id=8, skill_org=CO, skill_name="other", owner_user_id="u3", origin="transfer;write:u2"))
    await _own(s, shared)
    monkeypatch.setattr(bo_directory, "directory_enabled", lambda: True)
    where = {"sub-u1": "o28", "sub-u2": "o99", "sub-u3": "o28"}

    async def _m(sub, **_):
        return _member(where[sub])

    async def _no_teams(org_id, **_):
        return set()

    monkeypatch.setattr(bo_directory, "get_memberships_checked", _m)
    monkeypatch.setattr(bo_directory, "dissolved_team_ids", _no_teams)
    await lc.reconcile_once()
    assert "li" not in g.collabs[(CO, "skill--other")]  # 转让留下的可写位收掉
    assert "li" in g.collabs[(CO, "skill--memo")]  # 老点对点分享不动
    assert len(await _rows(s, SkillShare)) == 1


async def test_stats_move_failure_is_retried_next_round(env, monkeypatch):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang"})
    await _own(s, r)
    calls = []

    async def _boom(session, old, new, display=""):
        calls.append((old, new))
        if len(calls) == 1:
            raise RuntimeError("db hiccup")

    monkeypatch.setattr(lc.skill_stats, "move_skill_id", _boom)
    await lc.handle_departure("u1", [CO])
    assert (await g.get_repo("zhang", "skill--memo", token="x")).id == 7  # 已经搬了
    assert len(await _rows(s, SkillOwner)) == 1  # 登记留着，下一轮能认出来
    await lc.handle_departure("u1", [CO])
    assert await _rows(s, SkillOwner) == []
    assert calls == [(f"{CO}/memo", "zhang/memo")] * 2
    assert [a.action for a in await _rows(s, SkillAudit)] == ["skill.leave.return"]


def test_origin_grantees_parsing():
    assert lc._origin_grantees("transfer:u1;pending:u2,gitea:x;write:u3") == ["u1", "u2", "u3"]
    assert lc._origin_grantees("transfer") == []
    assert lc._origin_grantees("org") == []


async def test_temp_name_collision_picks_another(env):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang", "wang"})
    g.orgs.add(lc.STAGING_ORG)
    g.add(_repo(600, lc.STAGING_ORG, "skill--memo-leave-7"))  # 中转 org 里有个不相干的同名仓库
    await _own(s, r)
    await lc.handle_departure("u1", [CO])
    dep = (await _rows(s, SkillDeparture))[0]
    # 同一轮里续送那一步就换了新临时名送到
    assert dep.copy_temp.startswith("skill--memo-leave-7-") and dep.copied
    assert (await g.get_repo("zhang", "skill--memo", token="x")).parent.id == 7
    assert (await g.get_repo(lc.STAGING_ORG, "skill--memo-leave-7", token="x")).id == 600  # 不相干的那个没动


async def test_owner_elsewhere_still_loses_stale_direct_grant(env, monkeypatch):
    s, g = env.session, env.gitea
    g.add(_repo(8, CO, "skill--other"), collaborators={"li"})
    s.add(SkillOwner(repo_id=8, skill_org=CO, skill_name="other", owner_user_id="u3", origin="transfer;write:u2"))
    s.add(SkillOwner(repo_id=9, skill_org="org-o99", skill_name="new", owner_user_id="u2", origin="org"))  # u2 在新公司有 skill
    g.add(_repo(9, "org-o99", "skill--new"), collaborators={"li"})
    await s.commit()
    monkeypatch.setattr(bo_directory, "directory_enabled", lambda: True)
    where = {"sub-u2": "o99", "sub-u3": "o28"}

    async def _m(sub, **_):
        return _member(where[sub])

    async def _no_teams(org_id, **_):
        return set()

    monkeypatch.setattr(bo_directory, "get_memberships_checked", _m)
    monkeypatch.setattr(bo_directory, "dissolved_team_ids", _no_teams)
    await lc.reconcile_once()
    assert "li" not in g.collabs[(CO, "skill--other")]
    assert "li" in g.collabs[("org-o99", "skill--new")]



async def test_staging_org_hijacked_means_no_copy(env):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang", "wang"})
    await _own(s, r)
    g.orgs.add(lc.STAGING_ORG)
    g.stage_owner_is_admin = False  # 有人抢注了中转 org
    await lc.handle_departure("u1", [CO])
    dep = (await _rows(s, SkillDeparture))[0]
    assert not dep.copied
    assert not [c for c in g.calls if c[0] == "fork"]  # 绝不 fork 到别人手里


async def test_same_owner_departing_again_gets_fresh_copy(env):
    s, g = env.session, env.gitea
    r = _repo(7, CO, "skill--memo")
    g.add(r, collaborators={"zhang", "wang"})
    await _own(s, r)  # 回来后被转回给他，现在又走了
    s.add(SkillDeparture(repo_id=7, company_org=CO, skill_name="memo", former_owner_user_id="u1",
                         copy_name="skill--memo-old", copy_temp="t-old", copied=True, created_at="2026-01-01"))
    await s.commit()
    await lc.handle_departure("u1", [CO])
    dep = (await _rows(s, SkillDeparture))[0]
    assert dep.copied and dep.copy_name == "skill--memo" and dep.created_at != "2026-01-01"


async def test_org_sweep_keeps_grandfathered_p2p_share(env):
    s, g = env.session, env.gitea
    mine = _repo(7, CO, "skill--memo")
    gift = _repo(8, CO, "skill--gift")
    g.add(mine, collaborators={"zhang"})
    g.add(gift, collaborators={"zhang"})  # 别人的老点对点分享给了他
    other = _repo(9, CO, "skill--x")
    g.add(other, collaborators={"zhang"})  # 没有任何记录的直接协作者位
    s.add(SkillShare(skill_org=CO, skill_name="gift", sharer_user_id="u2", recipient_user_id="u1"))
    await _own(s, mine)
    await lc.handle_departure("u1", [CO])
    assert "zhang" in g.collabs[(CO, "skill--gift")]
    assert "zhang" not in g.collabs[(CO, "skill--x")]

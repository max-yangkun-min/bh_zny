"""P2：列表按页签由后端筛（issue #297）。"""

from __future__ import annotations

from types import SimpleNamespace

from fastapi import Response
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from blade_hub.gitea import service as gitea_service
from blade_hub.gitea.access import SkillsAccess, Tenant
from blade_hub.gitea.models import GiteaPermissions, GiteaRepo, GiteaUser
from blade_hub import skill_owners
from blade_hub.routers import skills
from blade_hub.skill_acl_models import SkillOwner


def _repo(rid, owner, name, admin=False):
    return GiteaRepo(
        id=rid, name=f"skill--{name}", full_name=f"{owner}/skill--{name}", description=name, topics=[],
        owner=GiteaUser(id=rid + 1000, login=owner),
        permissions=GiteaPermissions(admin=admin, push=admin, pull=True),
    )


fetched: list = []

# 后端给出的顺序：精选在前、个人 / 公司的在后——个人的排在第 1000 条之后就是 #297 的成因
REPOS = (
    [_repo(i, "pool-p1", f"f{i}") for i in range(1, 4)]
    + [_repo(10, "alice", "mine-personal"), _repo(11, "org-o28", "mine-company", admin=True)]
    + [_repo(12, "org-o28", "colleagues", admin=False), _repo(13, "org-o28", "recorded-not-mine", admin=True)]
    + [_repo(14, "pool-p1", "curated-by-me", admin=True)]
)


def test_repo_tab_matches_the_flags_the_frontend_groups_by():
    owners = {13: False}
    for r in REPOS:
        tab = gitea_service.repo_tab(r, gitea_username="alice", pool_orgs=["pool-p1"], owners=owners)
        s = gitea_service.repo_to_summary(
            r, topics=[], gitea_username="alice", starred_repo_ids=None, pool_orgs=["pool-p1"], owners=owners
        )
        assert tab == ("mine" if s.is_owner else "featured" if s.is_preset else "shared"), r.name
    tabs = {r.id: gitea_service.repo_tab(r, gitea_username="alice", pool_orgs=["pool-p1"], owners=owners) for r in REPOS}
    assert tabs == {1: "featured", 2: "featured", 3: "featured", 10: "mine", 11: "mine", 12: "shared", 13: "shared", 14: "featured"}


async def _list(monkeypatch, *, username="alice", shared=(), client=None, **kw):
    async def _fetch(access, *, org, preset_orgs):
        fetched.append(org)
        return [r for r in REPOS if org is None or r.owner_login == org]

    async def _presets(access):
        return ["pool-p1"]

    async def _none(*a, **k):
        return None

    async def _empty(*a, **k):
        return list(shared)

    async def _owners(access, session, repos):
        seen.append(len(repos))
        return {13: False}

    async def _counts(session, ids):
        return {}

    seen: list[int] = []
    fetched.clear()
    monkeypatch.setattr(skills, "fetch_repos_for_listing", _fetch)
    monkeypatch.setattr(skills, "_skill_presets_for", _presets)
    monkeypatch.setattr(skills, "_maybe_starred_ids", _none)
    monkeypatch.setattr(skills, "_shared_to_me_repos", _empty)
    monkeypatch.setattr(skills, "_owners_for", _owners)
    monkeypatch.setattr(skills.skill_stats, "call_counts", _counts)
    monkeypatch.setattr(gitea_service, "preset_skill_rank", lambda: {})
    user = SimpleNamespace(id="u1") if username else None
    access = SkillsAccess(client, "PAT", user, username, False, Tenant(pool_id="p1", org_id="o28"))
    kw = {"offset": 0, "limit": 100, "org": None, "tab": None} | kw
    resp = await skills.list_skills(Response(), access=access, session=None, **kw)
    return resp, seen


async def test_tab_is_filtered_before_paging(monkeypatch):
    # 每页只给 2 条，检查页签在排序及切页以前生效。
    resp, _ = await _list(monkeypatch, limit=2)
    assert [s.id for s in resp.skills] == ["alice/mine-personal", "org-o28/colleagues"] and resp.total == 8

    resp, seen = await _list(monkeypatch, tab="mine", limit=2)
    assert [s.id for s in resp.skills] == ["alice/mine-personal", "org-o28/mine-company"] and resp.total == 2
    assert seen == [8]  # owner 要对全量判，不能只判这一页

    resp, _ = await _list(monkeypatch, tab="shared", limit=1, offset=1)
    assert [s.id for s in resp.skills] == ["org-o28/recorded-not-mine"] and resp.total == 2

    resp, _ = await _list(monkeypatch, tab="featured")
    assert [s.id for s in resp.skills] == ["pool-p1/curated-by-me", "pool-p1/f1", "pool-p1/f2", "pool-p1/f3"]
    assert all(s.is_preset and not s.is_owner for s in resp.skills)


async def test_tab_with_org_anonymous_and_shared_injection(monkeypatch):
    # org 先收窄取数，再按页签筛
    resp, _ = await _list(monkeypatch, tab="shared", org="org-o28")
    assert [s.id for s in resp.skills] == ["org-o28/colleagues", "org-o28/recorded-not-mine"] and fetched == ["org-o28"]
    resp, _ = await _list(monkeypatch, tab="mine", org="pool-p1")
    assert resp.skills == [] and resp.total == 0

    # 匿名没有"我的"；其余照常归类
    resp, _ = await _list(monkeypatch, username=None, tab="mine")
    assert resp.skills == [] and resp.total == 0
    assert gitea_service.repo_tab(REPOS[3], gitea_username=None, pool_orgs=["pool-p1"]) == "shared"
    assert gitea_service.repo_tab(REPOS[0], gitea_username=None, pool_orgs=["POOL-P1"]) == "featured"  # 大小写

    # 点对点分享给我的落在「组织」，带分享人
    p2p = _repo(20, "bob", "from-bob")
    resp, _ = await _list(monkeypatch, tab="shared", shared=[(p2p, "bob")])
    assert ("bob/from-bob", "bob") in [(s.id, s.shared_by) for s in resp.skills] and resp.total == 3
    resp, _ = await _list(monkeypatch, tab="featured", shared=[(p2p, "bob")])
    assert "bob/from-bob" not in [s.id for s in resp.skills]


async def test_owner_lookup_handles_more_ids_than_one_query_takes():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[SkillOwner.__table__])
    async with AsyncSession(engine, expire_on_commit=False) as s:
        await skill_owners.record(s, 3, "org-o28", "a", "u1", "org")
        await skill_owners.record(s, 1200, "org-o28", "b", "u2", "org")
        assert await skill_owners.mine(s, range(1, 1300), "u1") == {3: True, 1200: False}
        assert await skill_owners.mine(s, [], "u1") == {}
    await engine.dispose()


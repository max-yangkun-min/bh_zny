from types import SimpleNamespace

import pytest
from fastapi import Response
from sqlalchemy import event
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from blade_hub.gitea.access import SkillsAccess, Tenant
from blade_hub.gitea.models import GiteaPermissions, GiteaRepo, GiteaUser
from blade_hub.routers import skills
from blade_hub.skill_acl_models import CompanyPresetPolicy, SkillScope


def repo(rid):
    return GiteaRepo(id=rid, name=f"skill--item-{rid}", full_name=f"org-c1/skill--item-{rid}",
                     description="分享筛选验收", topics=[], owner=GiteaUser(id=1, login="org-c1"),
                     permissions=GiteaPermissions(pull=True))


def scope(rid, kind, target):
    return SkillScope(repo_id=rid, skill_org="org-c1", skill_name=f"item-{rid}",
                      scope_type=kind, scope_id=target, permission="read", granted_by="owner")


@pytest.fixture
async def env(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[SkillScope.__table__, CompanyPresetPolicy.__table__])
    async with AsyncSession(engine, expire_on_commit=False) as session:
        access = SkillsAccess(SimpleNamespace(), "PAT", SimpleNamespace(id="u1"), "reader", False,
                              Tenant(pool_id="p1", org_id="c1"))
        async def member(*a, **kw):
            return SimpleNamespace(org_id="c1", team_ids=frozenset(["t1"]))
        monkeypatch.setattr(skills.skill_authz, "member", member)
        yield session, access
    await engine.dispose()


async def test_sources_keep_overlapping_grants_and_exclude_other_teams_and_companies(env):
    session, access = env
    session.add_all([scope(1, "org", "c1"), scope(1, "team", "t1"), scope(2, "team", "t2"),
                     scope(3, "org", "c2"), scope(4, "team", "t1")])
    await session.commit()
    got = await skills._share_sources(access, session, [repo(i) for i in range(1, 5)], {1, 4})
    assert got == {1: ["company", "team", "direct"], 4: ["team", "direct"]}
    assert 2 not in got and 3 not in got  # 仅管理员可见/其他范围不被错误标为所在小组或全公司


async def test_sources_use_current_membership_instead_of_old_company_claim(env, monkeypatch):
    session, access = env
    session.add_all([scope(1, "org", "c1"), scope(2, "org", "c2"), scope(3, "team", "t1")])
    await session.commit()
    async def moved(*a, **kw):
        return SimpleNamespace(org_id="c2", team_ids=frozenset())
    monkeypatch.setattr(skills.skill_authz, "member", moved)
    assert await skills._share_sources(access, session, [repo(1), repo(2), repo(3)]) == {2: ["company"]}


@pytest.mark.parametrize("source", ["company", "team", "direct"])
async def test_source_filter_precedes_list_pagination_and_search_limit(env, monkeypatch, source):
    session, access = env
    candidates = [repo(i) for i in range(1, 12)]
    if source != "direct":
        session.add_all([scope(i, "org" if source == "company" else "team", "c1" if source == "company" else "t1")
                         for i in (10, 11)])
        await session.commit()
    async def fetch(*a, **kw): return list(candidates)
    async def presets(*a, **kw): return ["pool-p1"]
    async def shared(*a, **kw): return [(repo(10), "sender"), (repo(11), "sender")] if source == "direct" else []
    async def owners(*a, **kw): return {}
    async def stars(*a, **kw): return set()
    async def admin(*a, **kw): return set()
    async def counts(*a, **kw): return {}
    monkeypatch.setattr(skills, "fetch_repos_for_listing", fetch)
    monkeypatch.setattr(skills, "_skill_presets_for", presets)
    monkeypatch.setattr(skills, "_shared_to_me_repos", shared)
    monkeypatch.setattr(skills, "_owners_for", owners)
    monkeypatch.setattr(skills, "_maybe_starred_ids", stars)
    monkeypatch.setattr(skills, "_company_repos_for_org_admin", admin)
    monkeypatch.setattr(skills.skill_stats, "call_counts", counts)
    monkeypatch.setattr(skills.gitea_service, "preset_skill_rank", lambda: {})
    got = await skills.list_skills(Response(), offset=0, limit=1, org=None, tab="shared", share_source=source,
                                   access=access, session=session)
    assert got.total == 2 and len(got.skills) == 1 and got.skills[0].id == "org-c1/item-10"
    assert source in got.skills[0].share_sources
    if source == "direct":
        assert got.skills[0].shared_by == "sender"  # 已通过别的权限可见的也必须保留直接分享分类
    found = await skills.search_skills(q="分享筛选", limit=1, installed_only=False, candidates=None,
                                      include_admin_view=False, tab="shared", share_source=source,
                                      access=access, session=session)
    assert found.total == 2 and len(found.results) == 1
    assert source in found.results[0].share_sources


async def test_share_source_query_batches_large_catalog_before_paging(env):
    session, access = env
    session.add_all([scope(i, "org", "c1") for i in (1, 501, 1201)])
    await session.commit()
    sizes = []
    def capture(conn, cursor, statement, parameters, context, executemany):
        if "FROM skill_scopes" in statement:
            sizes.append(len(parameters))
    event.listen(session.bind.sync_engine, "before_cursor_execute", capture)
    got = await skills._share_sources(access, session, [repo(i) for i in range(1, 1202)])
    assert got == {1: ["company"], 501: ["company"], 1201: ["company"]}
    assert len(sizes) == 3 and max(sizes) <= 504

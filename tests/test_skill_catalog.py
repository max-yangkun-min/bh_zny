from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import Response

import httpx
import pytest
import respx
from sqlmodel import select

from blade_hub import database, skill_catalog
from blade_hub.config import settings
from blade_hub.gitea.client import GiteaClient
from blade_hub.gitea.access import SkillsAccess, Tenant
from blade_hub.gitea.models import GiteaOrg, GiteaPermissions, GiteaRepo, GiteaUser
from blade_hub.routers import skills
from blade_hub.skill_acl_models import SkillOwner, SkillScope
from blade_hub.skill_catalog_models import SkillCatalogEntry
from blade_hub.skill_share_models import SkillShare


def repo(repo_id, owner="Alice", name="skill--demo", **kwargs):
    return GiteaRepo(id=repo_id, name=name, full_name=f"{owner}/{name}", topics=[], **kwargs)


def fake_client():
    client = AsyncMock(spec=GiteaClient)
    client.list_all_orgs_page.return_value = []
    client.list_collaborators.return_value = []
    client.list_stargazers.return_value = []
    return client


@pytest.fixture
async def catalog_db(tmp_path, monkeypatch):
    _url, engine, factory = database.create_engine_and_session_factory(tmp_path / "catalog.db")
    monkeypatch.setattr(database, "database_url", _url)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "async_session_factory", factory)
    monkeypatch.setattr(settings, "gitea_admin_token", "admin")
    monkeypatch.setattr(settings, "skill_catalog_enabled", True)
    await database.init_db()
    yield factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_reconcile_only_publishes_complete_scan_and_removes_deleted_repos(catalog_db, monkeypatch):
    client = fake_client()
    old = repo(10, website=" 分类 ")
    client.list_catalog_repos.side_effect = [[old, repo(11, name="template--skip")], []]
    async with catalog_db() as db:
        assert not await skill_catalog.ready(db)
    assert await skill_catalog.reconcile(client, token="admin")
    async with catalog_db() as db:
        assert await skill_catalog.ready(db)
        first = (await db.exec(select(SkillCatalogEntry))).one()
        assert first.skill_id == "Alice/demo"
        assert first.category == "分类"
    client.list_catalog_repos.side_effect = [[repo(12)], RuntimeError("middle of scan")]
    with pytest.raises(RuntimeError):
        await skill_catalog.reconcile(client, token="admin")
    async with catalog_db() as db:
        assert (await db.exec(select(SkillCatalogEntry.repo_id))).all() == [10]
    client.list_catalog_repos.side_effect = [[repo(12)], []]
    client.get_repo_by_id.return_value = None
    assert await skill_catalog.reconcile(client, token="admin")
    async with catalog_db() as db:
        assert (await db.exec(select(SkillCatalogEntry.repo_id))).all() == [12]
        monkeypatch.setattr(settings, "skill_catalog_enabled", False)
        assert not await skill_catalog.ready(db)


@pytest.mark.asyncio
@respx.mock
async def test_successful_gitea_writes_refresh_paths(catalog_db):
    base = "https://gitea.invalid/api/v1"
    client = GiteaClient("https://gitea.invalid", on_repo_change=skill_catalog.repo_changed)

    def result(view):
        return httpx.Response(200, json=view.model_dump(mode="json"))

    try:
        created = repo(10, private=True, description="中文\n简介")
        respx.post(f"{base}/user/repos").mock(return_value=result(created))
        origin = respx.get(f"{base}/repos/alice/skill--demo").mock(return_value=result(created))
        respx.get(f"{base}/repos/Alice/skill--demo/collaborators").mock(return_value=httpx.Response(200, json=[]))
        await client.create_user_repo("skill--demo", token="alice")
        assert origin.calls.last.request.headers["authorization"] == "token admin"

        edited = created.model_copy(update={"website": "分类"})
        respx.patch(f"{base}/repos/Alice/skill--demo").mock(return_value=result(edited))
        origin.mock(return_value=result(edited))
        await client.update_repo("Alice", "skill--demo", token="alice", website="分类")

        respx.put(f"{base}/user/starred/Alice/skill--demo").mock(return_value=httpx.Response(204))
        starred = edited.model_copy(update={"stars_count": 2})
        origin.mock(return_value=result(starred))
        respx.get(f"{base}/repos/Alice/skill--demo/stargazers", params={"page": 1, "limit": 50}).mock(
            return_value=httpx.Response(200, json=[{"id": 1, "login": "alice"}]))
        respx.get(f"{base}/repos/Alice/skill--demo/stargazers", params={"page": 2, "limit": 50}).mock(
            return_value=httpx.Response(200, json=[]))
        await client.star_repo("Alice", "skill--demo", token="alice")
        async with catalog_db() as db:
            row = (await db.exec(select(SkillCatalogEntry))).one()
            assert (row.display_name, row.blurb, row.category, row.private, row.stars_count) == (
                "中文", "简介", "分类", True, 2,
            )

        respx.post(f"{base}/repos/Alice/skill--demo/transfer").mock(return_value=httpx.Response(202))
        moved = starred.model_copy(update={"full_name": "company/skill--demo"})
        respx.get(f"{base}/repos/company/skill--demo").mock(return_value=result(moved))
        origin.mock(return_value=httpx.Response(307))
        respx.get(f"{base}/repos/company/skill--demo/collaborators").mock(return_value=httpx.Response(200, json=[]))
        respx.get(f"{base}/repos/company/skill--demo/stargazers").mock(return_value=httpx.Response(200, json=[]))
        await client.transfer_repo("Alice", "skill--demo", new_owner="company", token="admin")
        async with catalog_db() as db:
            assert (await db.exec(select(SkillCatalogEntry.skill_id))).all() == ["company/demo"]

        respx.delete(f"{base}/repos/company/skill--demo").mock(return_value=httpx.Response(204))
        respx.get(f"{base}/repos/company/skill--demo").mock(return_value=httpx.Response(404))
        await client.delete_repo("company", "skill--demo", token="admin")
        async with catalog_db() as db:
            assert (await db.exec(select(SkillCatalogEntry))).all() == []
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_slow_scan_cannot_overwrite_write_through(catalog_db):
    stale = repo(10, website="old")
    client = fake_client()
    client.get_repo.return_value = stale.model_copy(update={
        "website": "new", "updated_at": datetime.now(timezone.utc),
    })

    async def list_page(*, token, page):
        if page == 1:
            await skill_catalog.repo_changed(client, ("Alice", "skill--demo"))
            return [stale]
        return []

    client.list_catalog_repos.side_effect = list_page
    assert not await skill_catalog.reconcile(client, token="admin")
    async with catalog_db() as db:
        assert (await db.exec(select(SkillCatalogEntry.category))).all() == ["new"]
        assert not await skill_catalog.ready(db)


@pytest.mark.asyncio
async def test_sql_visibility_tabs_and_live_direct_revocation(catalog_db, monkeypatch):
    client = fake_client()
    gitea_users = {login: GiteaUser(id=i, login=login)
                   for i, login in enumerate(("alice", "bob", "eve", "legacy"), start=1)}
    orgs = [GiteaOrg(id=i, username=slug, visibility=visibility) for i, (slug, visibility) in enumerate(
        (("preset", "public"), ("pool-p1", "private"), ("pool-p2", "private"), ("org-c1", "private")), start=1,
    )]
    all_repos = [
        repo(1, "preset", "skill--official", website="精选"),
        repo(2, "pool-p1", "skill--p1", private=True, website="渠道"),
        repo(3, "pool-p2", "skill--p2", private=True),
        repo(4, "alice", "skill--own", private=True),
        repo(5, "org-c1", "skill--company", private=True, website="组织"),
        repo(6, "org-c1", "skill--team", private=True, website="小组"),
        repo(7, "org-c1", "skill--owner", private=True),
        repo(8, "bob", "skill--direct", private=True),
        repo(9, "eve", "skill--secret", private=True),
        repo(10, "org-c1", "skill--historical", private=True),
        repo(11, "bh-archive", "skill--archived", private=True),
    ]
    collabs = {7: ["alice"], 8: ["alice"], 10: ["legacy"]}
    teams = {
        "pool-p1": [(1, "members", True)],
        "pool-p2": [(2, "members", True)],
        "org-c1": [(3, "all", False), (4, "t-teamxyz", False)],
    }
    team_members = {"1": ["alice", "bob"], "2": ["eve"], "3": ["alice", "bob"], "4": ["alice"]}
    team_repos = {"3": [5], "4": [6]}
    org_members = {"pool-p1": ["alice", "bob"], "pool-p2": ["eve"], "org-c1": ["alice", "bob"]}
    client.list_all_orgs_page.side_effect = lambda *, token, page: orgs if page == 1 else []
    client.list_catalog_repos.side_effect = lambda *, token, page: all_repos if page == 1 else []
    client.catalog_org_members.side_effect = lambda org, *, token: [gitea_users[u] for u in org_members.get(org, [])]
    client.catalog_org_teams.side_effect = lambda org, *, token: [
        {"id": key, "name": name, "includes_all_repositories": includes_all, "permission": "read"}
        for key, name, includes_all in teams.get(org, [])
    ]
    client.catalog_team_members.side_effect = lambda team, *, token: [gitea_users[u] for u in team_members.get(team, [])]
    client.catalog_team_repo_ids.side_effect = lambda team, *, token: team_repos.get(team, [])
    client.list_collaborators.side_effect = lambda owner, name, *, token: [
        gitea_users[u] for r in all_repos if r.owner_login == owner and r.name == name for u in collabs.get(r.id, [])
    ]
    client.collaborator_permission.return_value = "admin"
    alice, bob = SimpleNamespace(id="alice-bh", username="Alice"), SimpleNamespace(id="bob-bh", username="Bob")
    auth_db = SimpleNamespace(
        get_by_id=lambda uid: bob, find_gitea_username_owner=lambda login: f"{login}-bh",
    )
    monkeypatch.setattr(skills, "get_user_db", lambda: auth_db)
    monkeypatch.setattr(skill_catalog.acl, "get_user_db", lambda: auth_db)
    monkeypatch.setattr(skills, "_skill_presets", lambda: ["preset"])
    monkeypatch.setattr(skills.gitea_service, "all_preset_orgs", lambda: ["preset"])
    monkeypatch.setattr(skills, "fetch_repos_for_listing", AsyncMock(side_effect=AssertionError("must use SQL")))
    client.get_repo.return_value = all_repos[7].model_copy(update={"permissions": GiteaPermissions(pull=True)})

    async with catalog_db() as db:
        db.add_all([
            SkillOwner(repo_id=7, skill_org="org-c1", skill_name="owner", owner_user_id=alice.id, origin="org"),
            SkillScope(repo_id=5, skill_org="org-c1", skill_name="company",
                       scope_type="org", scope_id="c1", permission="read", granted_by=bob.id),
            SkillScope(repo_id=6, skill_org="org-c1", skill_name="team",
                       scope_type="team", scope_id="team-xyz", permission="read", granted_by=bob.id),
            SkillShare(skill_org="bob", skill_name="direct", recipient_user_id=alice.id, sharer_user_id=bob.id),
        ])
        await db.commit()
    assert await skill_catalog.reconcile(client, token="admin")
    client.list_catalog_repos.reset_mock()
    alice_access = SkillsAccess(client, "alice", alice, "alice", tenant=Tenant(pool_id="p1", org_id="c1"))
    bob_access = SkillsAccess(client, "bob", bob, "bob", tenant=Tenant(pool_id="p1", org_id="c1"))
    anonymous = SkillsAccess(client, "admin", None, None)

    async with catalog_db() as db:
        async def listing(access, tab=None, share_source=None, **options):
            return await skills.list_skills(
                Response(), offset=0, limit=1, org=None, tab=tab, share_source=share_source,
                access=access, session=db, **options,
            )

        assert (await listing(anonymous)).skills[0].id == "preset/official"
        assert (await listing(alice_access)).total == 6
        mine = await listing(alice_access, "mine")
        assert mine.total == 2 and mine.skills[0].id == "alice/own"
        assert await listing(alice_access, "default") == mine
        legacy_access = SkillsAccess(client, "alice", alice, "alice")
        assert await listing(legacy_access, "default") == await listing(legacy_access)
        past_end = await skills.list_skills(Response(), offset=25, limit=1, org=None, tab="mine",
                                           access=alice_access, session=db)
        assert past_end.total == 2 and past_end.skills == []
        assert (await listing(bob_access, "mine")).total == 1
        featured = await listing(alice_access, "featured")
        assert featured.total == 1 and featured.skills[0].id == "pool-p1/p1"
        team = await listing(alice_access, "shared", "team", include_facets=True)
        assert team.total == 1 and team.skills[0].share_sources == ["team"] and team.facets.categories == ["小组"]
        company = await listing(bob_access, "shared", "company")
        assert company.skills[0].id == "org-c1/company"
        assert (await listing(bob_access, "shared", "team")).total == 0
        direct = await listing(alice_access, "shared", "direct")
        assert direct.skills[0].shared_by == "Bob"
        assert (await db.exec(select(SkillOwner.owner_user_id).where(SkillOwner.repo_id == 10))).one() == "legacy-bh"

        client.get_repo.return_value = None
        assert (await listing(alice_access, "shared", "direct")).total == 0
        assert (await listing(alice_access)).total == 5  # stale projected collaborator cannot bypass the check
        assert (await skills.list_categories(alice_access, db))["categories"] == ["小组", "渠道", "组织"]
        found = await skills.search_skills(
            q="org-c1/team", limit=10, installed_only=False, candidates=["org-c1/team", "eve/secret"],
            access=alice_access, session=db, tab="shared", share_source="team",
        )
        assert [r.id for r in found.results] == ["org-c1/team"]
    client.list_catalog_repos.assert_not_awaited()

    team_repos["4"] = []
    assert await skill_catalog.reconcile(client, token="admin")
    async with catalog_db() as db:
        result = await skills.list_skills(Response(), offset=0, limit=100, org=None, tab="shared",
                                          access=alice_access, session=db, share_source="team")
        assert result.total == 0


@pytest.mark.asyncio
async def test_installed_skills_use_live_permissions_and_batch_unknown_stars(catalog_db):
    from blade_hub.skill_catalog_queries import catalog_starred_skills

    client = fake_client()
    revoked = repo(11, private=True, permissions=GiteaPermissions())
    verified = repo(12, private=True)
    installed = repo(13, permissions=GiteaPermissions(pull=True))
    client.list_catalog_starred.side_effect = [([revoked, verified], True), ([installed], False)]
    client.get_authenticated_user.return_value = GiteaUser(id=2, login="alice")
    client.search_starred_skills.return_value = [
        verified.model_copy(update={"permissions": GiteaPermissions(pull=True)}),
    ]
    async with catalog_db() as db:
        result = await catalog_starred_skills(db, client, token="alice")
        assert [item.id for item in result] == [12, 13]
    client.get_repo.assert_not_awaited()
    client.search_starred_skills.assert_awaited_once_with(token="alice", user_id=2, page=1)


@pytest.mark.asyncio
async def test_catalog_auth_defers_automatic_preinstall(monkeypatch, catalog_db):
    import asyncio
    from blade_hub.auth import gitea_provisioning as provisioning

    client = fake_client()
    client.list_catalog_repos.return_value = []
    assert await skill_catalog.reconcile(client, token="admin")

    started, finish = asyncio.Event(), asyncio.Event()

    async def sync(user, *, udb, pool_id, org_id):
        started.set()
        await finish.wait()

    monkeypatch.setattr(provisioning, "_maybe_install_presets", sync)
    monkeypatch.setattr(provisioning, "_preset_jobs", {})
    user = SimpleNamespace(id="qa")
    claims = SimpleNamespace(pool_id="channel", org_id=None)
    udb = SimpleNamespace(get_gitea_credentials=lambda user: ("qa", "encrypted"),
                          get_gitea_pat_scope_version=lambda user: provisioning.PAT_SCOPES_VERSION)
    async with catalog_db() as db:
        context = skill_catalog.catalog_read_context(db)
        await anext(context)
        try:
            await provisioning.ensure_gitea_user(user, claims, udb=udb)
            await asyncio.wait_for(started.wait(), timeout=1)
            job = provisioning._preset_jobs[user.id]
            assert not job.done()
        finally:
            finish.set()
            await context.aclose()
        await job
        assert user.id not in provisioning._preset_jobs

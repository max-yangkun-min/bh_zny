"""P4：渠道精选的收录 / 重新收录、渠道管理员提权、公司预装（设计稿 §7）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from blade_auth_client import Assignment
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from blade_hub import pool_featured, skill_archive, skill_authz
from blade_hub.auth import gitea_provisioning
from blade_hub.auth.bo_directory import DirectoryUnavailable, Memberships
from blade_hub.config import settings
from blade_hub.gitea import service as gitea_service
from blade_hub.gitea.access import SkillsAccess, Tenant
from blade_hub.gitea.errors import GiteaError
from blade_hub.routers import featured as api
from blade_hub.routers import skills as skills_api
from blade_hub.skill_acl_models import CompanyPreset, CompanyPresetPolicy, PoolFeaturedItem, SkillArchive, SkillAudit, SkillDeparture, SkillScope

POOL = "pool-p1"


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [t.__table__ for t in (SkillAudit, PoolFeaturedItem, CompanyPreset, SkillScope, SkillDeparture, SkillArchive, CompanyPresetPolicy)]
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=tables)
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()


def _member(pool_id="p1", org_id="o28", roles=(("pool_admin", "pool", "p1"),)):
    return Memberships(
        sub="s", pool_id=pool_id, org_id=org_id, user_type="org", status="active", teams=(),
        assignments=tuple(Assignment(role=r, scope_type=t, scope_id=i) for r, t, i in roles),
    )


_dir: dict[str, object] = {}
_platform_roles: dict[str, str | None] = {}
_DOWN = object()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    monkeypatch.setattr(skill_authz, "get_user_db", lambda: SimpleNamespace(get_provider_sub=lambda uid: f"sub-{uid}"))
    monkeypatch.setattr(api, "get_user_db", lambda: SimpleNamespace(
        usernames_by_ids=lambda ids: {i: f"name-{i}" for i in ids},
        subs_by_user_ids=lambda ids: {i: f"sub-{i}" for i in ids},
    ))

    async def _no_display_names(subs):  # bo 没给显示名：退回用户名
        return {}

    monkeypatch.setattr(api.bo_directory, "display_names", _no_display_names)
    _platform_roles.clear()
    _dir.clear()
    _dir["sub-u1"] = _member()

    async def _checked(sub, *, force=False, stale_ok=True):
        if _dir.get(sub) is _DOWN:
            raise DirectoryUnavailable
        return _dir.get(sub)

    monkeypatch.setattr(skill_authz.bo_directory, "directory_enabled", lambda: True)
    monkeypatch.setattr(skill_authz.bo_directory, "get_memberships_checked", _checked)
    async def _platform_check(sub, pool_id):
        m = await _checked(sub, force=True, stale_ok=False)
        return bool(m and m.status == "active" and m.pool_id.casefold() == pool_id.casefold()
                    and _platform_roles.get(sub) == "superadmin")

    monkeypatch.setattr(skill_authz.bo_directory, "is_platform_admin", _platform_check)
    gitea_service._pool_org_seen.clear()
    pool_featured._projected.clear()


def _repo(rid, owner, name, *, description="展示名\n简介", website="", topics=None, fork=False, parent=None):
    return SimpleNamespace(
        id=rid, owner_login=owner, name=name, full_name=f"{owner}/{name}", description=description,
        website=website, topics=topics or [], fork=fork, parent=parent, default_branch="main",
        permissions=SimpleNamespace(admin=False, push=False),
    )


class _Client:
    """按 token 区分可见性：PAT 只看得到 visible 里的，ADMIN 都看得到。"""

    def __init__(self):
        self.repos: dict[tuple[str, str], SimpleNamespace] = {}
        self.visible: set[tuple[str, str]] = set()
        self.calls: list[tuple] = []
        self.next_id = 100
        self.fail_sync = False

    def add(self, repo, visible=True):
        self.repos[(repo.owner_login.lower(), repo.name.lower())] = repo
        if visible:
            self.visible.add((repo.owner_login.lower(), repo.name.lower()))

    owners_admin = True  # bo 投影的 org：Owners 里只有站点管理员

    async def get_org(self, name, *, token):
        return SimpleNamespace(username=name, visibility="private", full_name=name)

    async def find_team_id(self, org, name, *, token):
        return 1 if name == "Owners" else None

    async def list_team_members(self, team_id, *, token):
        return [SimpleNamespace(login="bladeadmin", is_admin=self.owners_admin)]

    async def get_repo(self, org, name, *, token):
        key = (org.lower(), name.lower())
        if token != "ADMIN" and key not in self.visible:
            return None
        return self.repos.get(key)

    async def create_repo_in_org(self, org, name, *, token, description="", auto_init=True, private=False):
        if (org.lower(), name.lower()) in self.repos:
            raise GiteaError(409, "exists")
        self.next_id += 1
        repo = _repo(self.next_id, org, name, description=description)
        self.add(repo, visible=False)
        self.calls.append(("create", org, name, token, private))
        return repo

    async def update_repo(self, org, name, *, token, website=None, description=None, private=None):
        self.calls.append(("update", name, website))

    async def add_repo_topic(self, org, name, topic, *, token):
        self.calls.append(("topic", name, topic))

    async def remove_repo_topic(self, org, name, topic, *, token):
        self.calls.append(("untopic", name, topic))

    async def get_repo_topics(self, org, name, *, token):
        return list(self.repos[(org.lower(), name.lower())].topics or [])

    async def delete_repo(self, org, name, *, token):
        self.repos.pop((org.lower(), name.lower()), None)
        self.calls.append(("delete", org, name, token))

    async def list_repos_in_org(self, org, *, token, page, limit):
        if page > 1:
            return []
        return [r for (o, _), r in self.repos.items() if o == org.lower()]

    async def star_repo(self, org, name, *, token):
        self.calls.append(("star", org, name, token))


@pytest.fixture
def copies(monkeypatch):
    """收录的内容复制：记下从哪读、写到哪，不真去下载归档。"""
    done: list[tuple] = []

    async def _download(access, owner, repo_name, ref, *, token=None):
        done.append(("read", owner, repo_name, token or access.token))
        return b"zip"

    async def _sync(access, *, org, repo_name, zip_bytes, branch="main", message=""):
        if access.client.fail_sync:
            raise HTTPException(status_code=400, detail="zip 里缺 SKILL.md")
        done.append(("write", org, repo_name, access.token, message))

    async def _resolve(client, org, repo_name, *, token):
        return await client.get_repo(org, repo_name, token=token)

    monkeypatch.setattr(api, "_download_filtered_archive", _download)
    monkeypatch.setattr(api, "_sync_skill_to_branch", _sync)
    monkeypatch.setattr(api.gitea_service, "resolve_owner_name", _resolve)
    return done


def _access(client, uid="u1", *, pool_admin=True, org_id="o28", is_admin=False, org_admin=False):
    return SkillsAccess(
        client, "PAT", SimpleNamespace(id=uid, username=f"name-{uid}"), "alice", is_admin,
        Tenant(pool_id="p1", org_id=org_id, is_pool_admin=pool_admin, is_org_admin=org_admin),
    )


async def _status(coro) -> int:
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code


# --- 谁是渠道管理员 ---------------------------------------------------------


async def test_curator_needs_token_claim_bo_and_own_pool():
    c = _Client()
    assert await pool_featured.is_curator(_access(c), POOL, fresh=True)
    assert await pool_featured.is_curator(_access(c), "POOL-P1", fresh=True)  # 不分大小写
    assert not await pool_featured.is_curator(_access(c), "pool-p2", fresh=True)  # 别的渠道
    assert not await pool_featured.is_curator(_access(c, pool_admin=False), POOL, fresh=True)  # 令牌没写
    _dir["sub-u1"] = _member(roles=())  # bo 说授权已撤
    assert not await pool_featured.is_curator(_access(c), POOL, fresh=True)
    _dir["sub-u1"] = _member(pool_id="p2", roles=(("pool_admin", "pool", "p2"),))  # 已换渠道，令牌未过期
    assert not await pool_featured.is_curator(_access(c), POOL, fresh=True)
    _dir["sub-u1"] = _member(roles=())
    assert await pool_featured.is_curator(_access(c, pool_admin=False, is_admin=True), POOL, fresh=True)  # 超管


async def test_curator_fresh_check_surfaces_bo_outage_and_no_token(monkeypatch):
    c = _Client()
    _dir["sub-u1"] = _DOWN
    assert await _status(pool_featured.is_curator(_access(c), POOL, fresh=True)) == 503
    assert await pool_featured.is_curator(_access(c), POOL, fresh=False)  # 只读展示按令牌亮按钮
    _dir["sub-u1"] = _member()
    monkeypatch.setattr(settings, "gitea_admin_token", "")
    assert not await pool_featured.is_curator(_access(c), POOL, fresh=True)


async def test_elevate_featured_only_for_own_pool_curator():
    c = _Client()
    assert (await skills_api._elevate_featured(_access(c), POOL)).token == "ADMIN"
    assert (await skills_api._elevate_featured(_access(c), "org-o28")).token == "PAT"
    assert (await skills_api._elevate_featured(_access(c, pool_admin=False), POOL)).token == "PAT"


# --- 收录 -------------------------------------------------------------------


async def test_curate_copies_visible_skill_records_source_and_audits(session, copies):
    c = _Client()
    c.add(_repo(7, "org-o28", "skill--demo", website="办公", topics=None))  # 列表没带 topics：要回捞
    c.repos[("org-o28", "skill--demo")].topics = None
    real = c.get_repo_topics

    async def _topics(org, name, *, token):
        return ["has-tools"] if org == "org-o28" else await real(org, name, token=token)

    c.get_repo_topics = _topics
    item = await api.curate(api.CurateRequest(source_id="org-o28/demo"), _access(c), session)
    assert item.id == f"{POOL}/demo" and item.source_id == "org-o28/demo" and item.curated_by == "name-u1"
    assert ("create", POOL, "skill--demo", "ADMIN", True) in c.calls
    assert ("update", "skill--demo", "办公") in c.calls and ("topic", "skill--demo", "has-tools") in c.calls
    # 读来源用他自己的 PAT，写精选用 admin token
    assert copies == [("read", "org-o28", "skill--demo", "PAT"), ("write", POOL, "skill--demo", "ADMIN", "收录自 org-o28/demo")]
    row = (await session.exec(select(PoolFeaturedItem))).one()
    assert (row.pool_org, row.source_org, row.source_name, row.source_repo_id, row.curated_by) == (
        POOL, "org-o28", "demo", 7, "u1",
    )
    audit = (await session.exec(select(SkillAudit))).one()
    assert (audit.action, audit.result, audit.on_behalf, audit.skill_org) == ("featured.curate", "ok", True, POOL)


async def test_curate_refuses_what_the_curator_cannot_read_himself(session, copies):
    c = _Client()
    c.add(_repo(7, "org-o28", "skill--secret"), visible=False)  # 没分享给他（组织管理员提权也不算）
    assert await _status(api.curate(api.CurateRequest(source_id="org-o28/secret"), _access(c, org_admin=True), session)) == 404
    assert not [x for x in c.calls if x[0] == "create"]


async def test_curate_guards(session, copies):
    c = _Client()
    c.add(_repo(7, "org-o28", "skill--demo"))
    c.add(_repo(8, POOL, "skill--demo"))
    assert await _status(api.curate(api.CurateRequest(source_id="org-o28/demo"), _access(c), session)) == 409  # 重名
    item = await api.curate(api.CurateRequest(source_id="org-o28/demo", name="demo2"), _access(c), session)
    assert item.id == f"{POOL}/demo2"
    assert await _status(api.curate(api.CurateRequest(source_id=f"{POOL}/demo"), _access(c), session)) == 400
    assert await _status(api.curate(api.CurateRequest(source_id="nope"), _access(c), session)) == 400
    assert await _status(api.curate(api.CurateRequest(source_id="org-o28/demo"), _access(c, pool_admin=False), session)) == 403


async def test_curate_failure_rolls_back_repo_and_audits(session, copies):
    c = _Client()
    c.add(_repo(7, "org-o28", "skill--demo"))
    c.fail_sync = True
    assert await _status(api.curate(api.CurateRequest(source_id="org-o28/demo"), _access(c), session)) == 400
    assert ("delete", POOL, "skill--demo", "ADMIN") in c.calls
    assert (await session.exec(select(PoolFeaturedItem))).first() is None
    assert (await session.exec(select(SkillAudit.result))).one() == "failed"


async def test_recurate_follows_recorded_source_and_checks_it_is_still_the_same(session, copies):
    c = _Client()
    c.add(_repo(7, "org-o28", "skill--demo"))
    await api.curate(api.CurateRequest(source_id="org-o28/demo"), _access(c), session)
    copies.clear()
    await api.recurate("demo", _access(c), session)
    assert copies[-1] == ("write", POOL, "skill--demo", "ADMIN", "重新收录自 org-o28/demo")
    assert (await session.exec(select(PoolFeaturedItem))).one().recurated_at
    # 来源被删了重建（同名、新 id）：不是当初那个
    c.add(_repo(70, "org-o28", "skill--demo"))
    assert await _status(api.recurate("demo", _access(c), session)) == 409


async def test_recurate_seeded_copy_uses_fork_parent_and_created_one_has_no_source(session, copies):
    c = _Client()
    parent = _repo(5, "official", "skill--hello")
    c.add(parent)
    c.add(_repo(9, POOL, "skill--hello", fork=True, parent=parent))
    await api.recurate("hello", _access(c), session)
    assert copies[-1][:3] == ("write", POOL, "skill--hello")
    c.add(_repo(10, POOL, "skill--mine"))
    session.add(PoolFeaturedItem(repo_id=10, pool_org=POOL, skill_name="mine", curated_by="u1"))
    await session.commit()
    assert await _status(api.recurate("mine", _access(c), session)) == 400


async def test_manage_list_shows_curator_source_and_seeded(session, copies):
    c = _Client()
    c.add(_repo(7, "org-o28", "skill--demo"))
    await api.curate(api.CurateRequest(source_id="org-o28/demo"), _access(c), session)
    parent = _repo(5, "official", "skill--hello")
    c.add(_repo(9, POOL, "skill--hello", fork=True, parent=parent, topics=["preset"]))
    got = {i.name: i for i in (await api.list_featured(_access(c), session)).items}
    assert got["demo"].source_id == "org-o28/demo" and got["demo"].curated_by == "name-u1"
    assert got["hello"].source_id == "official/hello" and got["hello"].curated_by == api.SEEDED_BY
    assert got["hello"].preinstalled and got["hello"].can_recurate
    assert await _status(api.list_featured(_access(c, pool_admin=False), session)) == 403


# --- 精选的预装开关、删除 ---------------------------------------------------


async def test_curator_toggles_channel_preset_with_audit(session, monkeypatch):
    c = _Client()
    c.add(_repo(9, POOL, "skill--hello"))
    topics: list[str] = []

    async def _topics(org, name, *, token):
        return list(topics)

    async def _add(org, name, topic, *, token):
        assert token == "ADMIN"
        topics.append(topic)

    c.get_repo_topics, c.add_repo_topic = _topics, _add
    await skills_api.set_preinstalled(POOL, "hello", skills_api.PreinstalledRequest(preinstalled=True), _access(c), session)
    assert topics == ["preset"]
    audit = (await session.exec(select(SkillAudit))).one()
    assert (audit.action, audit.on_behalf) == ("featured.preinstall", True)
    assert await _status(skills_api.set_preinstalled(
        POOL, "hello", skills_api.PreinstalledRequest(preinstalled=True), _access(c, pool_admin=False), session,
    )) == 403


async def test_forget_featured_clears_rows_for_deleted_repo(session):
    session.add(PoolFeaturedItem(repo_id=9, pool_org=POOL, skill_name="x", curated_by="u1"))
    session.add(CompanyPreset(company_org="org-o28", repo_id=9, skill_org=POOL, skill_name="x", set_by="u1"))
    session.add(CompanyPreset(company_org="org-o28", repo_id=10, skill_org=POOL, skill_name="y", set_by="u1"))
    await session.commit()
    await skill_archive.forget_featured(session, 9)
    assert (await session.exec(select(PoolFeaturedItem))).first() is None
    assert [r.repo_id for r in (await session.exec(select(CompanyPreset))).all()] == [10]


# --- 公司预装 ---------------------------------------------------------------


def _org_admin(c):
    _dir["sub-u2"] = _member(roles=(("org_admin", "org", "o28"),))
    return _access(c, "u2", pool_admin=False, org_admin=True)


async def test_company_preset_sources_featured_or_org_wide_shared(session):
    c = _Client()
    c.add(_repo(9, POOL, "skill--hello"))
    c.add(_repo(11, "org-o28", "skill--demo"))
    c.add(_repo(12, "org-o99", "skill--other"))
    admin = _org_admin(c)
    await api.add_company_preset(api.CompanyPresetRequest(skill_id=f"{POOL}/hello"), admin, session)
    assert await _status(api.add_company_preset(api.CompanyPresetRequest(skill_id="org-o28/demo"), admin, session)) == 400
    session.add(SkillScope(repo_id=11, skill_org="org-o28", skill_name="demo", scope_type="org", scope_id="o28",
                           permission="read", granted_by="u1"))
    await session.commit()
    await api.add_company_preset(api.CompanyPresetRequest(skill_id="org-o28/demo"), admin, session)
    await api.add_company_preset(api.CompanyPresetRequest(skill_id="org-o28/demo"), admin, session)  # 重复 = 没事
    assert await _status(api.add_company_preset(api.CompanyPresetRequest(skill_id="org-o99/other"), admin, session)) == 400
    assert await _status(api.add_company_preset(api.CompanyPresetRequest(skill_id=f"{POOL}/hello"), _access(c), session)) == 403

    got = (await api.list_company_presets(admin, session)).items
    assert [(i.id, i.source, i.missing) for i in got] == [(f"{POOL}/hello", "featured", False), ("org-o28/demo", "company", False)]
    await api.remove_company_preset("org-o28", "demo", admin, session)
    assert [r.skill_name for r in (await session.exec(select(CompanyPreset))).all()] == ["hello"]
    actions = [a for a in (await session.exec(select(SkillAudit.action))).all()]
    assert actions.count("preset.company.add") == 2 and actions.count("preset.company.remove") == 1


async def test_company_admin_sees_inherited_channel_defaults_before_any_changes(session):
    c = _Client()
    c.add(_repo(9, POOL, "skill--default", topics=["preset"]))
    c.add(_repo(10, POOL, "skill--optional", topics=[]))
    admin = _org_admin(c)
    got = (await api.list_company_presets(admin, session)).items
    assert [i.id for i in got] == [f"{POOL}/default"]
    assert got[0].inherited and got[0].enabled
    assert (await session.exec(select(CompanyPreset))).first() is None  # 查看不产生公司决策


async def test_company_effective_list_merges_existing_additions_without_duplicates(session):
    c = _Client()
    c.add(_repo(9, POOL, "skill--default", topics=["preset"]))
    c.add(_repo(11, "org-o28", "skill--company"))
    admin = _org_admin(c)
    for rid, org, name in [(9, POOL, "default"), (11, "org-o28", "company")]:
        session.add(CompanyPreset(company_org="org-o28", repo_id=rid, skill_org=org, skill_name=name, set_by="u2"))
    await session.commit()
    got = (await api.list_company_presets(admin, session)).items
    assert sorted(i.id for i in got) == ["org-o28/company", f"{POOL}/default"]
    assert all(i.enabled for i in got)
    assert not any(i.inherited for i in got)  # 已有的显式公司添加保留


async def test_login_installs_company_presets_the_user_can_see(session, monkeypatch):
    async def no_policy(org_id):
        return False, 0
    monkeypatch.setattr("blade_hub.company_presets.install_policy", no_policy)
    c = _Client()
    c.add(_repo(9, POOL, "skill--hello"))
    c.add(_repo(11, "org-o28", "skill--demo"))
    c.add(_repo(12, "org-o28", "skill--hidden"), visible=False)
    c.add(_repo(13, "org-o28", "skill--moved"))

    async def _presets(org_id, **kw):
        assert org_id == "o28"
        return [(POOL, "skill--hello", 9), ("org-o28", "skill--demo", 11), ("org-o28", "skill--hidden", 12),
                ("org-o28", "skill--moved", 99)]

    marked: list = []
    udb = SimpleNamespace(
        get_gitea_credentials=lambda uid: ("alice", "enc"),
        preset_installs_seen=lambda uid: {gitea_provisioning.LEGACY_CUTOVER_DONE, "9"},  # hello 已经处理过
        has_installed_presets=lambda uid: False,
        mark_preset_installs=lambda uid, handled, set_legacy_flag=False: marked.extend(handled),
    )
    monkeypatch.setattr(gitea_provisioning, "_company_presets", _presets)
    monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    monkeypatch.setattr(gitea_provisioning, "decrypt_pat", lambda enc: "PAT")
    monkeypatch.setattr(gitea_service, "preset_org_names", lambda prefix: [])
    gitea_provisioning._preset_sync_at.clear()
    await gitea_provisioning._maybe_install_presets(SimpleNamespace(id="u3"), udb=udb, pool_id=None, org_id="o28")
    stars = [x[1:3] for x in c.calls if x[0] == "star"]
    assert stars == [("org-o28", "skill--demo")]  # 看不到的、名字下换了仓库的都不装；装过的不重装
    assert marked == ["11"]


async def test_elevate_refuses_a_same_named_org_bo_did_not_project():
    c = _Client()

    async def _public(name, *, token):
        return SimpleNamespace(username=name, visibility="public", full_name=name)

    c.get_org = _public  # bo 投影前就被人自建的同名 org
    assert (await skills_api._elevate_featured(_access(c), POOL)).token == "PAT"


async def test_curate_rolls_back_repo_when_provenance_cannot_be_saved(session, copies, monkeypatch):
    c = _Client()
    c.add(_repo(7, "org-o28", "skill--demo"))
    real_commit, calls = session.commit, []

    async def _commit():
        calls.append(1)
        if len(calls) == 1:  # 登记来历那一次
            raise RuntimeError("db down")
        await real_commit()

    monkeypatch.setattr(session, "commit", _commit)
    assert await _status(api.curate(api.CurateRequest(source_id="org-o28/demo"), _access(c), session)) == 502
    assert ("delete", POOL, "skill--demo", "ADMIN") in c.calls
    assert (await session.exec(select(SkillAudit.result))).one() == "failed"


async def test_company_presets_drop_company_skill_no_longer_shared_org_wide(session, monkeypatch):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _factory():
        yield session

    monkeypatch.setattr("blade_hub.database.async_session_factory", _factory)
    for rid, org, name in ((9, POOL, "hello"), (11, "org-o28", "demo"), (12, "org-o28", "unshared")):
        session.add(CompanyPreset(company_org="org-o28", repo_id=rid, skill_org=org, skill_name=name, set_by="u1"))
    session.add(SkillScope(repo_id=11, skill_org="org-o28", skill_name="demo", scope_type="org", scope_id="o28",
                           permission="read", granted_by="u1"))
    await session.commit()
    got = await gitea_provisioning._company_presets("O28")
    assert sorted(got) == [("org-o28", "skill--demo", 11), (POOL, "skill--hello", 9)]


async def test_company_preset_refuses_featured_from_a_pool_the_company_left(session):
    c = _Client()
    c.add(_repo(9, POOL, "skill--hello"))
    admin = _org_admin(c)
    _dir["sub-u2"] = _member(pool_id="p2", roles=(("org_admin", "org", "o28"),))  # bo：公司已换到 p2
    assert await _status(api.add_company_preset(api.CompanyPresetRequest(skill_id=f"{POOL}/hello"), admin, session)) == 400


async def test_manage_list_fetches_topics_when_listing_omits_them(session):
    c = _Client()
    c.add(_repo(9, POOL, "skill--hello"))
    c.repos[(POOL, "skill--hello")].topics = None

    async def _topics(org, name, *, token):
        return ["preset"]

    c.get_repo_topics = _topics
    got = (await api.list_featured(_access(c), session)).items
    assert got[0].preinstalled


async def test_direct_featured_create_rolls_back_when_provenance_fails(session, monkeypatch):
    c = _Client()
    deleted: list = []

    async def _sync(*a, **k):
        return None

    async def _rollback(writer, owner, repo_name):
        deleted.append((owner, repo_name, writer.token))

    async def _commit():
        raise RuntimeError("db down")

    monkeypatch.setattr(skills_api, "_sync_skill_to_branch", _sync)
    monkeypatch.setattr(skills_api, "_rollback_repo", _rollback)
    monkeypatch.setattr(skills_api.gitea_service, "unpack_skill_zip", lambda b: {"SKILL.md": b"---\nname: x\n---\n"})
    monkeypatch.setattr(skills_api.skill_flows, "validate_skill_flows", lambda files: None)
    monkeypatch.setattr(session, "commit", _commit)
    upload = SimpleNamespace(read=lambda: _aval(b"zip"))
    assert await _status(skills_api.create_skill(
        display_name="hello", version=None, org=POOL, file=upload, access=_access(c), session=session,
    )) == 500
    assert deleted == [(POOL, "skill--hello", "ADMIN")]
    assert ("create", POOL, "skill--hello", "ADMIN", True) in c.calls  # 精选建私有


async def _aval(v):
    return v


async def test_curator_sets_category_with_elevated_token():
    c = _Client()
    c.add(_repo(9, POOL, "skill--hello"))
    tokens: list = []

    async def _update(org, name, *, token, website=None, description=None, private=None):
        tokens.append(token)

    c.update_repo = _update
    await skills_api.set_category(POOL, "hello", skills_api.CategoryRequest(category="办公"), _access(c))
    assert tokens == ["ADMIN"]


async def test_recurate_syncs_has_tools_with_source(session, copies):
    c = _Client()
    c.add(_repo(7, "org-o28", "skill--demo", topics=["has-tools"]))
    await api.curate(api.CurateRequest(source_id="org-o28/demo"), _access(c), session)
    c.repos[(POOL, "skill--demo")].topics = ["has-tools", "preset"]
    c.repos[("org-o28", "skill--demo")].topics = []  # 来源去掉了工具
    await api.recurate("demo", _access(c), session)
    assert ("untopic", "skill--demo", "has-tools") in c.calls


async def test_company_preset_replaces_stale_row_for_recreated_repo(session):
    c = _Client()
    c.add(_repo(9, POOL, "skill--hello"))
    admin = _org_admin(c)
    session.add(CompanyPreset(company_org="org-o28", repo_id=5, skill_org=POOL, skill_name="hello", set_by="u1"))
    await session.commit()
    await api.add_company_preset(api.CompanyPresetRequest(skill_id=f"{POOL}/hello"), admin, session)
    assert [r.repo_id for r in (await session.exec(select(CompanyPreset))).all()] == [9]


async def test_elevate_refuses_private_same_named_org_a_user_created(session, copies):
    c = _Client()
    c.owners_admin = False  # 前缀保留之前有人自建了私有的 pool-p1：Owners 是他自己
    assert (await skills_api._elevate_featured(_access(c), POOL)).token == "PAT"
    c.add(_repo(7, "org-o28", "skill--demo"))
    assert await _status(api.curate(api.CurateRequest(source_id="org-o28/demo"), _access(c), session)) == 409


async def test_recurate_keeps_has_tools_when_source_topics_unavailable(session, copies):
    c = _Client()
    c.add(_repo(7, "org-o28", "skill--demo", topics=["has-tools"]))
    await api.curate(api.CurateRequest(source_id="org-o28/demo"), _access(c), session)
    c.repos[(POOL, "skill--demo")].topics = ["has-tools"]
    c.repos[("org-o28", "skill--demo")].topics = None  # 列表没带
    real = c.get_repo_topics

    async def _flaky(org, name, *, token):
        if org == "org-o28":
            raise GiteaError(500, "boom")
        return await real(org, name, token=token)

    c.get_repo_topics = _flaky
    with pytest.raises(GiteaError):
        await api.recurate("demo", _access(c), session)
    assert ("untopic", "skill--demo", "has-tools") not in c.calls


async def test_manage_list_reports_locked(session):
    c = _Client()
    c.add(_repo(9, POOL, "skill--hello", topics=["preset", "locked"]))
    assert (await api.list_featured(_access(c), session)).items[0].locked


async def test_new_company_preset_clears_that_companys_preset_throttle(session):
    """设了公司预装，本公司的人下一个请求就补装（不等十分钟节流）；别家公司的节流不动。"""
    c = _Client()
    c.add(_repo(9, POOL, "skill--hello"))
    admin = _org_admin(c)
    gitea_provisioning._preset_sync_at.clear()
    gitea_provisioning._preset_sync_at.update({"u7:p1:o28": 1.0, "u8:p1:O28": 1.0, "u9:p1:o99": 1.0, "u10:p1:": 1.0})
    await api.add_company_preset(api.CompanyPresetRequest(skill_id=f"{POOL}/hello"), admin, session)
    assert set(gitea_provisioning._preset_sync_at) == {"u9:p1:o99", "u10:p1:"}
    gitea_provisioning._preset_sync_at.clear()


async def test_curator_shown_by_bo_display_name(session, monkeypatch):
    """收录人显示 bo 里的显示名，取不到的退回用户名。"""
    async def _names(subs):
        return {"sub-u1": "甲-渠道管理员"}

    monkeypatch.setattr(api.bo_directory, "display_names", _names)
    c = _Client()
    c.add(_repo(10, POOL, "skill--mine"))
    c.add(_repo(11, POOL, "skill--theirs"))
    session.add(PoolFeaturedItem(repo_id=10, pool_org=POOL, skill_name="mine", curated_by="u1"))
    session.add(PoolFeaturedItem(repo_id=11, pool_org=POOL, skill_name="theirs", curated_by="u5"))
    await session.commit()
    got = {i.name: i.curated_by for i in (await api.list_featured(_access(c), session)).items}
    assert got == {"mine": "甲-渠道管理员", "theirs": "name-u5"}


# --- 平台管理员切换渠道 -----------------------------------------------------

OTHER = "pool-p2"


def _platform(c, **kw):
    """平台管理员：在 p1 渠道，不是任何渠道的渠道管理员。"""
    _dir["sub-u1"] = _member(roles=())
    _platform_roles["sub-u1"] = "superadmin"
    return _access(c, pool_admin=False, is_admin=True, **kw)


async def test_platform_admin_manages_another_pool_and_channel_admin_cannot(session, copies):
    c = _Client()
    c.add(_repo(7, "org-o28", "skill--demo"))
    admin = _platform(c)
    assert await pool_featured.is_curator(admin, OTHER, fresh=True)
    assert (await skills_api._elevate_featured(admin, OTHER)).token == "ADMIN"
    item = await api.curate(api.CurateRequest(source_id="org-o28/demo", pool_org=OTHER), admin, session)
    assert item.id == f"{OTHER}/demo"
    assert ("create", OTHER, "skill--demo", "ADMIN", True) in c.calls
    # 来源仍按他自己的 PAT 读，只有写别的渠道才用 admin token
    assert copies == [("read", "org-o28", "skill--demo", "PAT"), ("write", OTHER, "skill--demo", "ADMIN", "收录自 org-o28/demo")]
    # 审计记在被操作的渠道名下，actor 是这个管理员
    audit = (await session.exec(select(SkillAudit))).one()
    assert (audit.action, audit.skill_org, audit.actor_user_id, audit.on_behalf) == ("featured.curate", OTHER, "u1", True)
    listed = await api.list_featured(admin, session, OTHER)
    assert listed.pool_org == OTHER and listed.ready and [i.name for i in listed.items] == ["demo"]
    assert (await api.list_featured(admin, session)).items == []  # 不带参数还是自己渠道的
    await api.recurate("demo", admin, session, OTHER)
    assert copies[-1] == ("write", OTHER, "skill--demo", "ADMIN", "重新收录自 org-o28/demo")

    # 渠道管理员（p1）指定别的渠道：一律 403，提权也不给
    _dir["sub-u1"] = _member()
    curator = _access(c)
    assert not await pool_featured.is_curator(curator, OTHER, fresh=True)
    assert (await skills_api._elevate_featured(curator, OTHER)).token == "PAT"
    assert await _status(api.list_featured(curator, session, OTHER)) == 403
    assert await _status(api.curate(api.CurateRequest(source_id="org-o28/demo", name="x", pool_org=OTHER), curator, session)) == 403
    assert await _status(api.recurate("demo", curator, session, OTHER)) == 403
    assert await pool_featured.admin_read_token(curator, OTHER) is None


async def test_platform_admin_source_must_still_be_readable_by_himself(session, copies):
    c = _Client()
    c.add(_repo(7, "org-o99", "skill--secret"), visible=False)  # 别家公司的私有 skill：他的 PAT 读不到
    c.add(_repo(8, OTHER, "skill--theirs"), visible=False)       # 别的渠道的精选：他的 PAT 也读不到
    admin = _platform(c)
    assert await _status(api.curate(api.CurateRequest(source_id="org-o99/secret", pool_org=OTHER), admin, session)) == 404
    # 切了渠道也不能把 A 渠道的精选当来源复制去 B 渠道（来源不借 admin token 读）
    assert await _status(api.curate(api.CurateRequest(source_id=f"{OTHER}/theirs", pool_org="pool-p3"), admin, session)) == 404
    assert not [x for x in c.calls if x[0] == "create"]


async def test_other_pool_must_be_a_bo_projected_pool_org(session, copies):
    c = _Client()
    c.add(_repo(7, "org-o28", "skill--demo"))
    c.add(_repo(8, OTHER, "skill--theirs"), visible=False)
    admin = _platform(c)

    async def _get_org(name, *, token):
        if name.lower() == OTHER:  # 有人自建的同名 org（public）
            return SimpleNamespace(username=name, visibility="public", full_name=name)
        return SimpleNamespace(username=name, visibility="private", full_name=name)

    c.get_org = _get_org
    assert (await skills_api._elevate_featured(admin, OTHER)).token == "PAT"
    assert await pool_featured.admin_read_token(admin, OTHER) is None
    listed = await api.list_featured(admin, session, OTHER)
    assert (listed.ready, listed.items) == (False, [])  # 不列它的仓库
    assert await _status(api.curate(api.CurateRequest(source_id="org-o28/demo", pool_org=OTHER), admin, session)) == 409

    # private 但 Owners 里有普通用户：也是自建的
    async def _private(name, *, token):
        return SimpleNamespace(username=name, visibility="private", full_name=name)

    c.get_org, c.owners_admin = _private, False
    pool_featured._projected.clear()
    assert (await skills_api._elevate_featured(admin, OTHER)).token == "PAT"
    assert await pool_featured.admin_read_token(admin, OTHER) is None

    # 不存在的渠道
    async def _none(name, *, token):
        return None

    c.get_org, c.owners_admin = _none, True
    pool_featured._projected.clear()
    assert await _status(api.curate(api.CurateRequest(source_id="org-o28/demo", pool_org="pool-nope"), admin, session)) == 409
    # 名字不是渠道 org 的：直接 400，不拿它去查、更不会拿 admin token 写公司 org
    for bad in ("org-o28", "alice", "bh-archive"):
        assert await _status(api.curate(api.CurateRequest(source_id="org-o28/demo", pool_org=bad), admin, session)) == 400
        assert await _status(api.list_featured(admin, session, bad)) == 400
        assert not await pool_featured.is_curator(admin, bad, fresh=True)
    assert not [x for x in c.calls if x[0] == "create"]


async def test_platform_admin_other_pool_still_asks_bo(session, copies):
    c = _Client()
    c.add(_repo(7, "org-o28", "skill--demo"))
    admin = _platform(c)
    _dir["sub-u1"] = _DOWN  # bo 问不到：改动 503，不按令牌放行
    assert await _status(api.curate(api.CurateRequest(source_id="org-o28/demo", pool_org=OTHER), admin, session)) == 503
    assert await _status(skills_api._elevate_featured(admin, OTHER)) == 503
    assert await pool_featured.admin_read_token(admin, OTHER) is None  # 只读：不拿故障期的旧答复提权读
    assert await _status(pool_featured.admin_read_token(admin, OTHER, fresh=True)) == 503
    _dir["sub-u1"] = _member(pool_id="p9", roles=())  # 账号已挪去别的渠道，令牌没过期
    assert not await pool_featured.is_curator(admin, OTHER, fresh=True)
    assert await pool_featured.admin_read_token(admin, OTHER) is None
    _dir["sub-u1"] = Memberships(sub="s", pool_id="p1", org_id="o28", user_type="org", status="disabled", teams=(), assignments=())
    assert not await pool_featured.is_curator(admin, OTHER, fresh=True)
    assert await pool_featured.admin_read_token(admin, OTHER) is None
    # 没有渠道身份的令牌（老 bo / 关认证时 is_admin 恒真）：不算平台管理员，切不了渠道
    legacy = SkillsAccess(c, "PAT", SimpleNamespace(id="u1", username="n"), "alice", True, Tenant())
    assert not await pool_featured.is_platform_curator(legacy)
    assert not await pool_featured.is_curator(legacy, OTHER, fresh=False)
    assert not [x for x in c.calls if x[0] == "create"]


async def test_platform_admin_reads_other_pool_detail_with_admin_token(copies):
    c = _Client()
    c.add(_repo(8, OTHER, "skill--theirs"), visible=False)
    c.add(_repo(9, POOL, "skill--ours"))
    admin = _platform(c)
    repo, token = await skills_api._resolve_readable(admin, OTHER, "theirs")
    assert (repo.id, token) == (8, "ADMIN")
    assert (await skills_api._resolve_readable(admin, POOL, "ours"))[1] == "PAT"  # 自己渠道的照旧用 PAT
    assert await pool_featured.admin_read_token(admin, POOL) is None
    assert await pool_featured.admin_read_token(admin, "org-o99") is None  # 只管渠道 org，公司 org 不碰
    _dir["sub-u1"] = _member()
    assert await _status(skills_api._resolve_readable(_access(c), OTHER, "theirs")) == 404  # 渠道管理员读不到


async def test_pools_endpoint_lists_all_for_platform_admin_only():
    c = _Client()
    orgs = [
        SimpleNamespace(username="pool-p1", visibility="private", full_name="军工"),
        SimpleNamespace(username="pool-p2", visibility="private", full_name="电力"),
        SimpleNamespace(username="pool-fake", visibility="public", full_name="自建的"),
        SimpleNamespace(username="org-o28", visibility="private", full_name="28 所"),
    ]

    async def _get_org(name, *, token):
        return next((o for o in orgs if o.username == name.lower()), None)

    async def _page(*, token, page=1, limit=50):
        assert token == "ADMIN"
        return orgs if page == 1 else []

    c.get_org, c.list_all_orgs_page = _get_org, _page
    got = await api.list_pools(_platform(c))
    assert got.can_switch
    assert [(p.pool_org, p.pool_id, p.display_name, p.ready, p.own) for p in got.pools] == [
        ("pool-p1", "p1", "军工", True, True), ("pool-p2", "p2", "电力", True, False),
    ]
    _dir["sub-u1"] = _member()
    mine = await api.list_pools(_access(c))  # 渠道管理员：只有自己所在的
    assert not mine.can_switch and [p.pool_org for p in mine.pools] == ["pool-p1"]
    assert await _status(api.list_pools(_access(c, pool_admin=False))) == 403


async def test_archived_featured_of_another_pool_needs_projection():
    """恢复用 admin token 把仓库转回去：别的渠道的归档，只有 bo 投影的渠道 org 才给平台管理员看 / 恢复。"""
    c = _Client()
    admin = _platform(c)
    row = SkillArchive(repo_id=8, org=OTHER, skill_name="theirs", repo_name="skill--theirs", archived_by="u9")
    assert await skill_archive.can_manage(None, admin, row, fresh=True)
    _dir["sub-u1"] = _member()
    assert not await skill_archive.can_manage(None, _access(c), row, fresh=True)  # 渠道管理员管不到别的渠道

    async def _public(name, *, token):
        return SimpleNamespace(username=name, visibility="public", full_name=name)

    c.get_org = _public  # 有人自建的同名 pool-* org 留下的归档
    pool_featured._projected.clear()
    assert not await skill_archive.can_manage(None, _platform(c), row, fresh=True)


async def test_cross_pool_listing_needs_a_live_bo_answer(session):
    """别的渠道是拿 admin token 列的：bo 故障时不能像自己渠道那样按令牌放行。"""
    c = _Client()
    c.add(_repo(8, OTHER, "skill--theirs"), visible=False)

    async def _page(*, token, page=1, limit=50):
        return [SimpleNamespace(username=OTHER, visibility="private", full_name="电力")] if page == 1 else []

    c.list_all_orgs_page = _page
    admin = _platform(c)
    assert [i.name for i in (await api.list_featured(admin, session, OTHER)).items] == ["theirs"]
    assert (await api.list_pools(admin)).can_switch
    _dir["sub-u1"] = _DOWN
    assert await _status(api.list_featured(admin, session, OTHER)) == 503
    assert (await api.list_featured(admin, session)).pool_org == POOL  # 自己渠道的照旧能看
    pools = await api.list_pools(admin)
    assert not pools.can_switch and [p.pool_org for p in pools.pools] == [POOL]


async def test_content_writes_elevate_platform_admin_and_keep_channel_curator_pat():
    """平台管理员在本渠道和别的渠道都可写；本渠道的渠道管理员保留自己的 PAT。"""
    c = _Client()
    admin = _platform(c)
    assert (await skills_api._elevate_content(admin, OTHER)).token == "ADMIN"
    assert (await skills_api._elevate_content(admin, POOL)).token == "ADMIN"
    # 旧令牌还带渠道管理员位，但 curators 授权已撤：当前仍是超管，就不能保留写不了的 PAT。
    stale_curator_claim = _access(c, pool_admin=True, is_admin=True)
    assert (await skills_api._elevate_content(stale_curator_claim, POOL)).token == "ADMIN"
    assert (await skills_api._elevate_content(admin, "org-o28")).token == "PAT"
    _dir["sub-u1"] = _member()
    assert (await skills_api._elevate_content(_access(c), OTHER)).token == "PAT"  # 渠道管理员
    assert (await skills_api._elevate_content(_access(c), POOL)).token == "PAT"
    c.owners_admin = False  # 不是 bo 投影的
    pool_featured._projected.clear()
    assert (await skills_api._elevate_content(_platform(c), OTHER)).token == "PAT"


@pytest.mark.parametrize("current_role", ["user", None])
async def test_demoted_or_legacy_platform_admin_cannot_cross_pools(current_role, session, copies):
    c = _Client()
    c.add(_repo(8, OTHER, "skill--theirs"), visible=False)
    c.add(_repo(7, "org-o28", "skill--demo"))
    admin = _platform(c)  # 旧令牌仍声称自己是平台管理员
    _platform_roles["sub-u1"] = current_role
    _dir["sub-u1"] = _member()  # 降权后仍是有效用户，甚至是本渠道管理员
    row = SkillArchive(repo_id=8, org=OTHER, skill_name="theirs", repo_name="skill--theirs", archived_by="u9")
    assert not await pool_featured.is_curator(admin, OTHER, fresh=True)
    assert not await pool_featured.is_curator(admin, OTHER, fresh=False)
    assert await pool_featured.admin_read_token(admin, OTHER) is None
    assert not await skill_archive.can_manage(None, admin, row, fresh=False)
    assert (await skills_api._elevate_content(admin, OTHER)).token == "PAT"
    assert (await skills_api._elevate_content(admin, POOL)).token == "PAT"  # 降权后不能凭旧超管声明提权写自己渠道
    assert await _status(api.list_featured(admin, session, OTHER)) == 403
    assert await _status(api.curate(api.CurateRequest(source_id="org-o28/demo", pool_org=OTHER), admin, session)) == 403
    pools = await api.list_pools(admin)
    assert not pools.can_switch and [p.pool_org for p in pools.pools] == [POOL]
    assert not [x for x in c.calls if x[0] == "create"]


async def test_cross_pool_role_checks_always_refresh(monkeypatch):
    c = _Client()
    admin = _platform(c)
    calls = []

    async def checked(sub, pool_id):
        calls.append((sub, pool_id))
        return len(calls) == 1

    monkeypatch.setattr(skill_authz.bo_directory, "is_platform_admin", checked)
    assert await pool_featured.admin_read_token(admin, OTHER) == "ADMIN"
    assert await pool_featured.admin_read_token(admin, OTHER) is None

    assert calls == [("sub-u1", "p1"), ("sub-u1", "p1")]

    async def unavailable(sub, pool_id):
        raise DirectoryUnavailable

    monkeypatch.setattr(skill_authz.bo_directory, "is_platform_admin", unavailable)
    assert await _status(pool_featured.is_curator(admin, OTHER, fresh=True)) == 503
    assert await pool_featured.admin_read_token(admin, OTHER) is None


async def test_archive_listing_checks_platform_role_once_per_request(session, monkeypatch):
    c = _Client()
    admin = _platform(c)
    rows = [SkillArchive(repo_id=i, org=OTHER, skill_name=f"s{i}", repo_name=f"skill--s{i}", archived_by="u9")
            for i in range(20, 40)]
    session.add_all(rows)
    await session.commit()
    calls = []
    real = skill_authz.bo_directory.is_platform_admin

    async def checked(sub, pool_id):
        calls.append(sub)
        return await real(sub, pool_id)

    monkeypatch.setattr(skill_authz.bo_directory, "is_platform_admin", checked)
    assert len(await skill_archive.visible_to(session, admin)) == 20
    assert len(calls) == 1
    _platform_roles["sub-u1"] = "user"
    assert await skill_archive.visible_to(session, admin) == []
    assert len(calls) == 2  # 下一次请求不得复用上次的角色
    assert not await skill_archive.can_manage(session, admin, rows[0], fresh=True)
    assert len(calls) == 3  # 真恢复单独重新检查
    _dir["sub-u1"] = _DOWN
    assert await skill_archive.visible_to(session, admin) == []
    assert len(calls) == 4  # outage 也只查一次，不逐条等超时


async def test_channel_projection_checks_are_concurrent_and_bounded(monkeypatch):
    import asyncio

    c = _Client()
    orgs = [SimpleNamespace(username=f"pool-p{i}", visibility="private", full_name=f"P{i}") for i in range(2, 14)]

    async def page(*, token, page=1, limit=50):
        return orgs if page == 1 else []

    running = peak = 0

    async def checked(access, org):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0)
        running -= 1
        return org != "pool-p13"  # 并发校验仍拒绝非投影的 org

    c.list_all_orgs_page = page
    monkeypatch.setattr(pool_featured, "_owned_by_site_admins", checked)
    options = await pool_featured.manageable_pools(_platform(c))
    assert 1 < peak <= 4
    assert len(options) == 12 and "pool-p13" not in [o.pool_org for o in options]


async def test_first_removal_freezes_exact_company_list_and_channel_changes_do_not_follow(session):
    c = _Client()
    c.add(_repo(9, POOL, "skill--a", topics=["preset"]))
    c.add(_repo(10, POOL, "skill--b", topics=["preset"]))
    admin = _org_admin(c)
    await api.remove_company_preset(POOL, "a", admin, session)
    assert (await api.list_company_presets(admin, session)).customized
    c.repos[(POOL, "skill--b")].topics = []
    c.add(_repo(12, POOL, "skill--d", topics=["preset"]))
    assert [i.id for i in (await api.list_company_presets(admin, session)).items] == [f"{POOL}/b"]
    await api.remove_company_preset(POOL, "b", admin, session)
    got = await api.list_company_presets(admin, session)
    assert got.customized and got.items == []  # 空公司清单不恢复继承


async def test_company_preinstall_edits_reject_stale_revision(session):
    c = _Client()
    c.add(_repo(9, POOL, "skill--a", topics=["preset"]))
    admin = _org_admin(c)
    await api.remove_company_preset(POOL, "a", admin, session)
    assert await _status(api.add_company_preset(
        api.CompanyPresetRequest(skill_id=f"{POOL}/a", expected_revision=0), admin, session)) == 409
    assert (await api.list_company_presets(admin, session)).items == []


async def _new_install_environment(session, monkeypatch, tmp_path):
    from contextlib import asynccontextmanager
    from blade_hub.auth.db import UserDB

    @asynccontextmanager
    async def factory():
        yield session

    monkeypatch.setattr("blade_hub.database.async_session_factory", factory)
    monkeypatch.setattr(gitea_provisioning, "decrypt_pat", lambda _: "PAT")
    monkeypatch.setattr(gitea_service, "preset_org_names", lambda _: [])
    async def seeded(_):
        return False
    monkeypatch.setattr("blade_hub.featured_seed.is_pending", seeded)
    monkeypatch.setattr("blade_hub.featured_seed.seed_in_background", lambda *a, **kw: None)
    c = _Client()
    c.add(_repo(9, POOL, "skill--a", topics=["preset"]))
    c.add(_repo(10, POOL, "skill--b", topics=["preset"]))
    stars = set()
    async def is_starred(org, name, **kw):
        return (org, name) in stars
    async def star(org, name, **kw):
        stars.add((org, name))
    async def unstar(org, name, **kw):
        stars.discard((org, name))
    c.is_starred, c.star_repo, c.unstar_repo = is_starred, star, unstar
    monkeypatch.setattr(gitea_provisioning, "get_gitea_client", lambda: c)
    gitea_provisioning._preset_sync_at.clear()
    udb = UserDB(tmp_path / "auth.db")
    user = udb.ensure_casdoor_user("member-sub", "member", None)
    _dir["member-sub"] = _member(roles=())
    udb.set_gitea_identity(user.id, "alice", "enc", 2)
    return c, stars, udb, user


async def test_company_retracts_only_automatic_installs_and_retains_manual(session, monkeypatch, tmp_path):
    from blade_hub.routers import me
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    try:
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert stars == {(POOL, "skill--a"), (POOL, "skill--b")}
        assert udb.skill_install_intents(user.id)["9"]["source"] == "automatic"
        monkeypatch.setattr(me, "get_user_db", lambda: udb)
        await me.install_skill(POOL, "b", session=SimpleNamespace(user=user, client=c, token="PAT"))
        admin = _org_admin(c)
        await api.remove_company_preset(POOL, "a", admin, session)
        await api.remove_company_preset(POOL, "b", admin, session)
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert stars == {(POOL, "skill--b")}
        assert udb.skill_install_intents(user.id)["9"]["source"] == "automatic_removed"
        assert udb.skill_install_intents(user.id)["10"]["source"] == "manual"
        c.add(_repo(12, POOL, "skill--d", topics=["preset"]))
        gitea_provisioning._preset_sync_at.clear()
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert (POOL, "skill--d") not in stars
        assert "12" not in udb.skill_install_intents(user.id)
    finally:
        udb.close()


async def test_unknown_legacy_install_is_not_retracted(session, monkeypatch, tmp_path):
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    try:
        stars.add((POOL, "skill--a"))
        udb.mark_preset_installs(user.id, ["9", gitea_provisioning.LEGACY_CUTOVER_DONE])
        await api.remove_company_preset(POOL, "a", _org_admin(c), session)
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert (POOL, "skill--a") in stars
        assert "9" not in udb.skill_install_intents(user.id)
    finally:
        udb.close()


async def test_removed_system_install_is_restored_when_company_adds_it_back(session, monkeypatch, tmp_path):
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    try:
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        admin = _org_admin(c)
        await api.remove_company_preset(POOL, "a", admin, session)
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert (POOL, "skill--a") not in stars
        await api.add_company_preset(api.CompanyPresetRequest(skill_id=f"{POOL}/a"), admin, session)
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert (POOL, "skill--a") in stars
    finally:
        udb.close()


async def test_company_exclusion_overrides_locked_display_without_changing_other_companies(session):
    from blade_hub import company_presets
    c = _Client()
    c.add(_repo(9, POOL, "skill--a", topics=["preset", "locked"]))
    await api.remove_company_preset(POOL, "a", _org_admin(c), session)
    summary = SimpleNamespace(uninstall_disabled=True)
    await company_presets.apply_company_locks(session, [summary], [c.repos[(POOL, "skill--a")]], org_id="o28", pool_id="p1")
    assert not summary.uninstall_disabled
    summary.uninstall_disabled = True
    await company_presets.apply_company_locks(session, [summary], [c.repos[(POOL, "skill--a")]], org_id="o99", pool_id="p1")
    assert summary.uninstall_disabled


async def test_company_snapshot_uses_displayed_baseline_not_later_channel_additions(session):
    c = _Client()
    c.add(_repo(9, POOL, "skill--a", topics=["preset"]))
    c.add(_repo(10, POOL, "skill--b", topics=["preset"]))
    admin = _org_admin(c)
    c.add(_repo(12, POOL, "skill--d", topics=["preset"]))  # 页面显示 A、B 后渠道新增 D
    body = api.CompanyPresetBaseline(baseline=[{"id": f"{POOL}/a", "repo_id": 9}, {"id": f"{POOL}/b", "repo_id": 10}], expected_revision=0)
    await api.remove_company_preset(POOL, "a", admin, session, body)
    assert [i.id for i in (await api.list_company_presets(admin, session)).items] == [f"{POOL}/b"]


async def test_snapshot_rejects_same_name_replacement_and_cross_company_baseline(session):
    c = _Client()
    c.add(_repo(19, POOL, "skill--a", topics=["preset"]))
    admin = _org_admin(c)
    req = api.CompanyPresetBaseline(baseline=[{"id": f"{POOL}/a", "repo_id": 9}], expected_revision=0)
    assert await _status(api.remove_company_preset(POOL, "a", admin, session, req)) == 409
    assert not (await api.list_company_presets(admin, session)).customized
    bad = api.CompanyPresetRequest(skill_id=f"{POOL}/a", baseline=[{"id": "org-o99/secret", "repo_id": 90}], expected_revision=0)
    assert await _status(api.add_company_preset(bad, admin, session)) == 400
    assert not (await api.list_company_presets(admin, session)).customized


async def test_manual_uninstall_is_not_undone_by_later_company_edits(session, monkeypatch, tmp_path):
    from blade_hub.routers import me
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    try:
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        monkeypatch.setattr(me, "get_user_db", lambda: udb)
        await me.uninstall_skill(POOL, "a", session=SimpleNamespace(user=user, client=c, token="PAT", org_id="o28", pool_id="p1"))
        await api.remove_company_preset(POOL, "b", _org_admin(c), session)
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert (POOL, "skill--a") not in stars
        assert udb.skill_install_intents(user.id)["9"]["source"] == "manual_removed"
    finally:
        udb.close()


async def test_manual_install_during_system_retraction_wins(session, monkeypatch, tmp_path):
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    try:
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        await api.remove_company_preset(POOL, "a", _org_admin(c), session)
        async def concurrent_manual(org, name, **kw):
            udb.set_skill_install_intent(user.id, "9", "manual", org, name)
            stars.discard((org, name))
        c.unstar_repo = concurrent_manual
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert (POOL, "skill--a") in stars
        assert udb.skill_install_intents(user.id)["9"]["source"] == "manual"
    finally:
        udb.close()


async def test_moved_member_does_not_apply_former_company_policy(session, monkeypatch, tmp_path):
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    try:
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        await api.remove_company_preset(POOL, "a", _org_admin(c), session)
        _dir["member-sub"] = _member(org_id="o99", roles=())
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert (POOL, "skill--a") in stars  # 新公司仍继承 A，不能套旧令牌中的公司排除规则
    finally:
        udb.close()


async def test_stale_company_claim_cannot_bypass_locked_uninstall(session, monkeypatch, tmp_path):
    from blade_hub.routers import me
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    try:
        c.repos[(POOL, "skill--a")].topics = ["preset", "locked"]
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        await api.remove_company_preset(POOL, "a", _org_admin(c), session)
        monkeypatch.setattr(me, "get_user_db", lambda: udb)
        _dir[f"sub-{user.id}"] = _member(org_id="o99", roles=())
        gsession = SimpleNamespace(user=user, client=c, token="PAT", username="alice", org_id="o28", pool_id="p1")
        assert await _status(me.uninstall_skill(POOL, "a", session=gsession)) == 403
        assert (POOL, "skill--a") in stars
    finally:
        udb.close()


async def test_untouched_company_follows_channel_removal_for_known_system_installs(session, monkeypatch, tmp_path):
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    try:
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        c.repos[(POOL, "skill--a")].topics = []
        gitea_provisioning._preset_sync_at.clear()
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert stars == {(POOL, "skill--b")}
        assert udb.skill_install_intents(user.id)["9"]["source"] == "automatic_removed"
    finally:
        udb.close()


async def test_preset_sync_forces_membership_only_when_sync_due(session, monkeypatch, tmp_path):
    from blade_hub.auth import bo_directory
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    calls = []
    real = bo_directory.get_memberships_checked
    async def checked(sub, *, force=False, stale_ok=True):
        calls.append((force, stale_ok))
        return await real(sub, force=force, stale_ok=stale_ok)
    monkeypatch.setattr(bo_directory, "get_memberships_checked", checked)
    try:
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert calls == [(False, False), (True, False)]
        calls.clear()
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert calls == [(False, False)]
        await api.remove_company_preset(POOL, "a", _org_admin(c), session)
        calls.clear()
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert calls == [(False, False), (True, False)]
        assert (POOL, "skill--a") not in stars
    finally:
        udb.close()


@pytest.mark.parametrize("kept_original", [True, False])
async def test_customized_company_carries_legacy_platform_choice(session, monkeypatch, tmp_path, kept_original):
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    try:
        parent = _repo(1, "featured", "skill--a", topics=["preset"])
        c.add(parent)
        c.repos[(POOL, "skill--a")].fork = True
        c.repos[(POOL, "skill--a")].parent = parent
        monkeypatch.setattr(gitea_service, "preset_org_names", lambda _: ["featured"])
        udb.mark_preset_installs(user.id, [], set_legacy_flag=True)
        if kept_original:
            stars.add(("featured", "skill--a"))
        await api.remove_company_preset(POOL, "b", _org_admin(c), session)
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert stars == ({(POOL, "skill--a")} if kept_original else set())
        assert "9" in udb.preset_installs_seen(user.id)
        assert "9" not in udb.skill_install_intents(user.id)  # 延续旧选择，不能记成可收回自动安装
    finally:
        udb.close()


@pytest.mark.parametrize("manual_install_race", [True, False])
async def test_manual_removal_during_retraction_compensation_wins(session, monkeypatch, tmp_path, manual_install_race):
    from blade_hub import company_presets
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    try:
        stars.add((POOL, "skill--a"))
        udb.set_skill_install_intent(user.id, "9", "automatic", POOL, "skill--a")
        reads = 0
        async def changing_policy(org_id):
            nonlocal reads
            reads += 1
            return (True, 1 if reads == 1 else 2)
        monkeypatch.setattr(company_presets, "install_policy", changing_policy)
        first = True
        async def concurrent_unstar(org, name, **kw):
            nonlocal first
            if first and manual_install_race:
                udb.set_skill_install_intent(user.id, "9", "manual", org, name)
            first = False
            stars.discard((org, name))
        async def concurrent_star(org, name, **kw):
            # 用户卸载发生在补偿 star 已发出但尚未完成期间。
            udb.set_skill_install_intent(user.id, "9", "manual_removed", org, name)
            stars.discard((org, name))
            stars.add((org, name))
        c.unstar_repo, c.star_repo = concurrent_unstar, concurrent_star
        await gitea_provisioning._remove_automatic_not_selected(c, udb, user.id, "PAT", set(), "o28", 1, True)
        assert (POOL, "skill--a") not in stars
        assert udb.skill_install_intents(user.id)["9"]["source"] == "manual_removed"
    finally:
        udb.close()


async def test_recreated_inherited_default_suppresses_stale_company_row_and_freezes_once(session):
    c = _Client()
    c.add(_repo(19, POOL, "skill--a", topics=["preset"]))
    c.add(_repo(10, POOL, "skill--b", topics=["preset"]))
    session.add(CompanyPreset(company_org="org-o28", repo_id=9, skill_org=POOL, skill_name="a", set_by="u2"))
    await session.commit()
    admin = _org_admin(c)
    got = await api.list_company_presets(admin, session)
    assert [(i.id, i.repo_id) for i in got.items] == [(f"{POOL}/a", 19), (f"{POOL}/b", 10)]
    await api.remove_company_preset(POOL, "b", admin, session)
    got = await api.list_company_presets(admin, session)
    assert [(i.id, i.repo_id) for i in got.items] == [(f"{POOL}/a", 19)]


async def test_automatic_retraction_follows_repository_id_after_move(session, monkeypatch, tmp_path):
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    try:
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        await api.remove_company_preset(POOL, "a", _org_admin(c), session)
        moved = c.repos.pop((POOL, "skill--a"))
        moved.owner_login, moved.name = "org-o28", "skill--moved"
        c.add(moved)
        stars.discard((POOL, "skill--a"))
        stars.add(("org-o28", "skill--moved"))
        async def by_id(rid, **kw):
            return next((r for r in c.repos.values() if r.id == rid), None)
        c.get_repo_by_id = by_id
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert ("org-o28", "skill--moved") not in stars
        intent = udb.skill_install_intents(user.id)["9"]
        assert intent["source"] == "automatic_removed" and intent["repo_name"] == "skill--moved"
    finally:
        udb.close()


async def test_individual_retracts_former_company_automatic_items_but_preserves_channel_semantics(session, monkeypatch, tmp_path):
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    try:
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        for rid, name, source in [(11, "auto", "automatic"), (12, "manual", "manual")]:
            c.add(_repo(rid, "org-o28", "skill--"+name))
            stars.add(("org-o28", "skill--"+name))
            udb.set_skill_install_intent(user.id, str(rid), source, "org-o28", "skill--"+name)
        _dir["member-sub"] = _member(org_id="", roles=())
        c.repos[(POOL, "skill--b")].topics = []
        gitea_provisioning._preset_sync_at.clear()
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert ("org-o28", "skill--auto") not in stars
        assert ("org-o28", "skill--manual") in stars
        assert (POOL, "skill--b") in stars  # 个人用户的渠道取消行为保持原样
    finally:
        udb.close()


@pytest.mark.parametrize("manual", [False, True])
async def test_company_only_pool_install_is_retracted_after_becoming_individual(session, monkeypatch, tmp_path, manual):
    c, stars, udb, user = await _new_install_environment(session, monkeypatch, tmp_path)
    try:
        c.add(_repo(20, POOL, "skill--extra", topics=[]))
        await api.add_company_preset(api.CompanyPresetRequest(skill_id=f"{POOL}/extra"), _org_admin(c), session)
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert udb.skill_install_intents(user.id)["20"]["source"] == "company_automatic"
        if manual:
            udb.set_skill_install_intent(user.id, "20", "manual", POOL, "skill--extra")
        _dir["member-sub"] = _member(org_id="", roles=())
        gitea_provisioning._preset_sync_at.clear()
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1", org_id="o28")
        assert ((POOL, "skill--extra") in stars) == manual
        assert udb.skill_install_intents(user.id)["20"]["source"] == ("manual" if manual else "company_automatic_removed")
        assert udb.skill_install_intents(user.id)["9"]["source"] == "automatic"
        c.repos[(POOL, "skill--a")].topics = []
        gitea_provisioning._preset_sync_at.clear()
        await gitea_provisioning._maybe_install_presets(user, udb=udb, pool_id="p1")
        assert (POOL, "skill--a") in stars  # 已接续为渠道来源，个人用户取消不收回
    finally:
        udb.close()

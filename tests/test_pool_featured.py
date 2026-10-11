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
from blade_hub.skill_acl_models import CompanyPreset, PoolFeaturedItem, SkillArchive, SkillAudit, SkillDeparture, SkillScope

POOL = "pool-p1"


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite://")
    tables = [t.__table__ for t in (SkillAudit, PoolFeaturedItem, CompanyPreset, SkillScope, SkillDeparture, SkillArchive)]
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
    _dir.clear()
    _dir["sub-u1"] = _member()

    async def _checked(sub, *, force=False, stale_ok=True):
        if _dir.get(sub) is _DOWN:
            raise DirectoryUnavailable
        return _dir.get(sub)

    monkeypatch.setattr(skill_authz.bo_directory, "directory_enabled", lambda: True)
    monkeypatch.setattr(skill_authz.bo_directory, "get_memberships_checked", _checked)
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


async def test_login_installs_company_presets_the_user_can_see(session, monkeypatch):
    c = _Client()
    c.add(_repo(9, POOL, "skill--hello"))
    c.add(_repo(11, "org-o28", "skill--demo"))
    c.add(_repo(12, "org-o28", "skill--hidden"), visible=False)
    c.add(_repo(13, "org-o28", "skill--moved"))

    async def _presets(org_id):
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

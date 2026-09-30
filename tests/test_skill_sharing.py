"""P2：分享接口——谁能分享、能分享到哪（设计稿 §6）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from blade_hub import skill_authz, skill_owners, skill_scopes
from blade_hub.auth.bo_directory import DirectoryUnavailable, Memberships, TeamRef
from blade_hub.config import settings
from blade_hub.gitea.access import SkillsAccess, Tenant
from blade_hub.gitea.errors import GiteaError, GiteaNotFound
from blade_hub.routers import skills as skills_api
from blade_hub.routers import skill_sharing as api
from blade_hub.skill_acl_models import SkillAudit, SkillOwner, SkillScope

T1 = "3f2a9c1e-7b44-4d10-9a6e-0c5d8e2b1f77"
T2 = "aaaaaaaa-0000-4000-8000-000000000002"


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[SkillAudit.__table__, SkillOwner.__table__, SkillScope.__table__])
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()


class _Client:
    def __init__(self, admin_bit=False):
        self.admin_bit = admin_bit
        self.calls: list[tuple] = []
        self.add_error: Exception | None = None

    async def get_repo(self, org, name, *, token):
        if name.lower() != "skill--demo":  # Gitea 解析名字不分大小写
            return None
        return SimpleNamespace(id=1, owner_login=org, name=name, permissions=SimpleNamespace(admin=self.admin_bit))

    async def get_org(self, name, *, token):
        return SimpleNamespace(username=name, full_name="28所")

    async def find_team_id(self, org, name, *, token):
        return {"t-3f2a9c1e7b44": 7, "t-aaaaaaaa0000": 8, "all": 9}.get(name)

    async def add_team_repo(self, team_id, org, repo, *, token):
        if self.add_error:
            raise self.add_error
        self.calls.append(("add", team_id, token))

    async def remove_team_repo(self, team_id, org, repo, *, token):
        self.calls.append(("remove", team_id, token))


_DOWN = object()  # bo 此刻答不上来


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    monkeypatch.setattr(skill_authz, "get_user_db", lambda: SimpleNamespace(get_provider_sub=lambda uid: f"sub-{uid}"))
    _dir.clear()
    _stale.clear()
    _dir["sub-u1"] = _member("o28", [(T1, "项目一组")])
    _dir["sub-u2"] = _member("o28", [])

    async def _checked(sub, *, force=False):
        # 和真的一致（真的那份在 test_bo_directory.py 里测）：bo 答不上来时，
        # 强制取一定失败；不强制时有旧值就沿用，没有才失败
        if _dir.get(sub) is _DOWN:
            if force or _stale.get(sub) is None:
                raise DirectoryUnavailable
            return _stale[sub]
        return _dir.get(sub)

    monkeypatch.setattr(skill_authz.bo_directory, "directory_enabled", lambda: True)
    monkeypatch.setattr(skill_authz.bo_directory, "get_memberships_checked", _checked)


_stale: dict[str, Memberships | None] = {}
_dir: dict[str, object] = {}


def _member(org_id, teams, status="active"):
    return Memberships(
        sub="s", pool_id="p1", org_id=org_id, user_type="org", status=status,
        teams=tuple(TeamRef(id=i, kind="team", name=n, role="member") for i, n in teams), assignments=(),
    )


def _access(client, uid="u1", org_id="o28"):
    return SkillsAccess(client, "PAT", SimpleNamespace(id=uid), "alice", False, Tenant(pool_id="p1", org_id=org_id))


def _body(scope_type="team", scope_id=T1, permission="read"):
    return api.ScopeRequest(scope_type=scope_type, scope_id=scope_id, permission=permission)


async def _status(coro) -> int:
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code


async def test_owner_shares_to_own_team_and_company_then_lists_and_revokes(session):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    c = _Client()
    await api.grant_scope("org-o28", "demo", _body(scope_id=T1.upper()), _access(c), session)
    await api.grant_scope("org-o28", "demo", _body("org", "O28"), _access(c), session)
    assert c.calls == [("add", 7, "ADMIN"), ("add", 9, "ADMIN")]  # 用 admin token，不是用户 PAT

    got = (await api.list_scopes("org-o28", "demo", _access(c), session)).scopes
    assert [(s.scope_type, s.scope_id, s.name, s.permission) for s in got] == [
        ("team", T1, "项目一组", "read"), ("org", "o28", "28所", "read"),
    ]
    await api.revoke_scope("org-o28", "demo", "team", T1, _access(c), session)
    assert c.calls[-1] == ("remove", 7, "ADMIN")
    assert [s.scope_type for s in (await api.list_scopes("org-o28", "demo", _access(c), session)).scopes] == ["org"]


async def test_only_the_recorded_owner_in_the_same_company_may_manage(session):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    # 有 admin 位但不是登记的 owner（管理员代行是另一个 PR）
    other = _access(_Client(admin_bit=True), uid="u2")
    assert await _status(api.grant_scope("org-o28", "demo", _body("org", "o28"), other, session)) == 403
    assert await _status(api.list_scopes("org-o28", "demo", other, session)) == 403
    assert await _status(api.revoke_scope("org-o28", "demo", "org", "o28", other, session)) == 403
    # 令牌说 owner 已经不在这家公司 / 成了个人用户
    for org_id in ("o15", ""):
        moved = _access(_Client(), org_id=org_id)
        assert await _status(api.grant_scope("org-o28", "demo", _body("org", "o28"), moved, session)) == 403
    # 个人名下的、不存在的
    assert await _status(api.grant_scope("alice", "demo", _body(), _access(_Client()), session)) == 400
    assert await _status(api.grant_scope("org-o28", "nope", _body(), _access(_Client()), session)) == 404
    assert await skill_scopes.list_for(session, 1) == []


async def test_bo_not_the_token_decides_whether_the_owner_is_still_here(session):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    c = _Client()
    await api.grant_scope("org-o28", "demo", _body("org", "o28"), _access(c), session)
    c.calls.clear()
    calls = (
        lambda: api.grant_scope("org-o28", "demo", _body("org", "o28"), _access(c), session),
        lambda: api.grant_scope("org-o28", "demo", _body(), _access(c), session),
        lambda: api.revoke_scope("org-o28", "demo", "org", "o28", _access(c), session),
    )
    # 令牌还写着 o28，但人已经调走 / 被停用 / bo 里查无此人：分享到公司也不行
    for now in (_member("o15", [(T1, "x")]), _member("o28", [(T1, "x")], status="disabled"), None):
        _dir["sub-u1"] = now
        for call in calls:
            assert await _status(call()) == 403
    # bo 答不上来：改动一律 503，哪怕缓存里还留着"他在"
    _stale["sub-u1"] = _member("o28", [(T1, "项目一组")])
    _dir["sub-u1"] = _DOWN
    for call in calls:
        assert await _status(call()) == 503
    assert c.calls == [] and len(await skill_scopes.list_for(session, 1)) == 1
    # 只读的列表可以用旧值
    got = (await api.list_scopes("org-o28", "demo", _access(c), session)).scopes
    assert [(x.scope_type, x.name) for x in got] == [("org", "28所")]


async def test_without_a_directory_the_token_is_all_there_is(session, monkeypatch):
    monkeypatch.setattr(skill_authz.bo_directory, "directory_enabled", lambda: False)
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    c = _Client()
    await api.grant_scope("org-o28", "demo", _body("org", "o28"), _access(c), session)
    assert await _status(api.grant_scope("org-o28", "demo", _body(), _access(c), session)) == 503  # Team 无从确认
    assert [t.scope_type for t in (await api.share_targets(_access(c))).targets] == ["org"]


async def test_unrecorded_skill_falls_back_to_the_admin_bit(session):
    await api.grant_scope("org-o28", "demo", _body("org", "o28"), _access(_Client(admin_bit=True)), session)
    assert await _status(
        api.grant_scope("org-o28", "demo", _body("org", "o28"), _access(_Client(admin_bit=False)), session)
    ) == 403


async def test_team_target_must_be_one_of_my_own_teams(session):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    c = _Client()
    # 本公司里真实存在的 Team，但我不在里面
    assert await _status(api.grant_scope("org-o28", "demo", _body(scope_id=T2), _access(c), session)) == 403
    # 目录里不是 Team 的成员关系不算
    _dir["sub-u1"] = Memberships(
        sub="s", pool_id="p1", org_id="o28", user_type="org", status="active",
        teams=(TeamRef(id=T1, kind="department", name="x", role="member"),), assignments=(),
    )
    assert await _status(api.grant_scope("org-o28", "demo", _body(), _access(c), session)) == 403
    assert c.calls == [] and await skill_scopes.list_for(session, 1) == []

    # 退出 Team 之后仍能把以前发到那里的撤回来
    _dir["sub-u1"] = _member("o28", [(T1, "项目一组")])
    await api.grant_scope("ORG-O28", "demo", _body(), _access(c), session)
    _dir["sub-u1"] = _member("o28", [])
    got = (await api.list_scopes("org-o28", "demo", _access(c), session)).scopes
    assert [(x.scope_type, x.name) for x in got] == [("team", None)]  # 已不在的 Team 不透露名字
    await api.revoke_scope("org-o28", "demo", "team", T1, _access(c), session)
    assert await skill_scopes.list_for(session, 1) == []


async def test_error_mapping_and_disabled_feature(session, monkeypatch):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    assert await _status(api.grant_scope("org-o28", "demo", _body(permission="write"), _access(_Client()), session)) == 400
    assert await _status(api.grant_scope("org-o28", "demo", _body("org", "o15"), _access(_Client()), session)) == 400
    for err, want in ((GiteaError(500, "boom"), 500), (GiteaNotFound(404, "gone"), 404), (GiteaError(403, "token"), 503), (RuntimeError("?"), 500)):
        c = _Client()
        c.add_error = err
        assert await _status(api.grant_scope("org-o28", "demo", _body("org", "o28"), _access(c), session)) == want
    assert await skill_scopes.list_for(session, 1) == []

    # 回滚自己出错不能盖掉真正的原因
    async def _bad_rollback():
        raise RuntimeError("connection lost")

    monkeypatch.setattr(session, "rollback", _bad_rollback)
    assert await _status(api.grant_scope("org-o28", "demo", _body("org", "o15"), _access(_Client()), session)) == 400
    monkeypatch.undo()
    monkeypatch.setattr(skill_authz, "get_user_db", lambda: SimpleNamespace(get_provider_sub=lambda uid: f"sub-{uid}"))
    monkeypatch.setattr(skill_authz.bo_directory, "directory_enabled", lambda: False)

    # 功能没开：先判权限再报 503，不向无关的人透露
    monkeypatch.setattr(settings, "gitea_admin_token", "")
    assert await _status(api.grant_scope("org-o28", "demo", _body("org", "o28"), _access(_Client()), session)) == 503
    assert await _status(api.grant_scope("org-o28", "demo", _body("org", "o28"), _access(_Client(), uid="u2"), session)) == 403


def test_request_body_only_accepts_known_values():
    from pydantic import ValidationError

    for bad in ({"scope_type": "user", "scope_id": "x"}, {"scope_type": "team", "scope_id": ""},
                {"scope_type": "team", "scope_id": "x" * 65}, {"scope_type": "org", "scope_id": "o28", "permission": "admin"}):
        with pytest.raises(ValidationError):
            api.ScopeRequest(**bad)


async def test_share_targets_are_my_company_plus_my_teams():
    c = _Client()
    _dir["sub-u1"] = _member("o28", [(T2, "B 组"), (T1, "A 组")])
    got = (await api.share_targets(_access(c))).targets
    assert [(t.scope_type, t.scope_id, t.name) for t in got] == [
        ("org", "o28", "28所"), ("team", T1, "A 组"), ("team", T2, "B 组"),  # Team 按名字排
    ]
    _dir["sub-u1"] = _member("o15", [(T1, "x")])  # 令牌和 bo 对不上
    assert (await api.share_targets(_access(c))).targets == []
    assert (await api.share_targets(_access(c, org_id=None))).targets == []  # 个人用户


async def test_legacy_point_to_point_share_refuses_company_skills(session):
    body = skills_api.ShareRequest(username="bob")
    assert await _status(skills_api.share_skill("org-o28", "demo", body, _access(_Client(admin_bit=True)), session)) == 400
    assert await _status(skills_api.share_skill("ORG-o28", "demo", body, _access(_Client(admin_bit=True)), session)) == 400


async def test_company_skills_keep_the_legacy_dialog_only_to_revoke_existing_shares():
    from blade_hub.gitea import service
    from blade_hub.gitea.models import GiteaPermissions, GiteaRepo, GiteaUser
    from blade_hub.skill_share_models import SkillShare

    def _detail(owner):
        repo = GiteaRepo(
            id=1, name="skill--demo", full_name=f"{owner}/skill--demo", owner=GiteaUser(id=9, login=owner),
            permissions=GiteaPermissions(admin=True, push=True, pull=True),
        )
        view = service.SkillView(
            repo=repo, topics=[], latest_release=None, skill_md_ref="main", has_tools_file=False,
            skill_md_text="---\nname: demo\ndescription: d\n---\n",
        )
        return service.view_to_detail(view, gitea_username="alice", starred_repo_ids=None)

    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[SkillShare.__table__])
    async with AsyncSession(engine, expire_on_commit=False) as db:
        mine = await skills_api._limit_legacy_share(_detail("alice"), db, "alice", "demo")
        assert (mine.can_share, mine.can_add_share) == (True, True)  # 个人名下的照旧

        d = await skills_api._limit_legacy_share(_detail("org-o28"), db, "org-o28", "demo")
        assert (d.can_share, d.can_add_share) == (False, False)  # 没有存量：不亮弹窗

        db.add(SkillShare(skill_org="org-o28", skill_name="demo", recipient_user_id="u9", sharer_user_id="u1"))
        await db.commit()
        d = await skills_api._limit_legacy_share(_detail("Org-O28"), db, "ORG-O28", "Demo")
        assert (d.can_share, d.can_add_share) == (True, False)  # 有存量：能打开，只能撤回
    await engine.dispose()

    class Broken:
        async def exec(self, stmt):
            raise RuntimeError("db down")

        async def rollback(self):
            pass

    d = await skills_api._limit_legacy_share(_detail("org-o28"), Broken(), "org-o28", "demo")
    assert d.can_share is True  # 查不了就留着入口


def test_detail_offers_the_scope_panel_to_the_owner_of_a_company_skill():
    from blade_hub.gitea import service
    from blade_hub.gitea.models import GiteaPermissions, GiteaRepo, GiteaUser

    def _detail(owner, owners=None):
        repo = GiteaRepo(
            id=1, name="skill--demo", full_name=f"{owner}/skill--demo", owner=GiteaUser(id=9, login=owner),
            permissions=GiteaPermissions(admin=True, push=True, pull=True),
        )
        view = service.SkillView(
            repo=repo, topics=[], latest_release=None, skill_md_ref="main", has_tools_file=False,
            skill_md_text="---\nname: demo\ndescription: d\n---\n",
        )
        return service.view_to_detail(view, gitea_username="alice", starred_repo_ids=None, owners=owners)

    assert _detail("alice").can_manage_scopes is False  # 个人名下的没有 Team / 公司可分享
    assert _detail("org-o28").can_manage_scopes is True  # 没登记，退回 admin 位
    assert _detail("org-o28", {1: False}).can_manage_scopes is False  # 有 admin 位但登记的 owner 不是我
    assert _detail("Org-O28", {1: True}).can_manage_scopes is True


def test_scope_panel_is_offered_only_to_callers_the_endpoints_would_accept(monkeypatch):
    from blade_hub.models import SkillDetail

    def _detail(skill_id="org-o28/demo", flag=True):
        return SkillDetail(id=skill_id, name="demo", description="", content="", can_manage_scopes=flag)

    def _shown(access, **kw):
        return skills_api._limit_scope_panel(_detail(**kw), access).can_manage_scopes

    c = _Client()
    assert _shown(_access(c)) is True
    assert _shown(_access(c), skill_id="Org-O28/demo") is True
    assert _shown(_access(c), flag=False) is False  # 不是 owner
    # 没登记 owner 的老 skill 上有 admin 位、但不是这家公司的人：别家公司、个人用户 / 平台管理员
    assert _shown(_access(c, org_id="o15")) is False
    assert _shown(_access(c, org_id=None)) is False
    monkeypatch.setattr(settings, "gitea_admin_token", "")
    assert _shown(_access(c)) is False  # 功能没开，亮出来每次勾选都是 503


async def test_directory_failure_is_not_reported_as_a_disabled_account(session):
    # 226 上的实况：bh 的服务密钥没有 memberships:read，bo 一律 403，也没有旧值可用
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    c = _Client()
    _dir["sub-u1"] = _DOWN

    # 只读的照常能看：公司这个目标靠令牌就能给，Team 取不到就不列
    assert [t.scope_type for t in (await api.share_targets(_access(c))).targets] == ["org"]
    assert (await api.list_scopes("org-o28", "demo", _access(c), session)).scopes == []

    # 改动类：503 + 如实说明，不能说成"你的账号当前不可用"
    for call in (
        lambda: api.grant_scope("org-o28", "demo", _body("org", "o28"), _access(c), session),
        lambda: api.revoke_scope("org-o28", "demo", "org", "o28", _access(c), session),
    ):
        with pytest.raises(HTTPException) as exc:
            await call()
        assert exc.value.status_code == 503 and exc.value.detail == skill_authz.UNAVAILABLE
    assert c.calls == []


class _DeleteClient(_Client):
    def __init__(self, admin_bit=False, owner="org-o28"):
        super().__init__(admin_bit)
        self.owner = owner
        self.deleted: list[tuple] = []
        self.now_id = 1  # 这个名字现在对应的仓库 id（admin token 复核时看到的）
        self.admin_delete_error: Exception | None = None
        self.admin_get_error: Exception | None = None

    async def get_repo(self, org, name, *, token):
        if token == "ADMIN" and self.admin_get_error:
            raise self.admin_get_error
        repo = await super().get_repo(self.owner, name, token=token)
        if token == "ADMIN" and repo is not None:
            if self.now_id is None:
                return None
            repo.id = self.now_id
        return repo

    async def delete_repo(self, org, name, *, token):
        if token == "PAT" and self.owner.startswith("org-"):
            raise GiteaError(403, "must be org owner")  # Gitea：协作者删不了 org 的仓库
        if token == "ADMIN" and self.admin_delete_error:
            raise self.admin_delete_error
        self.deleted.append((org, name, token))


async def test_owner_deletes_a_company_skill_through_bh(session, monkeypatch):
    from blade_hub.skill_share_models import SkillShare

    monkeypatch.setattr(skills_api, "_elevate_for_preset", lambda access, org: access)
    monkeypatch.setattr(skills_api.gitea_service, "preset_skill_rank", lambda: {})
    async with session.bind.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[SkillShare.__table__])
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")

    # 不是 owner（哪怕有 admin 位）、不在这家公司、bo 答不上来：都删不了，Gitea 没被碰
    c = _DeleteClient(admin_bit=True)
    assert await _status(skills_api.delete_skill("org-o28", "demo", _access(c, uid="u2"), session)) == 403
    assert await _status(skills_api.delete_skill("org-o28", "demo", _access(c, org_id="o15"), session)) == 403
    _dir["sub-u1"] = _DOWN
    assert await _status(skills_api.delete_skill("org-o28", "demo", _access(c), session)) == 503
    _dir["sub-u1"] = _member("o28", [])
    assert c.deleted == [] and await skill_owners.owner_of(session, 1) == "u1"

    # owner：bh 用 admin token 代删，登记和老的按人分享一并清掉——换个大小写的路径来删也一样
    session.add(SkillShare(skill_org="org-o28", skill_name="demo", recipient_user_id="u9", sharer_user_id="u1"))
    await session.commit()
    c.owner = "ORG-O28"
    await skills_api.delete_skill("ORG-O28", "Demo", _access(c), session)
    assert c.deleted == [("ORG-O28", "skill--Demo", "ADMIN")]
    assert await skill_owners.owner_of(session, 1) is None
    assert (await session.exec(select(SkillShare))).all() == []

    # 个人名下的不变：用自己的 PAT，由 Gitea 判
    p = _DeleteClient(owner="alice")
    await skills_api.delete_skill("alice", "demo", _access(p), session)
    assert p.deleted == [("alice", "skill--demo", "PAT")]


async def test_company_delete_guards(session, monkeypatch):
    from blade_hub.auth.bo_directory import Assignment
    from blade_hub.skill_share_models import SkillShare

    monkeypatch.setattr(skills_api, "_elevate_for_preset", lambda access, org: access)
    monkeypatch.setattr(skills_api.gitea_service, "preset_skill_rank", lambda: {})
    async with session.bind.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[SkillShare.__table__])
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")

    # 判完权限、动手之前，名字下已经换成了别的仓库（或没了）：不删
    for now in (2, None):
        c = _DeleteClient()
        c.now_id = now
        assert await _status(skills_api.delete_skill("org-o28", "demo", _access(c), session)) == 409
        assert c.deleted == []

    # admin token 失效 / 权限不够：是功能不可用，不是"你无权删除"
    for field in ("admin_delete_error", "admin_get_error"):
        for code in (401, 403):
            c = _DeleteClient()
            setattr(c, field, GiteaError(code, "token"))
            assert await _status(skills_api.delete_skill("org-o28", "demo", _access(c), session)) == 503
            assert c.deleted == []
    monkeypatch.setattr(settings, "gitea_admin_token", "")
    assert await _status(skills_api.delete_skill("org-o28", "demo", _access(_DeleteClient()), session)) == 503
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    assert await skill_owners.owner_of(session, 1) == "u1"  # 都没删成，登记还在

    # 本公司的组织管理员可以代删——要 bo 此刻确认他有这个授权，光令牌里写着不算
    def _admin(uid, org_id="o28"):
        a = _access(_DeleteClient(), uid=uid, org_id=org_id)
        return SkillsAccess(a.client, a.token, a.user, a.gitea_username, False,
                            Tenant(pool_id="p1", org_id=org_id, is_org_admin=True))

    _dir["sub-u2"] = _member("o28", [])  # bo 说他只是普通成员
    assert await _status(skills_api.delete_skill("org-o28", "demo", _admin("u2"), session)) == 403
    granted = _member("o28", [])
    _dir["sub-u2"] = Memberships(
        sub=granted.sub, pool_id=granted.pool_id, org_id="o28", user_type="org", status="active", teams=(),
        assignments=(Assignment(role="org_admin", scope_type="org", scope_id="o15"),),  # 是别家公司的管理员
    )
    assert await _status(skills_api.delete_skill("org-o28", "demo", _admin("u2"), session)) == 403
    _dir["sub-u2"] = Memberships(
        sub=granted.sub, pool_id=granted.pool_id, org_id="o28", user_type="org", status="active", teams=(),
        assignments=(Assignment(role="org_admin", scope_type="pool", scope_id="o28"),),  # 范围类型不对
    )
    assert await _status(skills_api.delete_skill("org-o28", "demo", _admin("u2"), session)) == 403
    _dir["sub-u2"] = Memberships(
        sub=granted.sub, pool_id=granted.pool_id, org_id="o28", user_type="org", status="active", teams=(),
        assignments=(Assignment(role="org_admin", scope_type="org", scope_id="o28"),),
    )
    acc = _admin("u2")
    await skills_api.delete_skill("org-o28", "demo", acc, session)
    assert acc.client.deleted == [("org-o28", "skill--demo", "ADMIN")]

    # 组织管理员代行只开给删除，分享仍然只有 owner
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    assert await _status(api.grant_scope("org-o28", "demo", _body("org", "o28"), _admin("u2"), session)) == 403

    # 没登记 owner 的老 skill：有 admin 协作者位也不能删（那个位不只创建者有），
    # 只有经 bo 确认的组织管理员能删。分享仍可退回 admin 位（见上面的测试）。
    await skill_owners.forget(session, 1)
    for bit in (False, True):
        c = _DeleteClient(admin_bit=bit)
        assert await _status(skills_api.delete_skill("org-o28", "demo", _access(c), session)) == 403
        assert c.deleted == []
    acc = _admin("u2")
    await skills_api.delete_skill("org-o28", "demo", acc, session)
    assert acc.client.deleted == [("org-o28", "skill--demo", "ADMIN")]


async def test_elevated_delete_and_same_name_create_take_turns(session, monkeypatch):
    import asyncio

    from blade_hub.skill_share_models import SkillShare

    monkeypatch.setattr(skills_api, "_elevate_for_preset", lambda access, org: access)
    monkeypatch.setattr(skills_api.gitea_service, "preset_skill_rank", lambda: {})
    async with session.bind.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[SkillShare.__table__])
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")

    verified, go = asyncio.Event(), asyncio.Event()
    order: list[str] = []

    class Slow(_DeleteClient):
        async def get_repo(self, org, name, *, token):
            repo = await super().get_repo(org, name, token=token)
            if token == "ADMIN":
                verified.set()
                await go.wait()  # 卡在"复核完、还没删"
            return repo

        async def delete_repo(self, org, name, *, token):
            order.append("delete")
            await super().delete_repo(org, name, token=token)

    c = Slow()
    deleting = asyncio.create_task(skills_api.delete_skill("org-o28", "demo", _access(c), session))
    await verified.wait()

    async def _recreate():  # 另一个请求此时想同名新建（大小写不同也是同一个名字）
        async with skill_scopes.name_lock("ORG-O28", "skill--Demo"):
            order.append("create")

    creating = asyncio.create_task(_recreate())
    await asyncio.sleep(0.05)
    assert order == []  # 新建被挡在删除后面，插不进"复核"和"删除"之间
    go.set()
    await asyncio.gather(deleting, creating)
    assert order == ["delete", "create"] and skill_scopes._locks == {}


async def test_failed_company_create_rolls_back_only_its_own_repo(monkeypatch):
    calls: list[tuple] = []

    class C:
        now_id: int | None = 7

        async def get_repo(self, org, name, *, token):
            calls.append(("get", token))
            return None if self.now_id is None else SimpleNamespace(id=self.now_id)

        async def delete_repo(self, org, name, *, token):
            calls.append(("delete", org, name, token))

    c = C()
    access = _access(c)
    await skills_api._rollback_company_repo(access, "org-o28", "skill--demo", 7)
    assert calls == [("get", "ADMIN"), ("delete", "org-o28", "skill--demo", "ADMIN")]

    # 名字下已经换成别人新建的，或已经没了：不删
    for now in (8, None):
        calls.clear()
        c.now_id = now
        await skills_api._rollback_company_repo(access, "org-o28", "skill--demo", 7)
        assert calls == [("get", "ADMIN")]

    # 回滚自己出错不往外抛（外层还要把原始错误报给用户）
    async def _boom(org, name, *, token):
        raise GiteaError(500, "boom")

    c.now_id = 7
    c.delete_repo = _boom
    await skills_api._rollback_company_repo(access, "org-o28", "skill--demo", 7)
    assert skill_scopes._locks == {}


async def test_company_create_holds_the_name_lock_until_the_first_upload_is_done(monkeypatch):
    import asyncio

    uploading, go = asyncio.Event(), asyncio.Event()
    order: list[str] = []

    class C(_Client):
        async def create_repo_in_org(self, org, name, *, token, **kw):
            order.append("create")
            return SimpleNamespace(id=42)

        async def add_collaborator(self, *a, **kw):
            order.append("collab")

        async def star_repo(self, *a, **kw):
            pass

    async def _upload(access, **kw):
        uploading.set()
        await go.wait()  # 首次上传进行中
        order.append("upload")

    async def _record(*a):
        pass

    async def _aread():
        import io, zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("SKILL.md", "---\nname: demo\ndescription: d\n---\n")
        return buf.getvalue()

    monkeypatch.setattr(skills_api, "_sync_skill_to_branch", _upload)
    monkeypatch.setattr(skills_api, "_skill_presets", lambda: [])
    monkeypatch.setattr(skills_api.skill_owners, "record", _record)
    creating = asyncio.create_task(
        skills_api.create_skill("demo", None, "", SimpleNamespace(read=_aread), _access(C()), None)
    )
    await uploading.wait()

    async def _other():  # 同名的删除 / 分享此时进来
        async with skill_scopes.name_lock("org-o28", "skill--demo"):
            order.append("other")

    other = asyncio.create_task(_other())
    await asyncio.sleep(0.05)
    assert order == ["create", "collab"]  # 别的动作进不来
    go.set()
    await asyncio.gather(creating, other)
    assert order == ["create", "collab", "upload", "other"] and skill_scopes._locks == {}


async def test_legacy_share_list_and_revoke_follow_the_owner_table_for_company_skills(session):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    # 有 admin 位但不是登记的 owner：看不了名单、撤不了
    other = _access(_Client(admin_bit=True), uid="u2")
    req = lambda a, fresh: skills_api._require_skill_admin(a, session, "org-o28", "demo", action="p2p_list", fresh=fresh)  # noqa: E731
    assert await _status(req(other, False)) == 403
    # 登记的 owner 没有 admin 位（转让之后）也放行
    assert (await req(_access(_Client()), False)).name == "skill--demo"
    # owner 调去别家公司了：bo 说了算
    _dir["sub-u1"] = _member("o15", [])
    assert await _status(req(_access(_Client()), True)) == 403
    # 个人空间照旧看 admin 位
    assert await _status(skills_api._require_skill_admin(
        _access(_Client()), session, "alice", "demo", action="p2p_list", fresh=False)) == 403


async def test_owner_without_the_admin_bit_can_still_revoke_a_legacy_share(session, monkeypatch):
    from blade_hub.skill_share_models import SkillShare

    await (await session.connection()).run_sync(SkillShare.__table__.create)
    await session.commit()
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    session.add(SkillShare(skill_org="org-o28", skill_name="demo", recipient_user_id="u2",
                           sharer_user_id="u1", created_collaborator=True))
    await session.commit()
    monkeypatch.setattr(skills_api, "get_user_db", lambda: SimpleNamespace(
        find_user_id_by_username=lambda n: "u2", get_gitea_username=lambda uid: "g-u2"))

    class C(_Client):
        async def remove_collaborator(self, org, repo, username, *, token):
            self.calls.append(("uncollab", username, token))

    # 放行之后、动手之前仓库被同名重建：admin token 不能落到别人的仓库上
    class Replaced(C):
        async def get_repo(self, org, name, *, token):
            repo = await super().get_repo(org, name, token=token)
            if repo is not None and token == "ADMIN":
                repo.id = 2
            return repo

    c = Replaced()
    assert await _status(skills_api.revoke_skill_share("org-o28", "demo", "bob", _access(c), session)) == 409
    assert c.calls == []
    # admin token 被 Gitea 拒：是功能不可用（503），不是「你没权限」
    class Refused(C):
        async def get_repo(self, org, name, *, token):
            if token == "ADMIN":
                raise GiteaError(401, "expired")
            return await super().get_repo(org, name, token=token)

    assert await _status(skills_api.revoke_skill_share("org-o28", "demo", "bob", _access(Refused()), session)) == 503
    # 登记的 owner、没有 admin 位（转让之后）：用 admin token 代撤，不是用他的 PAT
    c = C()
    await skills_api.revoke_skill_share("org-o28", "demo", "bob", _access(c), session)
    assert c.calls == [("uncollab", "g-u2", "ADMIN")]
    assert (await session.exec(select(SkillShare))).all() == []

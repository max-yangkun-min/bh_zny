"""P2：分享接口——谁能分享、能分享到哪（设计稿 §6）。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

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

    async def _checked(sub, *, force=False, stale_ok=True):
        # 和真的一致（真的那份在 test_bo_directory.py 里测）：bo 答不上来时，
        # 强制取一定失败；不强制时有旧值就沿用（stale_ok=False 不沿用），没有才失败
        if _dir.get(sub) is _DOWN:
            if force or not stale_ok or _stale.get(sub) is None:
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
    # 个人用户名下的（组织用户自己名下的会先迁入公司，见 test_skill_migrate）、不存在的
    assert await _status(api.grant_scope("alice", "demo", _body(), _access(_Client(), org_id=""), session)) == 400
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


async def test_scope_panel_is_offered_only_to_callers_the_endpoints_would_accept(monkeypatch):
    from blade_hub.models import SkillDetail

    def _detail(skill_id="org-o28/demo", flag=True, recorded=True):
        return SkillDetail(id=skill_id, name="demo", description="", content="", can_manage_scopes=flag, owner_recorded=recorded)

    async def _shown(access, **kw):
        return (await skills_api._limit_scope_panel(_detail(**kw), access)).can_manage_scopes

    c = _Client()
    assert await _shown(_access(c)) is True
    assert await _shown(_access(c), skill_id="Org-O28/demo") is True
    assert await _shown(_access(c), flag=False) is False  # 不是 owner
    # 没登记 owner 的老 skill 上有 admin 位、但不是这家公司的人：别家公司、个人用户 / 平台管理员
    assert await _shown(_access(c, org_id="o15")) is False
    assert await _shown(_access(c, org_id=None)) is False
    # 转让：owner 能；本公司的组织管理员不是 owner 也能（代行），别家的 / 普通成员不能
    async def _transfer(access, **kw):
        return (await skills_api._limit_scope_panel(_detail(**kw), access)).can_transfer

    admin = SkillsAccess(c, "PAT", SimpleNamespace(id="u7"), "root", False,
                         Tenant(pool_id="p1", org_id="o28", is_org_admin=True))
    assert await _transfer(_access(c)) is True and await _transfer(admin, flag=False) is True
    assert await _transfer(_access(c), flag=False) is False and await _transfer(_access(c, org_id="o15")) is False
    assert await _transfer(_access(c), skill_id="alice/demo") is False  # 个人空间的没有转让
    # 没登记的老 skill 上只有 admin 位的人：能分享，但转让 / 删除只认登记，别亮
    unrec = await skills_api._limit_scope_panel(_detail(recorded=False), _access(c))
    assert unrec.can_manage_scopes is True and unrec.can_transfer is False and unrec.can_delete is False
    assert (await skills_api._limit_scope_panel(_detail(recorded=False), admin)).can_transfer is True
    # 删除和转让同一批人；个人空间的不管（None = 沿用 can_manage）
    assert (await skills_api._limit_scope_panel(_detail(flag=False), _access(c))).can_delete is False
    assert (await skills_api._limit_scope_panel(_detail(flag=False), admin)).can_delete is True
    assert (await skills_api._limit_scope_panel(_detail(skill_id="alice/demo"), _access(c))).can_delete is None
    monkeypatch.setattr(settings, "gitea_admin_token", "")
    assert await _shown(_access(c)) is False  # 功能没开，亮出来每次勾选都是 503
    assert await _transfer(admin, flag=False) is False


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

    monkeypatch.setattr(skills_api, "_elevate_for_preset", AsyncMock(side_effect=lambda access, org: access))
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

    monkeypatch.setattr(skills_api, "_elevate_for_preset", AsyncMock(side_effect=lambda access, org: access))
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

    monkeypatch.setattr(skills_api, "_elevate_for_preset", AsyncMock(side_effect=lambda access, org: access))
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
        import io
        import zipfile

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
    assert (await req(_access(_Client()), False))[0].name == "skill--demo"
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
    # 排队期间 skill 转让给了被分享方本人（转让顺手清掉了他的分享行）：锁里再看，没东西可撤，别碰 Gitea
    with monkeypatch.context() as m:
        m.setattr(skills_api.skill_scopes, "name_lock", _lock_that_runs(lambda: _wipe_shares(session)))
        c = C()
        await skills_api.revoke_skill_share("org-o28", "demo", "bob", _access(c), session)
        assert c.calls == []
    # 分享行还在、但他已经成了 owner：不能把新 owner 的协作者位拿掉
    session.add(SkillShare(skill_org="org-o28", skill_name="demo", recipient_user_id="u2",
                           sharer_user_id="u1", created_collaborator=True))
    await session.commit()
    await skill_owners.record(session, 1, "org-o28", "demo", "u2", "transfer")
    with monkeypatch.context() as m:
        m.setattr(skill_authz, "require_company_owner", _grant_anyway)
        c = C()
        assert await _status(skills_api.revoke_skill_share("org-o28", "demo", "bob", _access(c), session)) == 409
        assert c.calls == []
    # 新 owner（bob）自己来撤自己身上那条老分享（转让时没清掉的）：只销账，不能动他的 admin 位
    with monkeypatch.context() as m:
        m.setattr(skill_authz, "require_company_owner", _grant_as_u2)
        c = C()
        await skills_api.revoke_skill_share("org-o28", "demo", "bob", _access(c, uid="u2"), session)
        assert c.calls == [] and (await session.exec(select(SkillShare))).all() == []
    session.add(SkillShare(skill_org="org-o28", skill_name="demo", recipient_user_id="u2",
                           sharer_user_id="u1", created_collaborator=True))
    await session.commit()
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    # 排队期间 skill 转让给了第三个人：分享行还在、被分享方也不是 owner，但撤的人已经不是 owner 了
    with monkeypatch.context() as m:
        async def _handover():
            await skill_owners.record(session, 1, "org-o28", "demo", "u5", "transfer")

        m.setattr(skills_api.skill_scopes, "name_lock", _lock_that_runs(_handover))
        c = C()
        assert await _status(skills_api.revoke_skill_share("org-o28", "demo", "bob", _access(c), session)) == 409
        assert c.calls == []
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    # 登记的 owner、没有 admin 位（转让之后）：用 admin token 代撤，不是用他的 PAT
    c = C()
    await skills_api.revoke_skill_share("org-o28", "demo", "bob", _access(c), session)
    assert c.calls == [("uncollab", "g-u2", "ADMIN")]
    assert (await session.exec(select(SkillShare))).all() == []


def _lock_that_runs(side_effect):
    """假的 name_lock：拿到锁的那一刻先发生一件别的事（模拟排队期间另一个请求做完了）。"""
    import contextlib

    @contextlib.asynccontextmanager
    async def _lock(org, name):
        await side_effect()
        yield

    return _lock


async def _wipe_shares(session):
    from blade_hub.skill_share_models import SkillShare

    for r in (await session.exec(select(SkillShare))).all():
        await session.delete(r)
    await session.commit()


async def _grant_anyway(access, session, repo, **kw):
    return skill_authz.Grant(None, owner="u1")


async def _grant_as_u2(access, session, repo, **kw):
    return skill_authz.Grant(None, owner="u2")


class _TransferClient(_Client):
    def __init__(self, admin_bit=False, now_id=1):
        super().__init__(admin_bit)
        self.now_id = now_id
        self.fail_for: set[str] = set()  # 给这些人改权限时失败

    async def get_repo(self, org, name, *, token):
        repo = await super().get_repo(org, name, token=token)
        if repo is not None and token == "ADMIN":
            repo.id = self.now_id  # 锁里用 admin token 重读时看到的
        return repo

    async def add_collaborator(self, org, repo, username, *, permission, token):
        if self.add_error or username in self.fail_for:
            raise self.add_error or GiteaError(500, "boom")
        self.calls.append(("collab", username, permission, token))

    async def remove_collaborator(self, org, repo, username, *, token):
        self.calls.append(("uncollab", username, token))

    async def is_collaborator(self, org, repo, username, *, token):
        return getattr(self, "already", set()) and username in self.already

    async def list_collaborators(self, org, repo, *, token):
        return [SimpleNamespace(id=i, login=name) for i, name in enumerate(getattr(self, "admins", []) + ["g-reader"])]

    async def collaborator_permission(self, org, repo, username, *, token):
        if username in getattr(self, "admins", []):
            return "admin"
        if username in getattr(self, "already", set()) or username in getattr(self, "team_write", set()):
            return "write"  # 有效权限：直接协作者和经团队拿到的都报 write
        if username == "g-reader":
            return "read"
        raise GiteaNotFound(404, "not a collaborator")


@pytest.fixture
def audits(monkeypatch):
    rows: list[dict] = []

    async def _record(action, **kw):
        kw.pop("repo", None)
        kw.pop("session", None)
        rows.append({"action": action, "result": "ok", **kw})

    monkeypatch.setattr(api.skill_audit, "record", _record)
    return rows


@pytest.fixture
async def _people(monkeypatch, session, audits):
    from blade_hub.skill_share_models import SkillShare

    await (await session.connection()).run_sync(SkillShare.__table__.create)
    await session.commit()
    names = {"bob": "u2", "carol": "u3", "ghost": "u9", "alice": "u1"}
    monkeypatch.setattr(api, "get_user_db", lambda: SimpleNamespace(
        find_user_id_by_username=names.get,
        get_gitea_username=lambda uid: None if uid == "u9" else f"g-{uid}",
        get_provider_sub=lambda uid: f"sub-{uid}",
    ))
    _dir["sub-u3"] = _member("o15", [])  # carol 是别家公司的


async def _transfer(client, session, to="bob", **kw):
    await api.transfer_owner("org-o28", "demo", api.TransferRequest(username=to), _access(client, **kw), session)


def _org_admin(client):
    from blade_hub.auth.bo_directory import Assignment

    _dir["sub-u7"] = Memberships(
        sub="s", pool_id="p1", org_id="o28", user_type="org", status="active", teams=(),
        assignments=(Assignment(role="org_admin", scope_type="org", scope_id="o28"),),
    )
    return SkillsAccess(client, "PAT", SimpleNamespace(id="u7"), "root", False,
                        Tenant(pool_id="p1", org_id="o28", is_org_admin=True))


async def test_owner_hands_a_skill_to_a_colleague(session, _people, audits):
    from blade_hub.skill_share_models import SkillShare

    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    session.add(SkillShare(skill_org="Org-O28", skill_name="demo", recipient_user_id="u2",
                           sharer_user_id="u1", created_collaborator=True))
    await session.commit()
    c = _TransferClient()
    await _transfer(c, session)
    assert await skill_owners.owner_of(session, 1) == "u2"
    # 新 owner 拿 admin 位，原 owner 降成可写；都用 admin token
    assert c.calls == [("collab", "g-u2", "admin", "ADMIN"), ("collab", "g-u1", "write", "ADMIN")]
    assert audits[-1] == {"action": "skill.transfer", "result": "ok", "actor": "u1",
                          "on_behalf": False, "demoted": True, "to": "bob", "to_id": "u2", "from": "u1"}
    # 接手人身上的老点对点分享记录清掉：留着的话日后一撤，他的 owner 位就跟着没了
    assert (await session.exec(select(SkillShare))).all() == []
    # 转出去之后原 owner 不再说了算——哪怕 Gitea 上的 admin 位还没来得及降
    assert await _status(_transfer(_TransferClient(admin_bit=True), session, to="bob")) == 403


async def test_org_admin_transfers_a_skill_nobody_shared_with_him(session, _people, audits):
    """转让先拿发起人自己的 PAT 读仓库。没分享给组织管理员的 skill 他读不到，得换 admin token
    再读一次——否则代行只对恰好分享给他的 skill 有效。普通员工照旧 404。"""
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")

    class _Unshared(_TransferClient):
        async def get_repo(self, org, name, *, token):
            return None if token == "PAT" else await super().get_repo(org, name, token=token)

    assert await _status(_transfer(_Unshared(), session, to="bob", uid="u3")) == 404
    c = _Unshared()
    await api.transfer_owner("org-o28", "demo", api.TransferRequest(username="bob"), _org_admin(c), session)
    assert await skill_owners.owner_of(session, 1) == "u2"
    assert audits[-1]["on_behalf"] is True and audits[-1]["result"] == "ok"


async def test_transfer_guards(session, _people, audits, monkeypatch):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    # 查无此人 / 没登录过 / 别家公司的（转给自己 = 修复路径，见 test_interrupted_transfer_is_repaired）
    for to, status in (("nobody", 404), ("ghost", 409), ("carol", 400)):
        c = _TransferClient()
        assert await _status(_transfer(c, session, to=to)) == status and c.calls == []
    # 接手人不合格的每一种都留痕（denied），记的是他填的名字
    assert [(a["result"], a["to"]) for a in audits] == [
        ("denied", "nobody"), ("denied", "ghost"), ("denied", "carol"),
    ]
    assert "本公司" in audits[2]["error"]
    # bo 此刻答不上接手人是谁家的：不放行
    _dir["sub-u2"] = _DOWN
    assert await _status(_transfer(_TransferClient(), session)) == 503
    _dir["sub-u2"] = _member("o28", [])
    # bo 答不上发起人自己是谁家的：503，同样留痕
    _dir["sub-u1"] = _DOWN
    assert await _status(_transfer(_TransferClient(), session)) == 503 and audits[-1]["result"] == "failed"
    _dir["sub-u1"] = _member("o28", [(T1, "项目一组")])
    # 名字下已经换了仓库
    assert await _status(_transfer(_TransferClient(now_id=2), session)) == 409
    # Gitea 加不上协作者（超时也算，Gitea 可能已经给了）：登记没动，审计记失败，admin 位按之前的状态收回
    c = _TransferClient()
    c.fail_for = {"g-u2"}
    assert await _status(_transfer(c, session)) == 500
    assert await skill_owners.owner_of(session, 1) == "u1" and audits[-1]["result"] == "failed"
    assert c.calls == [("uncollab", "g-u2", "ADMIN")]
    # 记账失败时把刚给的 admin 位收回：Gitea 读不到直接授权是哪一档（permission 接口是有效权限），
    # 按 bh 的账推——普通直接协作者（点对点分享来的）恢复成 read
    c = _TransferClient()
    c.already = {"g-u2"}
    with monkeypatch.context() as m:
        async def _boom(*a, **kw):
            raise RuntimeError("db down")

        m.setattr(api.skill_owners, "record", _boom)
        assert await _status(_transfer(c, session)) == 500
    assert c.calls == [("collab", "g-u2", "admin", "ADMIN"), ("collab", "g-u2", "read", "ADMIN")]
    # 接手人是转让降下来的前任（bh 给的是 write）：恢复成 write
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "transfer:u2")
    c = _TransferClient()
    c.already = {"g-u2"}
    with monkeypatch.context() as m:
        m.setattr(api.skill_owners, "record", _boom)
        assert await _status(_transfer(c, session)) == 500
    assert c.calls == [("collab", "g-u2", "admin", "ADMIN"), ("collab", "g-u2", "write", "ADMIN")]
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    # 之前的可写是经团队拿到的、不是直接协作者：恢复 = 移除临时的直接授权，别给他留一个退出团队也在的
    c = _TransferClient()
    c.team_write = {"g-u2"}
    with monkeypatch.context() as m:
        m.setattr(api.skill_owners, "record", _boom)
        assert await _status(_transfer(c, session)) == 500
    assert c.calls == [("collab", "g-u2", "admin", "ADMIN"), ("uncollab", "g-u2", "ADMIN")]
    # 排队期间接手人离职了：锁里再问一次 bo，不给
    c = _TransferClient()
    with monkeypatch.context() as m:
        async def _leave():
            _dir["sub-u2"] = _member("o15", [])

        m.setattr(api.skill_scopes, "name_lock", _lock_that_runs(_leave))
        assert await _status(_transfer(c, session)) == 400 and c.calls == []
    _dir["sub-u2"] = _member("o28", [])
    assert await skill_owners.owner_of(session, 1) == "u1"


async def test_admin_bit_alone_cannot_transfer_an_unrecorded_skill(session, _people, monkeypatch):
    # 没登记 owner 的老 skill：有 admin 位的人不一定是创建者，不能凭它把登记写给别人
    c = _TransferClient(admin_bit=True)
    assert await _status(_transfer(c, session)) == 403 and c.calls == []
    assert await skill_owners.owner_of(session, 1) is None
    # 组织管理员代行可以。老 skill 的创建者只是个 admin 协作者：对得上 bh 用户的按人降（还在公司 → 可写），
    # 对不上的（运维手加的）直接降成可写；只读协作者不动
    c = _TransferClient()
    c.admins = ["g-u1", "ops-bot"]
    with monkeypatch.context() as m:
        m.setattr(api, "get_user_db", lambda: SimpleNamespace(
            find_user_id_by_username={"bob": "u2"}.get, get_gitea_username=lambda uid: f"g-{uid}",
            get_provider_sub=lambda uid: f"sub-{uid}", find_gitea_username_owner=lambda g: "u1" if g == "g-u1" else None,
        ))
        await api.transfer_owner("org-o28", "demo", api.TransferRequest(username="bob"), _org_admin(c), session)
    assert await skill_owners.owner_of(session, 1) == "u2"
    assert c.calls == [("collab", "g-u2", "admin", "ADMIN"), ("collab", "g-u1", "write", "ADMIN"), ("collab", "ops-bot", "write", "ADMIN")]
    # 全部收尾完：登记不再有前任 / 待降的，之后转给自己不会再把后来加的 admin 当前任降掉
    assert (await session.exec(select(SkillOwner))).one().origin == "transfer:;write:u1"
    c = _TransferClient()
    c.admins = ["g-new-admin"]
    await _transfer(c, session, to="bob", uid="u2")
    assert c.calls == [("collab", "g-u2", "admin", "ADMIN")]
    # 对不上 bh 用户的也进待降名单：降不成就一直记着
    await skill_owners.record(session, 1, "org-o28", "demo", "u2", "transfer:;pending:gitea:ops-bot")
    c = _TransferClient()
    c.fail_for = {"ops-bot"}
    await api.transfer_owner("org-o28", "demo", api.TransferRequest(username="bob"), _org_admin(c), session)
    assert (await session.exec(select(SkillOwner))).one().origin == "transfer:;pending:gitea:ops-bot"
    # 断在找 admin 协作者之后、降权之前（登记里带着他）：修复时接着降
    await skill_owners.record(session, 1, "org-o28", "demo", "u2", "transfer:;pending:u1")
    c = _TransferClient()
    await api.transfer_owner("org-o28", "demo", api.TransferRequest(username="bob"), _org_admin(c), session)
    assert ("collab", "g-u1", "write", "ADMIN") in c.calls
    # 正常建的 skill（origin=org）转给自己：空操作，别的 admin 协作者不能被当成前任降掉
    await skill_owners.record(session, 1, "org-o28", "demo", "u2", "org")
    c = _TransferClient()
    c.admins = ["g-u1"]
    await _transfer(c, session, to="bob", uid="u2")
    assert c.calls == [("collab", "g-u2", "admin", "ADMIN")]
    # 断在找 admin 协作者之前（登记里什么都没有）：修复时再找一遍
    await skill_owners.record(session, 1, "org-o28", "demo", "u2", "transfer:")
    c = _TransferClient()
    c.admins = ["g-u1"]
    with monkeypatch.context() as m:
        m.setattr(api, "get_user_db", lambda: SimpleNamespace(
            find_user_id_by_username={"bob": "u2"}.get, get_gitea_username=lambda uid: f"g-{uid}",
            get_provider_sub=lambda uid: f"sub-{uid}", find_gitea_username_owner=lambda g: "u1" if g == "g-u1" else None,
        ))
        await api.transfer_owner("org-o28", "demo", api.TransferRequest(username="bob"), _org_admin(c), session)
    assert ("collab", "g-u1", "write", "ADMIN") in c.calls


async def test_org_admin_transfers_on_behalf(session, _people, audits):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    c = _TransferClient()
    await api.transfer_owner("org-o28", "demo", api.TransferRequest(username="bob"), _org_admin(c), session)
    assert await skill_owners.owner_of(session, 1) == "u2"
    assert ("collab", "g-u1", "write", "ADMIN") in c.calls  # 降的是原 owner，不是代行的管理员
    assert audits[-1]["on_behalf"] is True and audits[-1]["from"] == "u1"

    # 原 owner 已经离开公司（代行的主要场景）：不是降成可写，是整个拿掉
    _dir["sub-u2"] = _member("o15", [])
    c = _TransferClient()
    await api.transfer_owner("org-o28", "demo", api.TransferRequest(username="alice"), _org_admin(c), session)
    assert c.calls == [("collab", "g-u1", "admin", "ADMIN"), ("uncollab", "g-u2", "ADMIN")]

    # 降权失败不算转让失败，但审计里看得出来
    _dir["sub-u2"] = _member("o28", [])
    c = _TransferClient()
    c.fail_for = {"g-u1"}
    await api.transfer_owner("org-o28", "demo", api.TransferRequest(username="bob"), _org_admin(c), session)
    assert await skill_owners.owner_of(session, 1) == "u2" and audits[-1]["demoted"] is False


async def test_queued_requests_from_the_previous_owner_are_refused(session, _people):
    # 权限在锁外判：排队期间 skill 转让给了别人，轮到它时不能还按原 owner 放行
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    grant = skill_authz.Grant(None, owner="u1")
    assert await skill_authz.still_owned_by(session, 1, grant)
    await _transfer(_TransferClient(), session)
    assert not await skill_authz.still_owned_by(session, 1, grant)
    c = _Client()
    with pytest.raises(skill_scopes.ScopeError):
        await skill_scopes.grant(
            session, c, "ADMIN", await c.get_repo("org-o28", "skill--demo", token="ADMIN"),
            scope_type="org", scope_id="o28", permission="read", granted_by="u1",
            still_allowed=lambda: skill_authz.still_owned_by(session, 1, grant),
        )
    assert c.calls == []


async def test_transfer_survives_a_failed_legacy_share_cleanup(session, _people, audits, monkeypatch):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")

    async def _boom(*a, **kw):
        raise RuntimeError("db hiccup")

    monkeypatch.setattr(api, "_drop_legacy_share", _boom)
    await _transfer(_TransferClient(), session)  # 登记和 admin 位都已经给了：转让成立，不报失败
    assert await skill_owners.owner_of(session, 1) == "u2"
    assert audits[-1]["result"] == "ok" and audits[-1]["legacy_share_kept"] is True


async def test_transfer_rechecks_the_actor_inside_the_lock(session, _people, audits, monkeypatch):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    # owner 排队期间调去别家公司
    with monkeypatch.context() as m:
        async def _leave():
            _dir["sub-u1"] = _member("o15", [])

        m.setattr(api.skill_scopes, "name_lock", _lock_that_runs(_leave))
        c = _TransferClient()
        assert await _status(_transfer(c, session)) == 403 and c.calls == []
    _dir["sub-u1"] = _member("o28", [(T1, "项目一组")])
    # 代行的管理员排队期间被撤了授权
    with monkeypatch.context() as m:
        async def _demote():
            _dir["sub-u7"] = _member("o28", [])

        m.setattr(api.skill_scopes, "name_lock", _lock_that_runs(_demote))
        c = _TransferClient()
        admin = _org_admin(c)
        assert await _status(api.transfer_owner("org-o28", "demo", api.TransferRequest(username="bob"), admin, session)) == 403
        assert c.calls == []
    # bo 在排队期间挂了：503，不是 500
    with monkeypatch.context() as m:
        async def _outage():
            _dir["sub-u1"] = _DOWN
            _dir["sub-u2"] = _DOWN

        m.setattr(api.skill_scopes, "name_lock", _lock_that_runs(_outage))
        assert await _status(_transfer(_TransferClient(), session)) == 503
    _dir["sub-u1"] = _member("o28", [(T1, "项目一组")])
    _dir["sub-u2"] = _member("o28", [])
    assert await skill_owners.owner_of(session, 1) == "u1"


async def test_interrupted_transfer_is_repaired_by_running_it_again(session, _people, audits, monkeypatch):
    # 上一次在登记之后中断了：登记已经是 bob（记着原 owner 是 u1），Gitea 没给 bob admin 位、u1 也没降
    await skill_owners.record(session, 1, "org-o28", "demo", "u2", "transfer:u1")
    c = _TransferClient()
    await api.transfer_owner("org-o28", "demo", api.TransferRequest(username="bob"), _org_admin(c), session)
    assert c.calls == [("collab", "g-u2", "admin", "ADMIN"), ("collab", "g-u1", "write", "ADMIN")]
    assert audits[-1]["result"] == "ok" and audits[-1]["repair"] is True and audits[-1]["from"] == "u1"
    assert (await session.exec(select(SkillOwner))).one().origin == "transfer:;write:u1"  # 修复完：不再记前任，u1 降成了可写
    # bob 自己也能修（他已经是登记的 owner）
    c = _TransferClient()
    await _transfer(c, session, to="bob", uid="u2")
    assert c.calls[0] == ("collab", "g-u2", "admin", "ADMIN")
    # 修复也要复核接手人：他排队期间离职了就不给
    with monkeypatch.context() as m:
        async def _leave():
            _dir["sub-u2"] = _member("o15", [])

        m.setattr(api.skill_scopes, "name_lock", _lock_that_runs(_leave))
        c = _TransferClient()
        assert await _status(api.transfer_owner("org-o28", "demo", api.TransferRequest(username="bob"), _org_admin(c), session)) == 400
        assert c.calls == []
    _dir["sub-u2"] = _member("o28", [])
    # 中断在给 admin 位之后、记账之前：登记还是原 owner，原 owner 再转一次就接上了
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    c = _TransferClient()
    c.already = {"g-u2"}
    await _transfer(c, session)
    assert await skill_owners.owner_of(session, 1) == "u2" and c.calls[0] == ("collab", "g-u2", "admin", "ADMIN")


async def test_failed_owner_record_takes_back_the_admin_bit(session, _people, audits, monkeypatch):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")

    async def _boom(*a, **kw):
        raise RuntimeError("db down")

    monkeypatch.setattr(api.skill_owners, "record", _boom)
    c = _TransferClient()
    assert await _status(_transfer(c, session)) == 500
    assert c.calls == [("collab", "g-u2", "admin", "ADMIN"), ("uncollab", "g-u2", "ADMIN")]
    assert audits[-1]["result"] == "failed"


async def test_failed_demotions_are_remembered_across_transfers(session, _people, audits, monkeypatch):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    _dir["sub-u5"] = _member("o28", [])
    names = {"bob": "u2", "eve": "u5"}
    monkeypatch.setattr(api, "get_user_db", lambda: SimpleNamespace(
        find_user_id_by_username=names.get, get_gitea_username=lambda uid: f"g-{uid}",
        get_provider_sub=lambda uid: f"sub-{uid}",
    ))
    # A→B：降 A 失败。转让照样成立，但名单里记着 A 还没降
    c = _TransferClient()
    c.fail_for = {"g-u1"}
    await _transfer(c, session)
    assert audits[-1]["demoted"] is False and audits[-1]["pending_demotions"] == ["u1"]
    # B→C：这次除了降 B，还要再试 A
    c = _TransferClient()
    await _transfer(c, session, to="eve", uid="u2")
    assert ("collab", "g-u1", "write", "ADMIN") in c.calls and ("collab", "g-u2", "write", "ADMIN") in c.calls
    assert audits[-1]["demoted"] is True and "pending_demotions" not in audits[-1]
    # A→B 在降 A 之前中断（登记 transfer:A，名单为空）：B→C 时也要把 A 降下来；
    # 而且 B→C 的登记一提交就把 A 记进名单，提交和降权之间再中断也不会忘了他
    await skill_owners.record(session, 1, "org-o28", "demo", "u2", "transfer:u1")
    c = _TransferClient()
    seen_origins: list[str] = []
    real_record = skill_owners.record

    async def _spy(session_, repo_id, org, name, uid, origin):
        seen_origins.append(origin)
        await real_record(session_, repo_id, org, name, uid, origin)

    monkeypatch.setattr(api.skill_owners, "record", _spy)
    await _transfer(c, session, to="eve", uid="u2")
    monkeypatch.setattr(api.skill_owners, "record", real_record)
    assert ("collab", "g-u1", "write", "ADMIN") in c.calls
    assert seen_origins[0] == "transfer:u2;pending:u1" and seen_origins[-1] == "transfer:;write:u2,u1"  # 都降成了：不再记前任，记下降成可写的
    # 之后 C 转给自己：B 后来合法拿到的 admin 位不会再被当成前任降掉
    c = _TransferClient()
    c.admins = ["g-u2"]
    await _transfer(c, session, to="eve", uid="u5")
    assert c.calls == [("collab", "g-u5", "admin", "ADMIN")]
    # A 在名单上时 B→A：A 刚拿到 admin 位，不能又被当成前任降回去
    await skill_owners.record(session, 1, "org-o28", "demo", "u2", "transfer:u1;pending:u1")
    names["alice"] = "u1"
    c = _TransferClient()
    await _transfer(c, session, to="alice", uid="u2")
    assert ("collab", "g-u1", "admin", "ADMIN") in c.calls and ("collab", "g-u1", "write", "ADMIN") not in c.calls
    assert await skill_owners.owner_of(session, 1) == "u1"


async def test_delete_rechecks_an_acting_admin_inside_the_lock(session, _people, monkeypatch):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    monkeypatch.setattr(skills_api, "_elevate_for_preset", AsyncMock(side_effect=lambda access, org: access))
    monkeypatch.setattr(skills_api.gitea_service, "preset_skill_rank", lambda: {})
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")

    class C(_TransferClient):
        async def delete_repo(self, org, name, *, token):
            self.calls.append(("delete", name, token))

    with monkeypatch.context() as m:
        async def _demote():
            _dir["sub-u7"] = _member("o28", [])  # 排队期间被撤了组织管理员授权

        m.setattr(skills_api.skill_scopes, "name_lock", _lock_that_runs(_demote))
        c = C()
        assert await _status(skills_api.delete_skill("org-o28", "demo", _org_admin(c), session)) == 403
        assert c.calls == []


async def test_team_membership_is_rechecked_under_the_lock(session, monkeypatch):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    with monkeypatch.context() as m:
        async def _leave_team():
            _dir["sub-u1"] = _member("o28", [])  # 排队期间退出了那个 Team

        m.setattr(api.skill_scopes, "_serialized", lambda repo: _lock_that_runs(_leave_team)("org-o28", "skill--demo"))
        c = _Client()
        assert await _status(api.grant_scope("org-o28", "demo", _body(scope_id=T1), _access(c), session)) == 403
        assert c.calls == []
    _dir["sub-u1"] = _member("o28", [(T1, "项目一组")])


async def test_in_lock_refusals_are_audited_as_denied_not_failed(session, audits, monkeypatch):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    with monkeypatch.context() as m:
        async def _leave():
            _dir["sub-u1"] = _member("o15", [])

        m.setattr(api.skill_scopes, "_serialized", lambda repo: _lock_that_runs(_leave)("org-o28", "skill--demo"))
        assert await _status(api.grant_scope("org-o28", "demo", _body("org", "o28"), _access(_Client()), session)) == 403
    _dir["sub-u1"] = _member("o28", [(T1, "项目一组")])
    assert audits[-1]["action"] == "skill.scope.grant" and audits[-1]["result"] == "denied"


async def test_owner_commit_that_applied_but_errored_is_not_compensated(session, _people, audits, monkeypatch):
    # PG 断在 COMMIT 之后：登记其实写进去了、客户端却收到异常。不能把接手人的 admin 位收回去，转让照常收尾
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    real_record = skill_owners.record
    calls = {"n": 0}

    async def _applied_then_errored(session_, repo_id, org, name, uid, origin):
        calls["n"] += 1
        await real_record(session_, repo_id, org, name, uid, origin)
        if calls["n"] == 1:
            raise RuntimeError("connection lost after COMMIT")

    monkeypatch.setattr(api.skill_owners, "record", _applied_then_errored)
    c = _TransferClient()
    await _transfer(c, session)
    assert await skill_owners.owner_of(session, 1) == "u2"
    assert c.calls == [("collab", "g-u2", "admin", "ADMIN"), ("collab", "g-u1", "write", "ADMIN")]  # 没有收回
    assert audits[-1]["result"] == "ok"
    # 记账失败、登记也确实没变：照旧补偿
    monkeypatch.setattr(api.skill_owners, "record", real_record)
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")

    async def _boom(*a, **kw):
        raise RuntimeError("db down")

    monkeypatch.setattr(api.skill_owners, "record", _boom)
    c = _TransferClient()
    assert await _status(_transfer(c, session)) == 500
    assert c.calls == [("collab", "g-u2", "admin", "ADMIN"), ("uncollab", "g-u2", "ADMIN")]


async def test_final_marker_write_is_retried_and_failure_is_not_reported_as_success(session, _people, audits, monkeypatch):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    real = skill_owners.record
    calls = {"n": 0}

    async def _flaky(session_, repo_id, org, name, uid, origin):
        calls["n"] += 1
        if calls["n"] >= 2 and calls["n"] <= 3:  # 第一次（提交新 owner）成功，最后那笔前两次失败、第三次成
            raise RuntimeError("db hiccup")
        await real(session_, repo_id, org, name, uid, origin)

    monkeypatch.setattr(api.skill_owners, "record", _flaky)
    await _transfer(_TransferClient(), session)
    assert (await session.exec(select(SkillOwner))).one().origin == "transfer:;write:u1" and audits[-1]["result"] == "ok"
    # 一直写不上：不报成功（503），审计标 marker_stale；owner 已经是接手人
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    calls["n"] = 0

    async def _dies_after_first(session_, repo_id, org, name, uid, origin):
        calls["n"] += 1
        if calls["n"] >= 2:
            raise RuntimeError("db down")
        await real(session_, repo_id, org, name, uid, origin)

    monkeypatch.setattr(api.skill_owners, "record", _dies_after_first)
    assert await _status(_transfer(_TransferClient(), session)) == 503
    assert audits[-1]["marker_stale"] is True and await skill_owners.owner_of(session, 1) == "u2"


async def test_reverse_transfer_that_fails_restores_the_former_owners_write(session, _people, audits, monkeypatch):
    # A→B 成功，A 留作可写；B→A 时记账失败：补偿要把 A 恢复成 write，不能降成 read
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    await _transfer(_TransferClient(), session)  # u1 → u2
    assert (await session.exec(select(SkillOwner))).one().origin == "transfer:;write:u1"
    names = {"alice": "u1"}
    monkeypatch.setattr(api, "get_user_db", lambda: SimpleNamespace(
        find_user_id_by_username=names.get, get_gitea_username=lambda uid: f"g-{uid}",
        get_provider_sub=lambda uid: f"sub-{uid}",
    ))

    async def _boom(*a, **kw):
        raise RuntimeError("db down")

    c = _TransferClient()
    c.already = {"g-u1"}
    with monkeypatch.context() as m:
        m.setattr(api.skill_owners, "record", _boom)
        assert await _status(_transfer(c, session, to="alice", uid="u2")) == 500
    assert c.calls == [("collab", "g-u1", "admin", "ADMIN"), ("collab", "g-u1", "write", "ADMIN")]
    # 成功转回去之后 A 不再在可写名单里（他是 owner 了），B 进名单
    c = _TransferClient()
    await _transfer(c, session, to="alice", uid="u2")
    assert (await session.exec(select(SkillOwner))).one().origin == "transfer:;write:u2"


async def test_tracked_writers_are_reconciled_on_later_transfers(session, _people, audits, monkeypatch):
    # A→B 时 A 在职、降成可写；之后 A 离职；B→C 时要把 A 的 write 收回（没有别的地方会清它）
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    await _transfer(_TransferClient(), session)  # u1 → u2
    assert (await session.exec(select(SkillOwner))).one().origin == "transfer:;write:u1"
    _dir["sub-u1"] = _member("o15", [])  # A 调走了
    _dir["sub-u5"] = _member("o28", [])
    monkeypatch.setattr(api, "get_user_db", lambda: SimpleNamespace(
        find_user_id_by_username={"eve": "u5"}.get, get_gitea_username=lambda uid: f"g-{uid}",
        get_provider_sub=lambda uid: f"sub-{uid}",
    ))
    c = _TransferClient()
    await _transfer(c, session, to="eve", uid="u2")
    assert ("uncollab", "g-u1", "ADMIN") in c.calls and ("collab", "g-u2", "write", "ADMIN") in c.calls
    assert (await session.exec(select(SkillOwner))).one().origin == "transfer:;write:u2"
    # 还在公司的前任不碰：他后来可能合法拿到了更高权限，不能每次转让都压回 write
    _dir["sub-u1"] = _member("o28", [(T1, "项目一组")])
    await skill_owners.record(session, 1, "org-o28", "demo", "u5", "transfer:;write:u2")
    c = _TransferClient()
    await api.transfer_owner("org-o28", "demo", api.TransferRequest(username="eve"), _org_admin(c), session)
    assert c.calls == [("collab", "g-u5", "admin", "ADMIN")]


async def test_unshared_fallback_never_trusts_a_stale_directory_answer(session, _people, audits, monkeypatch):
    """没分享给组织管理员的 skill 靠 admin token 才读得到。bo 挂了时：
    只读不靠故障期间沿用的旧答复提权（授权可能刚被撤）→ 404；转让 / 删除要明说暂时问不到 → 503，不说"没有这个 skill"。"""
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    monkeypatch.setattr(skills_api, "_elevate_for_preset", AsyncMock(side_effect=lambda access, org: access))
    monkeypatch.setattr(skills_api.gitea_service, "preset_skill_rank", lambda: {})

    class _Unshared(_TransferClient):
        async def get_repo(self, org, name, *, token):
            return None if token == "PAT" else await super().get_repo(org, name, token=token)

        async def delete_repo(self, org, name, *, token):
            self.calls.append(("delete", name, token))

    access = _org_admin(_Unshared())
    _stale["sub-u7"] = _dir["sub-u7"]  # bo 挂之前的答复：还是组织管理员
    _dir["sub-u7"] = _DOWN
    assert await skill_authz.admin_read_token(access, "org-o28") is None
    assert await _status(api.transfer_owner("org-o28", "demo", api.TransferRequest(username="bob"), access, session)) == 503
    c = _Unshared()
    assert await _status(skills_api.delete_skill("org-o28", "demo", _org_admin_down(c), session)) == 503
    assert c.calls == [] and await skill_owners.owner_of(session, 1) == "u1"


def _org_admin_down(client):
    access = _org_admin(client)
    _dir["sub-u7"] = _DOWN
    return access


# ---- 可写分享 ----

class _RwClient(_Client):
    async def find_team_id(self, org, name, *, token):
        return {"t-3f2a9c1e7b44": 7, "t-3f2a9c1e7b44-rw": 17, "all": 9, "all-rw": 19}.get(name)


async def test_owner_grants_write_then_changes_level_and_each_change_is_audited(session):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    c = _RwClient()
    await api.grant_scope("org-o28", "demo", _body("org", "o28"), _access(c), session)  # 全公司可读
    await api.grant_scope("org-o28", "demo", _body(permission="write"), _access(c), session)  # Team 可写
    assert c.calls == [("add", 9, "ADMIN"), ("add", 7, "ADMIN"), ("add", 17, "ADMIN")]
    got = (await api.list_scopes("org-o28", "demo", _access(c), session)).scopes
    assert [(s.scope_type, s.permission, s.writable) for s in got] == [("org", "read", True), ("team", "write", True)]

    await api.grant_scope("org-o28", "demo", _body(permission="read"), _access(c), session)  # 降回可读
    assert c.calls[-2:] == [("remove", 17, "ADMIN"), ("add", 7, "ADMIN")]
    rows = (await session.exec(select(SkillAudit).order_by(SkillAudit.id))).all()
    assert [r.action for r in rows] == ["skill.scope.grant", "skill.scope.grant", "skill.scope.permission"]
    assert '"previous_permission": "write"' in rows[-1].detail and '"permission": "read"' in rows[-1].detail

    await api.revoke_scope("org-o28", "demo", "team", T1, _access(c), session)
    assert c.calls[-2:] == [("remove", 17, "ADMIN"), ("remove", 7, "ADMIN")]


async def test_write_is_refused_with_a_clear_reason_on_an_old_bo(session):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "org")
    c = _Client()  # 没有 -rw 团队
    with pytest.raises(HTTPException) as exc:
        await api.grant_scope("org-o28", "demo", _body(permission="write"), _access(c), session)
    assert exc.value.status_code == 400 and "可写" in exc.value.detail
    assert c.calls == []
    assert [(t.scope_type, t.writable) for t in (await api.share_targets(_access(c))).targets] == [
        ("org", False), ("team", False),
    ]
    assert [t.writable for t in (await api.share_targets(_access(_RwClient()))).targets] == [True, True]


async def test_personal_skill_is_not_moved_when_write_cannot_be_granted(session, monkeypatch):
    moved: list[int] = []

    async def _into(*a, **kw):
        moved.append(1)
        raise AssertionError("不该迁移")

    monkeypatch.setattr(api.skill_migrate, "into_company", _into)
    monkeypatch.setattr(api.skill_migrate, "is_my_personal_skill", lambda access, repo: True)
    with pytest.raises(HTTPException) as exc:
        await api.grant_scope("alice", "demo", _body("org", "o28", permission="write"), _access(_Client()), session)
    assert exc.value.status_code == 400 and "可写" in exc.value.detail and moved == []


async def test_detail_tells_owner_writer_and_reader_apart(monkeypatch):
    from blade_hub.models import SkillDetail

    def _d(**kw):
        return SkillDetail(id="org-o28/demo", name="demo", description="", content="", **kw)

    a = _access(_Client())
    assert (await skills_api._limit_scope_panel(_d(is_owner=True, can_manage=True), a)).access_level == "owner"
    w = await skills_api._limit_scope_panel(_d(is_owner=False, can_manage=True), a)
    assert w.access_level == "write" and not w.can_manage_scopes and not w.can_transfer and w.can_delete is False
    assert (await skills_api._limit_scope_panel(_d(is_owner=False, can_manage=False), a)).access_level == "read"
    # 精选上平台管理员的 can_manage 是提权来的，不是「分享给我可写」
    preset = SkillDetail(id="pool-p1/demo", name="demo", description="", content="", is_owner=False, can_manage=True)
    assert (await skills_api._limit_scope_panel(preset, a)).access_level == "read"

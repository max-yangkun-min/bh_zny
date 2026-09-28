"""P2：分享接口——谁能分享、能分享到哪（设计稿 §6）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from blade_hub import skill_owners, skill_scopes
from blade_hub.auth.bo_directory import DirectoryUnavailable, Memberships, TeamRef
from blade_hub.config import settings
from blade_hub.gitea.access import SkillsAccess, Tenant
from blade_hub.gitea.errors import GiteaError, GiteaNotFound
from blade_hub.routers import skills as skills_api
from blade_hub.routers import skill_sharing as api
from blade_hub.skill_acl_models import SkillOwner, SkillScope

T1 = "3f2a9c1e-7b44-4d10-9a6e-0c5d8e2b1f77"
T2 = "aaaaaaaa-0000-4000-8000-000000000002"


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[SkillOwner.__table__, SkillScope.__table__])
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()


class _Client:
    def __init__(self, admin_bit=False):
        self.admin_bit = admin_bit
        self.calls: list[tuple] = []
        self.add_error: Exception | None = None

    async def get_repo(self, org, name, *, token):
        if name != "skill--demo":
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
    monkeypatch.setattr(api, "get_user_db", lambda: SimpleNamespace(get_provider_sub=lambda uid: f"sub-{uid}"))
    _dir.clear()
    _stale.clear()
    _dir["sub-u1"] = _member("o28", [(T1, "项目一组")])
    _dir["sub-u2"] = _member("o28", [])

    async def _cached(sub, **kw):  # 只读展示用：bo 挂了就是上次的旧值
        return _stale.get(sub) if _dir.get(sub) is _DOWN else _dir.get(sub)

    async def _fresh(sub):  # 授权判断用：bo 挂了就抛
        if _dir.get(sub) is _DOWN:
            raise DirectoryUnavailable
        return _dir.get(sub)

    monkeypatch.setattr(api.bo_directory, "directory_enabled", lambda: True)
    monkeypatch.setattr(api.bo_directory, "get_memberships", _cached)
    monkeypatch.setattr(api.bo_directory, "get_memberships_fresh", _fresh)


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
    monkeypatch.setattr(api.bo_directory, "directory_enabled", lambda: False)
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
    monkeypatch.setattr(api, "get_user_db", lambda: SimpleNamespace(get_provider_sub=lambda uid: f"sub-{uid}"))
    monkeypatch.setattr(api.bo_directory, "directory_enabled", lambda: False)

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

"""P2-⑦：组织用户第一次分享自己名下的 skill 时，bh 把它迁进公司；旧路径永久转发。"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import sqlalchemy as sa
import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from blade_hub import database, skill_aliases, skill_authz, skill_migrate, skill_owners, skill_scopes
from blade_hub.auth.bo_directory import Memberships, TeamRef
from blade_hub.config import settings
from blade_hub.gitea.access import SkillsAccess, Tenant
from blade_hub.gitea.client import GiteaClient
from blade_hub.gitea.errors import GiteaError, GiteaNotFound
from blade_hub.routers import skill_sharing as api
from blade_hub.routers import skills as skills_api
from blade_hub.skill_acl_models import SkillAlias, SkillArchive, SkillAudit, SkillOwner, SkillScope
from blade_hub.skill_share_models import SkillShare
from blade_hub.skill_stats_models import SkillCallDaily, SkillUserRecent

T1 = "3f2a9c1e-7b44-4d10-9a6e-0c5d8e2b1f77"


@pytest.fixture
async def session(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[
            SkillAlias.__table__, SkillArchive.__table__, SkillAudit.__table__, SkillOwner.__table__, SkillScope.__table__, SkillShare.__table__,
            SkillCallDaily.__table__, SkillUserRecent.__table__,
        ])
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(database, "async_session_factory", factory)
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    monkeypatch.setattr(skill_authz, "get_user_db", lambda: SimpleNamespace(get_provider_sub=lambda uid: f"sub-{uid}"))
    monkeypatch.setattr(skill_migrate, "get_user_db", lambda: SimpleNamespace(get_gitea_username=lambda uid: f"g-{uid}"))
    monkeypatch.setattr(skill_authz.bo_directory, "directory_enabled", lambda: True)
    _dir.clear()
    _dir["sub-u1"] = Memberships(sub="s", pool_id="p1", org_id="o28", user_type="org", status="active",
                                 teams=(TeamRef(id=T1, kind="team", name="项目一组", role="member"),), assignments=())

    async def _checked(sub, *, force=False, **_):
        return _dir.get(sub)

    monkeypatch.setattr(skill_authz.bo_directory, "get_memberships_checked", _checked)
    skill_aliases._cache.clear()
    skill_aliases._occupied.clear()
    skill_aliases.invalidate()
    # 中间件问 Gitea「旧路径下还有没有仓库」：默认答"没有"（正常的别名场景）
    class _Vacant:
        async def get_repo(self, org, name, *, token):
            return None

    monkeypatch.setattr("blade_hub.gitea.runtime.get_gitea_client", lambda: _Vacant())
    async with factory() as s:
        yield s
    await engine.dispose()


_dir: dict = {}


class _Gitea:
    def __init__(self, taken=False):
        self.calls: list[tuple] = []
        self.taken = taken  # 公司里已有同名的
        self.moved = False
        self.fail_transfer: Exception | None = None
        self.fail_private = False
        self.starred = False  # 迁之前创建者装着没有
        self.fail_star = False

    async def is_starred(self, owner, name, *, token):
        return self.starred

    async def star_repo(self, owner, name, *, token):
        if self.fail_star:
            raise GiteaError(500, "boom")
        self.calls.append(("star", owner, name, token))

    async def get_org(self, name, *, token):
        return SimpleNamespace(username=name, full_name="28所") if name == "org-o28" else None

    async def get_repo(self, org, name, *, token):
        if org == "org-o28":
            if self.taken:
                return SimpleNamespace(id=99, owner_login="org-o28", name=name, permissions=SimpleNamespace(admin=False))
            return SimpleNamespace(id=1, owner_login="org-o28", owner_display_name="28所", name=name,
                                   permissions=SimpleNamespace(admin=True)) if self.moved else None
        if self.moved:
            raise GiteaNotFound(307, "moved")  # Gitea 给旧路径留的跳转，bh 当没有
        return SimpleNamespace(id=1, owner_login="alice", name=name, permissions=SimpleNamespace(admin=True))

    async def transfer_repo(self, owner, name, *, new_owner, token):
        if self.fail_transfer:
            raise self.fail_transfer
        self.calls.append(("transfer", owner, name, new_owner, token))
        self.moved = True

    async def update_repo(self, org, name, *, token, **kw):
        if self.fail_private:
            raise GiteaError(500, "boom")
        self.calls.append(("update", org, name, kw))

    async def is_collaborator(self, org, repo, username, *, token):
        return username in getattr(self, "survived", set())

    async def add_collaborator(self, org, repo, username, *, permission, token):
        self.calls.append(("collab", org, username, permission, token))

    async def find_team_id(self, org, name, *, token):
        return {"t-3f2a9c1e7b44": 7, "all": 9}.get(name)

    async def add_team_repo(self, team_id, org, repo, *, token):
        self.calls.append(("add_team", team_id))


def _access(client, org_id="o28"):
    return SkillsAccess(client, "PAT", SimpleNamespace(id="u1"), "alice", False, Tenant(pool_id="p1", org_id=org_id))


def _repo():
    return SimpleNamespace(id=1, owner_login="alice", name="skill--demo")


def _body(scope_type="org", scope_id="o28", permission="read"):
    return api.ScopeRequest(scope_type=scope_type, scope_id=scope_id, permission=permission)


async def _status(coro) -> int:
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code


async def test_first_share_moves_the_skill_into_the_company_then_shares(session):
    session.add(SkillShare(skill_org="alice", skill_name="demo", recipient_user_id="u2", sharer_user_id="u1"))
    await session.commit()
    g = _Gitea()
    # 分享面板打开先拉「分享到了哪」：还没迁进公司的自己的 skill，是空的，不是 400
    assert (await api.list_scopes("alice", "demo", _access(g), session)).scopes == []
    await api.grant_scope("alice", "demo", _body(), _access(g), session)
    assert g.calls == [
        ("transfer", "alice", "skill--demo", "org-o28", "ADMIN"),
        ("update", "org-o28", "skill--demo", {"private": True}),  # 个人空间的是公开的，进公司要变私有
        ("collab", "org-o28", "alice", "admin", "ADMIN"),
        ("collab", "org-o28", "g-u2", "read", "ADMIN"),  # 老的被分享方补回协作者位（transfer 可能清掉了）
        ("add_team", 9),  # 然后才是这次的分享
    ]
    assert await skill_owners.owner_of(session, 1) == "u1"
    assert await skill_aliases.resolve("Alice", "Demo") == ("org-o28", "demo")  # 旧路径永久转发
    share = (await session.exec(select(SkillShare))).one()
    assert (share.skill_org, share.skill_name) == ("org-o28", "demo")
    actions = [(r.action, r.result, r.skill_org) for r in (await session.exec(select(SkillAudit))).all()]
    assert actions == [("skill.migrate", "ok", "org-o28"), ("skill.scope.grant", "ok", "org-o28")]
    # 再分享一次：已经在公司里了，不再迁
    g.calls.clear()
    await api.grant_scope("org-o28", "demo", _body("team", T1), _access(g), session)
    assert g.calls == [("add_team", 7)]


async def test_everything_is_checked_before_the_repo_is_moved(session):
    # 目标不合法 / 人已经不在这家公司：不能先把仓库搬了再报错
    for body, status in ((_body(permission="write"), 400), (_body("org", "o15"), 400), (_body("team", "aaaaaaaa-0000-4000-8000-000000000002"), 403)):
        g = _Gitea()
        assert await _status(api.grant_scope("alice", "demo", body, _access(g), session)) == status and g.calls == []
    _dir["sub-u1"] = Memberships(sub="s", pool_id="p1", org_id="o15", user_type="org", status="active", teams=(), assignments=())
    g = _Gitea()
    assert await _status(api.grant_scope("alice", "demo", _body(), _access(g), session)) == 403 and g.calls == []


async def test_migration_guards(session):
    # 公司里已有同名的：不迁，让他先改名
    with pytest.raises(HTTPException) as exc:
        await skill_migrate.into_company(session, _access(_Gitea(taken=True)), "ADMIN", _repo())
    assert exc.value.status_code == 409
    # 并发的另一个请求刚迁完（同一个仓库 id）：不是冲突
    g = _Gitea()
    g.moved = True
    assert (await skill_migrate.into_company(session, _access(g), "ADMIN", _repo())).owner_login == "org-o28" and g.calls == []
    # 公司 org 还没投影出来
    with pytest.raises(HTTPException) as exc:
        await skill_migrate.into_company(session, _access(_Gitea(), org_id="o15"), "ADMIN", _repo())
    assert exc.value.status_code == 503
    # Gitea 拒绝 transfer：什么都没记，审计记失败——记在公司名下，组织管理员查得到
    g = _Gitea()
    g.fail_transfer = GiteaError(500, "boom")
    with pytest.raises(HTTPException):
        await skill_migrate.into_company(session, _access(g), "ADMIN", _repo())
    assert await skill_owners.owner_of(session, 1) is None and await skill_aliases.resolve("alice", "demo") is None
    assert [(r.result, r.skill_org) for r in (await session.exec(select(SkillAudit))).all()] == [("failed", "org-o28")]
    assert (await session.exec(select(SkillOwner))).all() == []  # 没搬成，事前落的标记撤掉了
    # 不是我名下的 / 我不是组织用户：不算要迁的
    assert skill_migrate.is_my_personal_skill(_access(g), SimpleNamespace(owner_login="bob", name="skill--x")) is False
    assert skill_migrate.is_my_personal_skill(_access(g, org_id=""), _repo()) is False
    assert skill_migrate.is_my_personal_skill(_access(g), _repo()) is True


async def test_stale_destination_share_rows_lose_to_the_migrated_ones(session):
    # 新路径下有上一个同名仓库（已经不存在）留下的分享行：该丢的是它，不是正在迁的这份；
    # 它的接收者也不能因此拿到这个新仓库的权限
    session.add(SkillShare(skill_org="org-o28", skill_name="demo", recipient_user_id="u2", sharer_user_id="u9"))
    session.add(SkillShare(skill_org="org-o28", skill_name="demo", recipient_user_id="u7", sharer_user_id="u9"))
    session.add(SkillShare(skill_org="alice", skill_name="demo", recipient_user_id="u2", sharer_user_id="u1"))
    await session.commit()
    g = _Gitea()
    moved = await skill_migrate.into_company(session, _access(g), "ADMIN", _repo())
    assert moved.owner_login == "org-o28"
    rows = sorted((r.recipient_user_id, r.sharer_user_id) for r in (await session.exec(select(SkillShare))).all())
    assert rows == [("u2", "u1")]  # 目的地上残留的两行（含只在目的地有的 u7）全清掉
    assert not [c for c in g.calls if c[0] == "collab" and c[2] == "g-u7"]


async def test_unfinished_settlement_blocks_sharing_and_is_finished_next_time(session):
    # 搬完了、改私有一直失败：不能算分享成功（仓库还是公开的）；标记留着
    g = _Gitea()
    g.fail_private = True
    assert await _status(api.grant_scope("alice", "demo", _body(), _access(g), session)) == 503
    assert g.moved and ("add_team", 9) not in g.calls
    row = (await session.exec(select(SkillOwner))).one()
    assert row.origin == "migrate:pending:alice" and row.owner_user_id == "u1"
    assert await skill_aliases.resolve("alice", "demo") == ("org-o28", "demo")  # 别名已经在
    # 下次在公司路径上分享：先把收尾补完（改私有、admin 位），再分享；标记改成 migrate
    g.fail_private = False
    g.calls.clear()
    await api.grant_scope("org-o28", "demo", _body(), _access(g), session)
    assert [c[0] for c in g.calls] == ["update", "collab", "add_team"]
    assert (await session.exec(select(SkillOwner))).one().origin == skill_migrate.DONE
    assert [r.result for r in (await session.exec(select(SkillAudit))).all() if r.action == "skill.migrate"] == ["ok"]


async def test_indeterminate_transfer_is_settled_when_the_repo_did_move(session):
    class Flaky(_Gitea):
        async def transfer_repo(self, owner, name, *, new_owner, token):
            self.moved = True  # Gitea 搬了，响应丢了
            raise GiteaError(0, "网络错误: timeout")

    g = Flaky()
    moved = await skill_migrate.into_company(session, _access(g), "ADMIN", _repo())
    assert moved.owner_login == "org-o28"
    assert await skill_aliases.resolve("alice", "demo") == ("org-o28", "demo")
    assert (await session.exec(select(SkillOwner))).one().origin == skill_migrate.DONE


async def test_old_paths_are_rewritten_by_the_middleware(session):
    await skill_aliases.record(session, "alice", "demo", "org-o28", "demo")
    await skill_aliases.record(session, "org-o28", "demo", "org-o28", "demo2")  # 之后又改了名：沿链走到头
    seen = []

    async def app(scope, receive, send):
        seen.append((scope["path"], scope["raw_path"]))

    mw = skill_aliases.SkillAliasMiddleware(app)
    for path in ("/api/skills/Alice/Demo", "/api/skills/alice/demo/files/a b.md", "/api/me/skills/alice/demo/install",
                 "/api/skills/org-o28/other", "/api/skills/audit", "/api/other"):
        await mw({"type": "http", "path": path, "raw_path": path.replace(" ", "%20").encode()}, None, None)
    assert seen == [
        ("/api/skills/org-o28/demo2", b"/api/skills/org-o28/demo2"),
        ("/api/skills/org-o28/demo2/files/a b.md", b"/api/skills/org-o28/demo2/files/a%20b.md"),
        ("/api/me/skills/org-o28/demo2/install", b"/api/me/skills/org-o28/demo2/install"),
        ("/api/skills/org-o28/other", b"/api/skills/org-o28/other"),
        ("/api/skills/audit", b"/api/skills/audit"),
        ("/api/other", b"/api/other"),
    ]
    # 搬回去（新→旧）：反向那条删掉，不成环；这个路径下新建了真仓库：别名让路
    await skill_aliases.record(session, "org-o28", "demo2", "alice", "demo")
    assert await skill_aliases.resolve("org-o28", "demo2") == ("alice", "demo")
    assert await skill_aliases.resolve("alice", "demo") is None
    await skill_aliases.forget_old(session, "org-o28", "demo2")
    assert await skill_aliases.resolve("org-o28", "demo2") is None
    # 链 A→B→C 中间的 B 被重新占用：A 直接指到 C，不会落到 B 上的新仓库
    await skill_aliases.record(session, "a", "s", "b", "s")
    await skill_aliases.record(session, "b", "s", "c", "s")
    assert await skill_aliases.resolve("a", "s") == ("c", "s")
    await skill_aliases.forget_old(session, "b", "s")
    assert await skill_aliases.resolve("b", "s") is None and await skill_aliases.resolve("a", "s") == ("c", "s")
    skill_aliases.invalidate()  # 从库里重读也一样
    assert await skill_aliases.resolve("a", "s") == ("c", "s")
    # 终点 C 上的仓库删了、后来在 C 新建了个不相干的：指向 C 的老链接全部作废，不能落到新仓库上
    await skill_aliases.forget_old(session, "c", "s")
    assert await skill_aliases.resolve("a", "s") is None
    skill_aliases.invalidate()
    assert await skill_aliases.resolve("a", "s") is None


async def test_gitea_redirects_are_treated_as_not_found():
    client = GiteaClient("http://gitea.test")
    client._http = httpx.AsyncClient(
        base_url="http://gitea.test/api/v1",
        transport=httpx.MockTransport(lambda req: httpx.Response(307, headers={"location": "/api/v1/repos/org-o28/skill--demo"})),
    )
    assert await client.get_repo("alice", "skill--demo", token="T") is None
    with pytest.raises(GiteaNotFound):
        await client.star_repo("alice", "skill--demo", token="T")


async def test_scope_panel_is_offered_for_an_org_users_own_personal_skill(monkeypatch):
    from blade_hub.models import SkillDetail

    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    detail = SkillDetail(id="alice/demo", name="demo", description="", content="", is_owner=True)
    assert (await skills_api._limit_scope_panel(detail, _access(_Gitea()))).can_manage_scopes is True
    assert (await skills_api._limit_scope_panel(detail, _access(_Gitea(), org_id=""))).can_manage_scopes is False  # 个人用户
    other = SkillDetail(id="bob/demo", name="demo", description="", content="", is_owner=False)
    assert (await skills_api._limit_scope_panel(other, _access(_Gitea()))).can_manage_scopes is False


async def test_marker_written_before_transfer_makes_a_crash_recoverable(session):
    # 进程在 transfer 之后、别名写之前死了：只有事前的标记（带旧 org）。下次在公司路径上分享，从标记接着做
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "migrate:pending:alice")
    g = _Gitea()
    g.moved = True
    await api.grant_scope("org-o28", "demo", _body(), _access(g), session)
    assert await skill_aliases.resolve("alice", "demo") == ("org-o28", "demo")
    assert (await session.exec(select(SkillOwner))).one().origin == skill_migrate.DONE
    assert [c[0] for c in g.calls] == ["update", "collab", "add_team"]


async def test_recipients_who_cannot_be_restored(session):
    session.add(SkillShare(skill_org="alice", skill_name="demo", recipient_user_id="u2", sharer_user_id="u1"))
    session.add(SkillShare(skill_org="alice", skill_name="demo", recipient_user_id="u3", sharer_user_id="u1"))
    session.add(SkillShare(skill_org="alice", skill_name="demo", recipient_user_id="u4", sharer_user_id="u1", created_collaborator=False))
    await session.commit()

    class Picky(_Gitea):
        async def add_collaborator(self, org, repo, username, *, permission, token):
            if username == "g-u2":
                raise GiteaNotFound(404, "no such user")  # 人已经不在 Gitea 了：这条分享销掉
            if username == "g-u3":
                raise GiteaError(500, "boom")  # 一时补不上：不能算做完
            await super().add_collaborator(org, repo, username, permission=permission, token=token)

    g = Picky()
    g.survived = {"g-u4"}  # 分享前就是可写协作者、transfer 没清掉：不动，别把他降成只读
    assert await _status(api.grant_scope("alice", "demo", _body(), _access(g), session)) == 503
    assert [r.recipient_user_id for r in (await session.exec(select(SkillShare))).all()] == ["u3", "u4"]
    assert not [c for c in g.calls if c[0] == "collab" and c[2] == "g-u4"]
    assert (await session.exec(select(SkillOwner))).one().origin.startswith(skill_migrate.PENDING)
    # 查协作者位一时查不到：不能凭猜测给 read（会把可写的降级），503 留标记
    class Blind(_Gitea):
        async def is_collaborator(self, org, repo, username, *, token):
            raise GiteaError(500, "boom")

    blind = Blind()
    blind.moved = True
    assert await _status(api.grant_scope("org-o28", "demo", _body(), _access(blind), session)) == 503
    assert (await session.exec(select(SkillOwner))).one().origin.startswith(skill_migrate.PENDING)


async def test_recreated_collaborators_are_marked_so_revoke_removes_them(session):
    # 分享前就是协作者的（created_collaborator=False）被 transfer 清掉、这里补回：标记要改成 True，
    # 不然以后撤销这条分享只删行不撤权限
    session.add(SkillShare(skill_org="alice", skill_name="demo", recipient_user_id="u2", sharer_user_id="u1", created_collaborator=False))
    await session.commit()
    await api.grant_scope("alice", "demo", _body(), _access(_Gitea()), session)
    assert (await session.exec(select(SkillShare))).one().created_collaborator is True


async def test_pending_migration_is_recovered_before_the_pat_load(session):
    # 搬完、改私有成功、创建者 admin 位没补上、别名也没写：用创建者 PAT 从旧路径或公司路径读都是 404。
    # 分享 / 看范围之前先按登记用 admin token 找到它、把收尾做完
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "migrate:pending:alice")

    class Invisible(_Gitea):
        async def get_repo(self, org, name, *, token):
            # 创建者的 PAT：收尾把 admin 位补上之前读不到（私有仓库），补上之后才行
            if token != "ADMIN" and ("collab", "org-o28", "alice", "admin", "ADMIN") not in self.calls:
                raise GiteaNotFound(404, "private, no access")
            return await super().get_repo(org, name, token=token)

    g = Invisible()
    g.moved = True
    assert (await api.list_scopes("alice", "demo", _access(g), session)).scopes == []
    assert await skill_aliases.resolve("alice", "demo") == ("org-o28", "demo")
    assert (await session.exec(select(SkillOwner))).one().origin == skill_migrate.DONE
    # 标记落了但 transfer 没发生（进程死在中间）：撤掉标记，按普通个人 skill 走
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "migrate:pending:alice")
    g = _Gitea()
    await api.grant_scope("alice", "demo", _body(), _access(g), session)
    assert g.calls[0][0] == "transfer" and (await session.exec(select(SkillOwner))).one().origin == skill_migrate.DONE


async def test_creator_admin_bit_is_mandatory(session):
    class NoAdmin(_Gitea):
        async def add_collaborator(self, org, repo, username, *, permission, token):
            if permission == "admin":
                raise GiteaError(500, "boom")  # 仓库已经私有：创建者没有 admin 位就自己都打不开
            await super().add_collaborator(org, repo, username, permission=permission, token=token)

    g = NoAdmin()
    assert await _status(api.grant_scope("alice", "demo", _body(), _access(g), session)) == 503
    assert (await session.exec(select(SkillOwner))).one().origin.startswith(skill_migrate.PENDING)
    assert ("add_team", 9) not in g.calls


async def test_alias_yields_when_a_real_repo_reappears_at_the_old_path(session, monkeypatch):
    await skill_aliases.record(session, "alice", "demo", "org-o28", "demo")

    class Client:
        def __init__(self):
            self.asked = 0

        async def get_repo(self, org, name, *, token):
            self.asked += 1
            return SimpleNamespace(id=5, owner_login=org, name=name)  # 旧路径下又 fork 了一个同名的

    c = Client()
    monkeypatch.setattr("blade_hub.gitea.runtime.get_gitea_client", lambda: c)
    seen = []

    async def app(scope, receive, send):
        seen.append(scope["path"])

    mw = skill_aliases.SkillAliasMiddleware(app)
    for _ in range(3):
        await mw({"type": "http", "path": "/api/skills/alice/demo", "raw_path": b"/api/skills/alice/demo"}, None, None)
    assert seen == ["/api/skills/alice/demo"] * 3 and c.asked == 1  # 不改写；结果缓存一分钟
    # 反过来（旧路径下确实没有了）也只问一次
    skill_aliases._occupied.clear()

    class Gone(Client):
        async def get_repo(self, org, name, *, token):
            self.asked += 1
            return None

    c = Gone()
    monkeypatch.setattr("blade_hub.gitea.runtime.get_gitea_client", lambda: c)
    seen.clear()
    for _ in range(3):
        await mw({"type": "http", "path": "/api/skills/alice/demo", "raw_path": b"/api/skills/alice/demo"}, None, None)
    assert seen == ["/api/skills/org-o28/demo"] * 3 and c.asked == 1
    # 写 / 删不用缓存的「没有」：每次都问（缓存期内有人在旧路径建了仓库也不会写错地方）
    seen.clear()
    for method in ("PUT", "DELETE", "GET"):
        await mw({"type": "http", "method": method, "path": "/api/skills/alice/demo", "raw_path": b"/api/skills/alice/demo"}, None, None)
    assert seen == ["/api/skills/org-o28/demo"] * 3 and c.asked == 3
    # 目标仓库 id 也一样：写请求不复用缓存（缓存期内新路径下的仓库可能被换掉）
    skill_aliases._occupied.clear()
    await skill_aliases.record(session, "alice", "demo", "org-o28", "demo", 1)

    class Swapped(Client):
        def __init__(self):
            super().__init__()
            self.current = 1

        async def get_repo(self, org, name, *, token):
            self.asked += 1
            return SimpleNamespace(id=self.current, owner_login=org, name=name) if org == "org-o28" else None

    c = Swapped()
    monkeypatch.setattr("blade_hub.gitea.runtime.get_gitea_client", lambda: c)
    seen.clear()
    await mw({"type": "http", "method": "GET", "path": "/api/skills/alice/demo", "raw_path": b"/api/skills/alice/demo"}, None, None)
    c.current = 2  # 一分钟内目标被换成了别的仓库
    await mw({"type": "http", "method": "PUT", "path": "/api/skills/alice/demo", "raw_path": b"/api/skills/alice/demo"}, None, None)
    assert seen == ["/api/skills/org-o28/demo", "/api/skills/alice/demo"]
    # 写别名时把两个路径的占用缓存清掉：旧路径刚被探成"有仓库"、随后迁走了，不能再按旧结论拒绝改写
    skill_aliases._occupied[("alice", "demo")] = (7, 10**12)
    await skill_aliases.record(session, "alice", "demo", "org-o28", "demo2")
    assert ("alice", "demo") not in skill_aliases._occupied
    skill_aliases._occupied.clear()
    c = Gone()
    monkeypatch.setattr("blade_hub.gitea.runtime.get_gitea_client", lambda: c)
    # 问不了（admin token 失效 / Gitea 出错）：不改写，也不缓存
    skill_aliases._occupied.clear()

    class Broken(Client):
        async def get_repo(self, org, name, *, token):
            self.asked += 1
            raise RuntimeError("401")

    c = Broken()
    monkeypatch.setattr("blade_hub.gitea.runtime.get_gitea_client", lambda: c)
    seen.clear()
    for _ in range(2):
        await mw({"type": "http", "path": "/api/skills/alice/demo", "raw_path": b"/api/skills/alice/demo"}, None, None)
    assert seen == ["/api/skills/alice/demo"] * 2 and c.asked == 2


async def test_recovery_requires_current_membership(session):
    # 标记还在、令牌还写着这家公司，但 bo 说他已经调走了：不能用 admin token 替他把 admin 位补回来
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "migrate:pending:alice")
    _dir["sub-u1"] = Memberships(sub="s", pool_id="p1", org_id="o15", user_type="org", status="active", teams=(), assignments=())
    g = _Gitea()
    g.moved = True
    assert await _status(api.list_scopes("alice", "demo", _access(g), session)) == 403
    assert g.calls == [] and (await session.exec(select(SkillOwner))).one().origin == "migrate:pending:alice"


async def test_inconclusive_probe_keeps_the_marker(session):
    class Outage(_Gitea):
        async def transfer_repo(self, owner, name, *, new_owner, token):
            self.moved = True  # Gitea 其实搬了
            raise GiteaError(0, "timeout")

        async def get_repo(self, org, name, *, token):
            if org == "org-o28" and self.moved and not getattr(self, "probe_ok", False):
                raise GiteaError(0, "timeout")  # 同一次故障：探也探不到
            return await super().get_repo(org, name, token=token)

    g = Outage()
    assert await _status(skill_migrate.into_company(session, _access(g), "ADMIN", _repo())) == 503
    assert (await session.exec(select(SkillOwner))).one().origin == "migrate:pending:alice"  # 标记留着
    g.probe_ok = True  # 故障过去了：从公司路径分享，recover_pending 接手
    await api.grant_scope("org-o28", "demo", _body(), _access(g), session)
    assert (await session.exec(select(SkillOwner))).one().origin == skill_migrate.DONE


async def test_collaborator_flag_is_set_before_the_grant(session):
    session.add(SkillShare(skill_org="alice", skill_name="demo", recipient_user_id="u2", sharer_user_id="u1", created_collaborator=False))
    await session.commit()

    class Lossy(_Gitea):
        async def add_collaborator(self, org, repo, username, *, permission, token):
            if username == "g-u2":
                self.survived = {"g-u2"}  # Gitea 给了，响应丢了
                raise GiteaError(0, "timeout")
            await super().add_collaborator(org, repo, username, permission=permission, token=token)

    g = Lossy()
    assert await _status(api.grant_scope("alice", "demo", _body(), _access(g), session)) == 503
    assert (await session.exec(select(SkillShare))).one().created_collaborator is True  # 标记先落
    await api.grant_scope("org-o28", "demo", _body(), _access(g), session)  # 重试：已是协作者，跳过；标记仍为 True
    assert (await session.exec(select(SkillShare))).one().created_collaborator is True
    assert (await session.exec(select(SkillOwner))).one().origin == skill_migrate.DONE


async def test_personal_share_mutations_take_the_old_path_lock(session, monkeypatch):
    # 迁移拿着旧路径的锁；个人 skill 的点对点分享 / 撤销也得拿同一把，才不会把行记到已经搬走的路径上
    taken: list[tuple[str, str]] = []
    real = skill_scopes.name_lock

    def _spy(org, name):
        taken.append((org.lower(), name.lower()))
        return real(org, name)

    monkeypatch.setattr(skills_api.skill_scopes, "name_lock", _spy)
    monkeypatch.setattr(skill_migrate.skill_scopes, "name_lock", _spy)
    monkeypatch.setattr(skills_api, "get_user_db", lambda: SimpleNamespace(
        find_user_id_by_username=lambda n: "u2", get_gitea_username=lambda uid: "g-u2", get_by_id=lambda uid: None))

    class Personal(_Gitea):
        async def get_repo(self, org, name, *, token):
            return SimpleNamespace(id=1, owner_login=org, name=name, permissions=SimpleNamespace(admin=False))

    with pytest.raises(HTTPException):  # 没有 admin 位 → 403；锁在判权限之前就拿了
        await skills_api.share_skill("alice", "demo", skills_api.ShareRequest(username="bob"),
                                     SkillsAccess(Personal(), "PAT", SimpleNamespace(id="u1"), "alice", False, Tenant()), session)
    assert ("alice", "skill--demo") in taken
    taken.clear()
    await skill_migrate.into_company(session, _access(_Gitea()), "ADMIN", _repo())
    assert taken[:2] == [("alice", "skill--demo"), ("org-o28", "skill--demo")]


async def test_migrating_into_a_reused_destination_clears_old_incoming_aliases(session):
    # 以前 alice/demo 迁成 org-o28/demo，那个仓库删了；现在 bob 的 demo 迁进同一路径：alice 的老链接不能落到 bob 的仓库上
    await skill_aliases.record(session, "alice", "demo", "org-o28", "demo")
    g = _Gitea()
    bob = SkillsAccess(g, "PAT", SimpleNamespace(id="u2"), "bob", False, Tenant(pool_id="p1", org_id="o28"))
    _dir["sub-u2"] = _dir["sub-u1"]

    class Bobs(_Gitea):
        async def get_repo(self, org, name, *, token):
            if org == "bob":
                return SimpleNamespace(id=1, owner_login="bob", name=name)
            return await super().get_repo(org, name, token=token)

    g = Bobs()
    bob = SkillsAccess(g, "PAT", SimpleNamespace(id="u2"), "bob", False, Tenant(pool_id="p1", org_id="o28"))
    await skill_migrate.into_company(session, bob, "ADMIN", SimpleNamespace(id=1, owner_login="bob", name="skill--demo"))
    assert await skill_aliases.resolve("alice", "demo") is None
    assert await skill_aliases.resolve("bob", "demo") == ("org-o28", "demo")


async def test_alias_does_not_rewrite_when_the_target_path_holds_a_different_repo(session, monkeypatch):
    # alice/demo → org-o28/demo（迁过去的是仓库 1）。那个仓库删了、又在 org-o28/demo 建了仓库 2：老链接不能落到它上
    await skill_aliases.record(session, "alice", "demo", "org-o28", "demo", 1)

    class Client:
        async def get_repo(self, org, name, *, token):
            return SimpleNamespace(id=2, owner_login=org, name=name) if org == "org-o28" else None

    monkeypatch.setattr("blade_hub.gitea.runtime.get_gitea_client", lambda: Client())
    seen = []

    async def app(scope, receive, send):
        seen.append(scope["path"])

    mw = skill_aliases.SkillAliasMiddleware(app)
    await mw({"type": "http", "path": "/api/skills/alice/demo", "raw_path": b"/api/skills/alice/demo"}, None, None)
    assert seen == ["/api/skills/alice/demo"]
    # 目标还是仓库 1：照常改写
    skill_aliases._occupied.clear()

    class Intact(Client):
        async def get_repo(self, org, name, *, token):
            return SimpleNamespace(id=1, owner_login=org, name=name) if org == "org-o28" else None

    monkeypatch.setattr("blade_hub.gitea.runtime.get_gitea_client", lambda: Intact())
    seen.clear()
    await mw({"type": "http", "path": "/api/skills/alice/demo", "raw_path": b"/api/skills/alice/demo"}, None, None)
    assert seen == ["/api/skills/org-o28/demo"]


async def test_recovery_refuses_a_reoccupied_source_path(session):
    # 搬完、收尾没做完；旧路径 alice/demo 又被 fork 出一个新仓库（id 5）。从旧路径来的请求是冲着新仓库去的
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "migrate:pending:alice")
    session.add(SkillShare(skill_org="alice", skill_name="demo", recipient_user_id="u2", sharer_user_id="u1"))
    await session.commit()

    class Reused(_Gitea):
        async def get_repo(self, org, name, *, token):
            if org == "alice":
                return SimpleNamespace(id=5, owner_login="alice", name=name, permissions=SimpleNamespace(admin=True))
            return await super().get_repo(org, name, token=token)

    g = Reused()
    g.moved = True
    assert await skill_migrate.recover_pending(session, _access(g), "ADMIN", "alice", "demo") is None
    assert g.calls == []  # 没动 Gitea，没收尾
    assert (await session.exec(select(SkillOwner))).one().origin == "migrate:pending:alice"
    # 从公司路径来的照常收尾，但旧路径上那些分享行是新仓库的，不能搬
    await api.grant_scope("org-o28", "demo", _body(), _access(g), session)
    assert (await session.exec(select(SkillOwner))).one().origin == skill_migrate.DONE
    assert [(r.skill_org, r.recipient_user_id) for r in (await session.exec(select(SkillShare))).all()] == [("alice", "u2")]


async def test_settle_does_not_guess_when_the_old_path_cannot_be_probed(session):
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "migrate:pending:alice")
    session.add(SkillShare(skill_org="alice", skill_name="demo", recipient_user_id="u2", sharer_user_id="u1"))
    await session.commit()

    class Flaky(_Gitea):
        async def get_repo(self, org, name, *, token):
            if org == "alice":
                raise GiteaError(0, "timeout")
            return await super().get_repo(org, name, token=token)

    g = Flaky()
    g.moved = True
    assert await _status(api.grant_scope("org-o28", "demo", _body(), _access(g), session)) == 503
    assert (await session.exec(select(SkillShare))).one().skill_org == "alice"  # 没搬
    assert (await session.exec(select(SkillOwner))).one().origin.startswith(skill_migrate.PENDING)


async def test_concurrent_first_share_finishes_the_other_ones_settlement(session):
    # 另一个请求刚 transfer 完但收尾没做完（标记还在）：这里看到目的地已是同一个仓库，接着把收尾做完
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", "migrate:pending:alice")
    g = _Gitea()
    g.moved = True
    moved = await skill_migrate.into_company(session, _access(g), "ADMIN", _repo())
    assert moved.owner_login == "org-o28" and [c[0] for c in g.calls] == ["update", "collab"]
    assert (await session.exec(select(SkillOwner))).one().origin == skill_migrate.DONE
    assert await skill_aliases.resolve("alice", "demo") == ("org-o28", "demo")


async def test_call_stats_follow_the_skill_to_its_company_path(session):
    # #317：调用量 / 最近使用按 "org/名字" 记——迁完旧 id 的行要并到新 id，新 id 已有的同日行累加
    session.add(SkillCallDaily(skill_id="alice/demo", day="2026-09-29", count=3))
    session.add(SkillCallDaily(skill_id="Alice/demo", day="2026-09-30", count=1))  # 路由写进来的大小写不一定一致
    session.add(SkillCallDaily(skill_id="org-o28/demo", day="2026-09-29", count=2))
    session.add(SkillUserRecent(user_id="u2", skill_id="alice/demo", org_display="我的", last_at="2026-09-30T01:00:00+00:00"))
    session.add(SkillUserRecent(user_id="u3", skill_id="alice/demo", last_at="2026-09-20T01:00:00+00:00"))
    session.add(SkillUserRecent(user_id="u3", skill_id="org-o28/demo", last_at="2026-09-25T01:00:00+00:00"))
    session.add(SkillCallDaily(skill_id="alice/other", day="2026-09-29", count=7))  # 别的 skill 不动
    await session.commit()
    g = _Gitea()
    moved = await skill_migrate.into_company(session, _access(g), "ADMIN", _repo())

    async def snapshot():
        days = {(r.skill_id, r.day): r.count for r in (await session.exec(select(SkillCallDaily))).all()}
        recent = {(r.user_id, r.skill_id): r.last_at for r in (await session.exec(select(SkillUserRecent))).all()}
        return days, recent

    days, recent = await snapshot()
    assert days == {("org-o28/demo", "2026-09-29"): 5, ("org-o28/demo", "2026-09-30"): 1, ("alice/other", "2026-09-29"): 7}
    assert recent == {
        ("u2", "org-o28/demo"): "2026-09-30T01:00:00+00:00",
        ("u3", "org-o28/demo"): "2026-09-25T01:00:00+00:00",  # 新 id 上更晚的那条留着
    }
    # 搬过去的「最近使用」显示公司，不再是个人空间
    row = (await session.exec(select(SkillUserRecent).where(SkillUserRecent.user_id == "u2"))).one()
    assert row.org_display == "28所"
    # 迁移前读到旧路径、迁完才来写的请求：按别名记到新 id（只认同一个仓库）
    from blade_hub import skill_stats
    await skill_stats.record_call(session, "alice/demo", repo_id=1)
    await skill_stats.record_recent(session, "u4", "alice/demo", "演示", "我的", repo_id=1)
    await skill_stats.record_call(session, "alice/demo", repo_id=2)  # 旧路径上住进来的另一个仓库：不串账
    days, recent = await snapshot()
    assert days[("org-o28/demo", skill_stats._today())] == 1
    assert ("u4", "org-o28/demo") in recent and ("u4", "alice/demo") not in recent
    assert any(k[0] == "alice/demo" for k in days)  # repo_id=2 那笔留在旧 id
    # 收尾可能重跑：再跑一遍计数不能翻倍
    await session.exec(sa.delete(SkillCallDaily).where(SkillCallDaily.skill_id == "alice/demo"))
    await session.commit()
    days, recent = await snapshot()
    await skill_migrate._settle(session, _access(g), "ADMIN", "alice", moved, "org-o28", "demo")
    assert await snapshot() == (days, recent)


async def test_creator_gets_the_skill_reinstalled_after_the_move(session):
    # #317：transfer + 改私有后 star 没了。迁之前装着的，收尾用他自己的 PAT 装回去
    g = _Gitea()
    g.starred = True
    await skill_migrate.into_company(session, _access(g), "ADMIN", _repo())
    assert g.calls[-1] == ("star", "org-o28", "skill--demo", "PAT")



async def test_creator_who_had_uninstalled_it_is_not_reinstalled(session):
    g = _Gitea()  # starred=False：迁之前自己卸了
    await skill_migrate.into_company(session, _access(g), "ADMIN", _repo())
    assert not [c for c in g.calls if c[0] == "star"]
    assert (await session.exec(select(SkillOwner))).one().origin == skill_migrate.DONE


async def test_reinstall_survives_a_crash_and_is_never_done_with_an_admins_pat(session):
    # 标记上带着 ;star：进程死在收尾前，下次从公司路径接着做时照样装回
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", skill_migrate._pending_origin("alice", True))
    g = _Gitea()
    g.moved = True
    await api.grant_scope("org-o28", "demo", _body(), _access(g), session)
    assert ("star", "org-o28", "skill--demo", "PAT") in g.calls
    assert (await session.exec(select(SkillOwner))).one().origin == skill_migrate.DONE
    # 旧格式的标记（没有后缀）照旧能读出旧 org，且不装
    row = SimpleNamespace(origin="migrate:pending:alice")
    assert skill_migrate._pending_old_org(row) == "alice" and skill_migrate._pending_restar(row) is False
    row = SimpleNamespace(origin="migrate:pending:alice;star")
    assert skill_migrate._pending_old_org(row) == "alice" and skill_migrate._pending_restar(row) is True
    # 收尾是别人的请求触发的（代行的组织管理员）：不用他的 PAT 去点 star
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", skill_migrate._pending_origin("alice", True))
    g = _Gitea()
    g.moved = True
    admin = SkillsAccess(g, "ADMIN-PAT", SimpleNamespace(id="u9"), "boss", False, Tenant(pool_id="p1", org_id="o28"))
    await skill_migrate.resettle_if_pending(session, admin, "ADMIN", SimpleNamespace(id=1, owner_login="org-o28", name="skill--demo"))
    assert not [c for c in g.calls if c[0] == "star"]  # 欠着的装回见下一条测试


async def test_reinstall_failure_does_not_block_the_share(session):
    g = _Gitea()
    g.starred = True
    g.fail_star = True
    await skill_migrate.into_company(session, _access(g), "ADMIN", _repo())
    audit = (await session.exec(select(SkillAudit))).one()
    assert "restar_failed" in (audit.detail or "")
    # 装回欠着，下次接着装
    assert (await session.exec(select(SkillOwner))).one().origin == skill_migrate._pending_origin("alice", True)
    g.fail_star = False
    g.calls.clear()
    await skill_migrate.recover_pending(session, _access(g), "ADMIN", "org-o28", "demo")
    assert ("star", "org-o28", "skill--demo", "PAT") in g.calls
    assert (await session.exec(select(SkillOwner))).one().origin == skill_migrate.DONE


async def test_a_write_that_resolved_before_the_alias_is_relocated_after_writing(session, monkeypatch):
    # 查别名时还没有别名、写之前迁移整个跑完了（别名落下、旧行已并走）：写完的复查把这一笔搬到新 id
    from blade_hub import skill_stats
    g = _Gitea()
    await skill_migrate.into_company(session, _access(g), "ADMIN", _repo())  # 别名已在：alice/demo → org-o28/demo（repo 1）
    real = skill_stats._current_id
    calls = {"n": 0}

    async def stale_first(sess, sid, rid):
        calls["n"] += 1
        return sid if calls["n"] == 1 else await real(sess, sid, rid)  # 第一次查：模拟别名还没落下

    monkeypatch.setattr(skill_stats, "_current_id", stale_first)
    await skill_stats.record_call(session, "alice/demo", repo_id=1)
    calls["n"] = 0
    await skill_stats.record_recent(session, "u5", "alice/demo", "演示", "我的", repo_id=1)
    days = {r.skill_id for r in (await session.exec(select(SkillCallDaily))).all()}
    recent = {(r.user_id, r.skill_id) for r in (await session.exec(select(SkillUserRecent))).all()}
    assert days == {"org-o28/demo"} and recent == {("u5", "org-o28/demo")}
    # 改道写进来的「最近使用」显示公司（新 id 上还没别的行时退回公司 org 名），不是请求带来的「我的」
    row = (await session.exec(select(SkillUserRecent))).one()
    assert row.org_display == "org-o28"
    monkeypatch.setattr(skill_stats, "_current_id", real)
    await skill_stats.record_recent(session, "u6", "alice/demo", "演示", "我的", repo_id=1)
    labels = {r.user_id: r.org_display for r in (await session.exec(select(SkillUserRecent))).all()}
    assert labels["u6"] == "org-o28"


async def test_an_admin_finishing_a_migration_keeps_the_creator_as_owner_and_defers_the_reinstall(session):
    # 代行的组织管理员的请求把没收尾完的迁移做完：owner 还是创建者、admin 位给创建者、
    # 装回欠着（标记留着），创建者下次自己的请求再补上
    await skill_owners.record(session, 1, "org-o28", "demo", "u1", skill_migrate._pending_origin("alice", True))
    g = _Gitea()
    g.moved = True
    admin = SkillsAccess(g, "ADMIN-PAT", SimpleNamespace(id="u9"), "boss", False, Tenant(pool_id="p1", org_id="o28"))
    await skill_migrate.resettle_if_pending(session, admin, "ADMIN", SimpleNamespace(id=1, owner_login="org-o28", name="skill--demo"))
    row = (await session.exec(select(SkillOwner))).one()
    assert row.owner_user_id == "u1" and row.origin == skill_migrate._pending_origin("alice", True)
    assert ("collab", "org-o28", "g-u1", "admin", "ADMIN") in g.calls
    assert not [c for c in g.calls if c[0] == "star" or (c[0] == "collab" and c[2] == "boss")]
    # 创建者自己来（分享面板打开先拉范围）：接着做完、装回
    g.calls.clear()
    await skill_migrate.recover_pending(session, _access(g), "ADMIN", "org-o28", "demo")
    assert ("star", "org-o28", "skill--demo", "PAT") in g.calls
    assert (await session.exec(select(SkillOwner))).one().origin == skill_migrate.DONE

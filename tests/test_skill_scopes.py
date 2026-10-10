"""P2：分享范围记账 + Gitea 团队授权同步（设计稿 §6）。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from blade_hub import skill_scopes
from blade_hub.gitea import service as gitea_service
from blade_hub.gitea.client import GiteaClient
from blade_hub.gitea.errors import GiteaError, GiteaNotFound
from blade_hub.skill_acl_models import SkillScope
from blade_hub.skill_scopes import ScopeError

TEAM = "3f2a9c1e-7b44-4d10-9a6e-0c5d8e2b1f77"


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[SkillScope.__table__])
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()


class _Client:
    def __init__(self, teams: dict[str, int]):
        self.teams = teams
        self.calls: list[tuple] = []
        self.fail: Exception | None = None
        self.now_id: dict[str, int | None] = {}  # 这个名字现在对应的仓库 id（默认 1）

    async def find_team_id(self, org, name, *, token):
        assert token == "ADMIN"  # owner 的 PAT 动不了 org 的团队
        return self.teams.get(name)

    async def get_repo(self, org, name, *, token):
        rid = self.now_id.get(name, 1)
        return None if rid is None else SimpleNamespace(id=rid, owner_login=org, name=name)

    async def add_team_repo(self, team_id, org, repo, *, token):
        if self.fail:
            raise self.fail
        self.calls.append(("add", team_id, org, repo, token))

    async def remove_team_repo(self, team_id, org, repo, *, token):
        if self.fail:
            raise self.fail
        self.calls.append(("remove", team_id, org, repo, token))


def _repo(owner="org-o28", rid=1, name="skill--demo"):
    return SimpleNamespace(id=rid, owner_login=owner, name=name)


def _teams():
    return _Client({"t-3f2a9c1e7b44": 7, "all": 9})


async def _grant(session, c, repo=None, **kw):
    kw = {"scope_type": "team", "scope_id": TEAM, "permission": "read", "granted_by": "u1"} | kw
    await skill_scopes.grant(session, c, "ADMIN", repo or _repo(), **kw)


async def _revoke(session, c, repo=None, **kw):
    kw = {"scope_type": "team", "scope_id": TEAM} | kw
    await skill_scopes.revoke(session, c, "ADMIN", repo or _repo(), **kw)


def test_team_slug_matches_bo_projection():
    assert gitea_service.team_slug(TEAM) == "t-3f2a9c1e7b44"


async def test_grant_adds_repo_to_the_team_and_is_idempotent(session):
    c = _teams()
    for _ in range(2):
        await _grant(session, c)
    await _grant(session, c, scope_type="org", scope_id="o28")
    assert c.calls[0] == ("add", 7, "org-o28", "skill--demo", "ADMIN")
    assert c.calls[2] == ("add", 9, "org-o28", "skill--demo", "ADMIN")
    # Team 与公司平级：各一行，重复分享不多记
    rows = await skill_scopes.list_for(session, 1)
    assert [(r.scope_type, r.scope_id, r.permission, r.granted_by) for r in rows] == [
        ("team", TEAM, "read", "u1"), ("org", "o28", "read", "u1"),
    ]


async def test_scope_id_variants_collapse_to_one_row(session):
    c = _teams()
    await _grant(session, c)
    await _grant(session, c, scope_id=f"  {TEAM.upper()} ")
    await _grant(session, c, _repo("Org-O28"), scope_type="org", scope_id="O28")
    await _grant(session, c, scope_type="org", scope_id="o28")
    rows = await skill_scopes.list_for(session, 1)
    assert [(r.scope_type, r.scope_id, r.skill_org) for r in rows] == [
        ("team", TEAM, "org-o28"), ("org", "o28", "org-o28"),
    ]
    await _revoke(session, c, scope_id=TEAM.upper())  # 换个写法撤，撤的是同一行
    assert [r.scope_type for r in await skill_scopes.list_for(session, 1)] == ["org"]


async def test_revoke_tolerates_missing_team_and_missing_repo(session):
    c = _teams()
    await _grant(session, c)
    await _grant(session, c, scope_type="org", scope_id="o28")
    await _revoke(session, c)
    assert c.calls[-1] == ("remove", 7, "org-o28", "skill--demo", "ADMIN")
    await _revoke(session, c)  # 再撤一次不报错

    c.fail = GiteaNotFound(404, "repo gone")  # 仓库已被删：没东西可撤，照常销账
    await _revoke(session, c, scope_type="org", scope_id="o28")
    assert await skill_scopes.list_for(session, 1) == []

    await _grant(session, _teams())
    gone = _Client({})  # Gitea 里没有这个团队了：不调 Gitea，照常销账
    await _revoke(session, gone)
    assert gone.calls == [] and await skill_scopes.list_for(session, 1) == []


async def test_rejections_touch_neither_gitea_nor_the_table(session):
    c = _teams()
    bad = [
        ({"repo": _repo("alice")}, {}),  # 个人名下的不能分享（迁入公司是另一个 PR）
        ({"repo": _repo("pool-p1")}, {}),  # 精选不是这条路
        ({"repo": _repo(name="not-a-skill")}, {}),
        ({}, {"scope_type": "user", "scope_id": "u2"}),  # 点对点停止扩展
        ({}, {"scope_type": "org", "scope_id": "o15"}),  # 别的公司
        ({}, {"scope_id": "00000000-dead-beef-0000-000000000000"}),  # 别家 / 还没同步的 Team
        ({}, {"scope_id": "3f2a9c1e7b44"}),  # 不是完整 uuid：能对上团队名也不收
        ({}, {"scope_id": TEAM + "x"}),
        ({}, {"permission": "write"}),  # 待 bo 写团队
    ]
    for pos, kw in bad:
        with pytest.raises(ScopeError):
            await _grant(session, c, pos.get("repo"), **kw)
    assert c.calls == [] and await skill_scopes.list_for(session, 1) == []


async def test_failures_only_ever_leave_the_books_ahead_of_gitea(session, monkeypatch):
    c = _teams()
    c.fail = GiteaError(500, "boom")
    # 授权失败且撤也失败（Gitea 整个不可达）：无法确认有没有生效，账上那行留着
    with pytest.raises(GiteaError):
        await _grant(session, c)
    assert len(await skill_scopes.list_for(session, 1)) == 1
    c.fail = None
    await _revoke(session, c)

    # 授权失败（比如响应丢了），但撤成功：Gitea 确定没授着，才销账
    class AddFails(_Client):
        async def add_team_repo(self, *a, **kw):
            raise GiteaError(0, "timeout")

    af = AddFails(c.teams)
    with pytest.raises(GiteaError):
        await _grant(session, af)
    assert af.calls == [("remove", 7, "org-o28", "skill--demo", "ADMIN")]
    assert await skill_scopes.list_for(session, 1) == []

    # 授权时仓库 / 团队已经没了：不可能授着权，销账
    nf = _teams()
    nf.fail = GiteaNotFound(404, "gone")
    with pytest.raises(GiteaNotFound):
        await _grant(session, nf)
    assert await skill_scopes.list_for(session, 1) == []

    await _grant(session, c)
    c.calls.clear()
    c.fail = GiteaError(500, "boom")
    with pytest.raises(GiteaError):  # 重复分享时 Gitea 失败：原来那行是以前记的，不能删
        await _grant(session, c)
    with pytest.raises(GiteaError):  # 撤回时 Gitea 失败：账还在，用户能看到并重试
        await _revoke(session, c)
    assert len(await skill_scopes.list_for(session, 1)) == 1

    # 记账失败：还没碰过 Gitea
    async def _boom():
        raise RuntimeError("db down")

    c2 = _teams()
    c2.now_id["skill--demo"] = 2
    monkeypatch.setattr(session, "commit", _boom)
    with pytest.raises(RuntimeError):
        await _grant(session, c2, _repo(rid=2))
    assert c2.calls == []


async def test_concurrent_grant_hitting_the_unique_constraint_is_a_success(session, monkeypatch):
    c = _teams()
    rolled: list[int] = []

    async def _dup():
        raise IntegrityError("insert", {}, Exception("unique"))

    async def _rollback():
        rolled.append(1)

    monkeypatch.setattr(session, "commit", _dup)
    monkeypatch.setattr(session, "rollback", _rollback)
    await _grant(session, c)
    assert rolled == [1] and c.calls == [("add", 7, "org-o28", "skill--demo", "ADMIN")]


async def test_forget_repo_spares_a_same_name_recreation(session):
    c = _teams()
    await _grant(session, c)
    await _grant(session, c, scope_type="org", scope_id="o28")
    c.now_id["skill--demo"] = 2
    await _grant(session, c, _repo(rid=2))  # 同名重建的新仓库，已经分享出去
    await skill_scopes.forget_repo(session, 1)
    assert await skill_scopes.list_for(session, 1) == []
    assert len(await skill_scopes.list_for(session, 2)) == 1


async def test_find_team_id_pages_through_fuzzy_search_and_never_guesses_absence():
    pages: dict[int, list] = {
        1: [{"id": i, "name": f"all-hands-{i}"} for i in range(50)],
        2: [{"id": 3, "name": "t-3f2a9c1e7b44x"}, {"id": 7, "name": "ALL"}],
    }
    seen: list[tuple] = []

    async def _request(self, method, path, *, token, params=None, **kw):
        seen.append((method, path, params["q"], params["page"]))
        return {"ok": True, "data": pages.get(params["page"], [])}

    c = GiteaClient.__new__(GiteaClient)
    c._request = _request.__get__(c)
    assert await c.find_team_id("org-o28", "all", token="ADMIN") == 7  # 精确命中在第 2 页
    assert seen == [("GET", "/orgs/org-o28/teams/search", "all", 1), ("GET", "/orgs/org-o28/teams/search", "all", 2)]
    assert await c.find_team_id("org-o28", "t-3f2a9c1e7b44", token="ADMIN") is None  # 翻完了，确实没有

    pages.clear()
    pages.update({p: [{"id": p, "name": f"all-{p}"}] * 50 for p in range(1, 60)})
    with pytest.raises(GiteaError):  # 翻到上限还没翻完：报错，不当成"没有"
        await c.find_team_id("org-o28", "all", token="ADMIN")


async def test_overlapping_revoke_and_regrant_never_leave_an_unrecorded_grant():
    # 两个请求各用各的数据库会话，同一个库
    from sqlalchemy.pool import StaticPool

    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)  # 内存库要共用一条连接
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[SkillScope.__table__])

    in_gitea: set[int] = set()
    revoke_in_gitea = asyncio.Event()
    let_revoke_finish = asyncio.Event()

    class Slow(_Client):
        async def add_team_repo(self, team_id, org, repo, *, token):
            in_gitea.add(team_id)

        async def remove_team_repo(self, team_id, org, repo, *, token):
            in_gitea.discard(team_id)
            revoke_in_gitea.set()
            await let_revoke_finish.wait()  # 撤回卡在"Gitea 已撤、还没销账"

    c = Slow({"t-3f2a9c1e7b44": 7})
    async with AsyncSession(engine, expire_on_commit=False) as s1, AsyncSession(engine, expire_on_commit=False) as s2:
        await _grant(s1, c)
        revoking = asyncio.create_task(_revoke(s1, c))
        await revoke_in_gitea.wait()
        granting = asyncio.create_task(_grant(s2, c))  # 重复授权此时进来
        await asyncio.sleep(0.05)
        assert not granting.done()  # 被挡在撤回后面，没有插队
        let_revoke_finish.set()
        await asyncio.gather(revoking, granting)
        rows = await skill_scopes.list_for(s2, 1)
    await engine.dispose()
    # 谁后做谁算数：授权在后，所以 Gitea 授着、账上也有
    assert in_gitea == {7} and len(rows) == 1
    assert skill_scopes._locks == {}  # 锁用完即清


async def test_stale_repo_handle_touches_nothing_in_gitea(session):
    c = _teams()
    await _grant(session, c)  # 原仓库 id=1 已分享
    c.now_id["skill--demo"] = 2  # 之后被删了同名重建，并且替身也分享给了同一个 Team
    await _grant(session, c, _repo(rid=2))
    c.calls.clear()

    with pytest.raises(ScopeError):  # 拿着过期的仓库去授权
        await _grant(session, c, _repo(rid=1))
    with pytest.raises(ScopeError):
        await _grant(session, c, _repo(rid=3))
    await _revoke(session, c, _repo(rid=1))  # 拿着过期的仓库去撤回：只销自己的账
    assert c.calls == []  # 替身的授权一下都没被碰
    assert await skill_scopes.list_for(session, 1) == []
    assert len(await skill_scopes.list_for(session, 2)) == 1

    c.now_id["skill--demo"] = None  # 仓库已经没了
    with pytest.raises(ScopeError):
        await _grant(session, c, _repo(rid=4))
    assert c.calls == [] and await skill_scopes.list_for(session, 4) == []


class _SwapsMidway(_Client):
    """第一次核对时还是原仓库，之后名字被 id=2 顶替。ids 给出每次核对看到的仓库 id。"""

    def __init__(self, teams, ids=(1, 2)):
        super().__init__(teams)
        self.ids = list(ids)
        self.checks = 0

    async def get_repo(self, org, name, *, token):
        rid = self.ids[min(self.checks, len(self.ids) - 1)]
        self.checks += 1
        return SimpleNamespace(id=rid, owner_login=org, name=name)


async def test_replacement_midway_leaves_gitea_matching_the_replacements_books(session):
    add, remove = ("add", 7, "org-o28", "skill--demo", "ADMIN"), ("remove", 7, "org-o28", "skill--demo", "ADMIN")

    # 替身账上没有这个范围：落在它身上的授权撤掉
    c = _SwapsMidway({"t-3f2a9c1e7b44": 7})
    with pytest.raises(ScopeError):
        await _grant(session, c)
    assert c.calls == [add, remove] and await skill_scopes.list_for(session, 1) == []

    # 替身账上有：授权保留；撤回误伤了它就补回去
    ok = _teams()
    ok.now_id["skill--demo"] = 2
    await _grant(session, ok, _repo(rid=2))
    c = _SwapsMidway({"t-3f2a9c1e7b44": 7})
    with pytest.raises(ScopeError):
        await _grant(session, c)
    assert c.calls == [add, add]
    c = _SwapsMidway({"t-3f2a9c1e7b44": 7})
    await _revoke(session, c)
    assert c.calls == [remove, add]
    assert await skill_scopes.list_for(session, 1) == [] and len(await skill_scopes.list_for(session, 2)) == 1


async def test_alignment_retries_when_the_name_is_replaced_again(session):
    add, remove = ("add", 7, "org-o28", "skill--demo", "ADMIN"), ("remove", 7, "org-o28", "skill--demo", "ADMIN")
    ok = _teams()
    ok.now_id["skill--demo"] = 3
    await _grant(session, ok, _repo(rid=3))  # 只有 id=3 账上有这个范围

    # 核对顺序：开头=1 → 授权后=2（被顶替）→ 对齐时对照=2（账上没有→撤）→ 撤完=3（又换了）
    # → 重来对照=3（账上有→授）→ 授完=3（稳定）
    c = _SwapsMidway({"t-3f2a9c1e7b44": 7}, ids=(1, 2, 2, 3, 3, 3))
    with pytest.raises(ScopeError):
        await _grant(session, c)
    assert c.calls == [add, remove, add]

    # 一直在换：放弃并报错，不假装成功
    c = _SwapsMidway({"t-3f2a9c1e7b44": 7}, ids=(1, *range(10, 40)))
    with pytest.raises(GiteaError):
        await _grant(session, c)


# ---- 可写（bo 写团队 t-<id>-rw / all-rw）----

def _rw():
    return _Client({"t-3f2a9c1e7b44": 7, "t-3f2a9c1e7b44-rw": 17, "all": 9, "all-rw": 19})


async def test_write_grant_adds_both_teams_and_downgrade_removes_only_the_write_team(session):
    c = _rw()
    assert await skill_scopes.grant(
        session, c, "ADMIN", _repo(), scope_type="team", scope_id=TEAM, permission="write", granted_by="u1"
    ) is None
    assert c.calls == [("add", 7, "org-o28", "skill--demo", "ADMIN"), ("add", 17, "org-o28", "skill--demo", "ADMIN")]
    assert [r.permission for r in await skill_scopes.list_for(session, 1)] == ["write"]

    c.calls.clear()
    before = await skill_scopes.grant(
        session, c, "ADMIN", _repo(), scope_type="team", scope_id=TEAM, permission="read", granted_by="u1"
    )
    assert before == "write"
    # 降级：先撤写团队，读不断
    assert c.calls[0] == ("remove", 17, "org-o28", "skill--demo", "ADMIN")
    assert ("remove", 7, "org-o28", "skill--demo", "ADMIN") not in c.calls
    assert [r.permission for r in await skill_scopes.list_for(session, 1)] == ["read"]

    c.calls.clear()
    assert await skill_scopes.grant(
        session, c, "ADMIN", _repo(), scope_type="team", scope_id=TEAM, permission="write", granted_by="u1"
    ) == "read"
    assert ("add", 17, "org-o28", "skill--demo", "ADMIN") in c.calls
    assert [r.permission for r in await skill_scopes.list_for(session, 1)] == ["write"]


async def test_company_read_plus_team_write_is_a_legal_combination(session):
    c = _rw()
    await _grant(session, c, scope_type="org", scope_id="o28")
    await _grant(session, c, permission="write")
    rows = await skill_scopes.list_for(session, 1)
    assert [(r.scope_type, r.permission) for r in rows] == [("org", "read"), ("team", "write")]
    assert ("add", 19, "org-o28", "skill--demo", "ADMIN") not in c.calls  # 全公司没给写


async def test_revoke_of_a_write_scope_removes_the_write_team_first(session):
    c = _rw()
    await _grant(session, c, permission="write")
    c.calls.clear()
    await _revoke(session, c)
    assert [x[:2] for x in c.calls] == [("remove", 17), ("remove", 7)]
    assert await skill_scopes.list_for(session, 1) == []


async def test_write_needs_the_bo_write_team(session):
    c = _teams()  # 老 bo：没有 -rw 团队
    with pytest.raises(ScopeError, match="可写"):
        await _grant(session, c, permission="write")
    assert c.calls == [] and await skill_scopes.list_for(session, 1) == []
    await _grant(session, c)  # 可读照常
    with pytest.raises(ScopeError, match="可写"):  # 已有的可读行升级也拦住，档位不变
        await _grant(session, c, permission="write")
    assert [r.permission for r in await skill_scopes.list_for(session, 1)] == ["read"]


async def test_failed_upgrade_reverts_the_books_only_when_gitea_is_known_clean(session):
    c = _rw()
    await _grant(session, c)

    class WriteAddFails(_Client):
        async def add_team_repo(self, team_id, org, repo, *, token):
            if team_id == 17:
                raise GiteaError(0, "timeout")
            self.calls.append(("add", team_id, org, repo, token))

    wf = WriteAddFails(c.teams)
    with pytest.raises(GiteaError):
        await _grant(session, wf, permission="write")
    assert ("remove", 17, "org-o28", "skill--demo", "ADMIN") in wf.calls
    assert [r.permission for r in await skill_scopes.list_for(session, 1)] == ["read"]

    class AllFail(_Client):
        async def add_team_repo(self, team_id, org, repo, *, token):
            if team_id == 17:
                raise GiteaError(0, "timeout")

        async def remove_team_repo(self, *a, **kw):
            raise GiteaError(500, "down")

    with pytest.raises(GiteaError):  # 撤也撤不掉：账上保留可写（只比 Gitea 高）
        await _grant(session, AllFail(c.teams), permission="write")
    assert [r.permission for r in await skill_scopes.list_for(session, 1)] == ["write"]


async def test_failed_new_write_grant_undoes_both_teams_before_dropping_the_row(session):
    class WriteAddFails(_Client):
        async def add_team_repo(self, team_id, org, repo, *, token):
            self.calls.append(("add", team_id, org, repo, token))
            if team_id == 17:
                raise GiteaError(0, "timeout")

    c = WriteAddFails(_rw().teams)
    with pytest.raises(GiteaError):
        await _grant(session, c, permission="write")
    removed = [x[1] for x in c.calls if x[0] == "remove"]
    assert removed == [17, 7]
    assert await skill_scopes.list_for(session, 1) == []


async def test_downgrade_keeps_write_in_the_books_when_the_write_team_cannot_be_cleared(session):
    c = _rw()
    await _grant(session, c, permission="write")
    c.fail = GiteaError(500, "down")
    with pytest.raises(GiteaError):
        await _grant(session, c, permission="read")
    assert [r.permission for r in await skill_scopes.list_for(session, 1)] == ["write"]


async def test_replacement_is_aligned_with_its_own_write_level(session):
    c = _rw()
    c.now_id["skill--demo"] = 2
    await _grant(session, c, _repo(rid=2))  # 替身自己账上只有可读
    c.now_id["skill--demo"] = 1

    class Swap(_Client):
        async def add_team_repo(self, team_id, org, repo, *, token):
            self.calls.append(("add", team_id, org, repo, token))
            if team_id == 17:
                self.now_id["skill--demo"] = 2  # 授完写团队那一刻，名字下换成了替身

    s = Swap(c.teams)
    with pytest.raises(ScopeError):
        await _grant(session, s, permission="write")
    # 替身只有可读：写团队要撤掉，读团队保留
    assert s.calls[-1][:2] == ("remove", 17)
    assert await skill_scopes.list_for(session, 1) == []


async def test_failed_write_grant_realigns_a_replacement_it_touched(session):
    c = _rw()
    c.now_id["skill--demo"] = 2
    await _grant(session, c, _repo(rid=2), permission="write")  # 替身自己是可写
    c.now_id["skill--demo"] = 1
    c.calls.clear()

    class SwapThenFail(_Client):
        async def add_team_repo(self, team_id, org, repo, *, token):
            self.calls.append(("add", team_id, org, repo, token))
            if team_id == 17 and self.now_id.get("skill--demo", 1) == 1:
                self.now_id["skill--demo"] = 2  # 加写团队时名字下换成了替身，这一下还失败了
                raise GiteaError(0, "timeout")

    s = SwapThenFail(c.teams)
    with pytest.raises(GiteaError):
        await _grant(session, s, permission="write")
    # 补救撤掉了替身的两个团队，随后按替身的账（可写）重新授上
    assert [x[:2] for x in s.calls[-2:]] == [("add", 7), ("add", 17)]
    assert await skill_scopes.list_for(session, 1) == []
    assert [r.permission for r in await skill_scopes.list_for(session, 2)] == ["write"]

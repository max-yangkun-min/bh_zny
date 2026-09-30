"""渠道精选库从平台精选灌一次（设计稿 §7）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from blade_hub import database, featured_seed
from blade_hub.gitea.errors import GiteaError, GiteaNotFound
from blade_hub.skill_acl_models import PoolFeaturedSeed, PoolFeaturedSeedItem


@pytest.fixture(autouse=True)
async def _db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[PoolFeaturedSeed.__table__, PoolFeaturedSeedItem.__table__])
    monkeypatch.setattr(
        database, "async_session_factory", async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    )
    featured_seed._done.clear()
    featured_seed._running.clear()
    featured_seed._retry_after.clear()
    yield
    await engine.dispose()


_ids = iter(range(1, 10**6))
_src_id: dict[str, int] = {}  # 平台精选里每个名字对应的仓库 id


def _repo(name, **kw):
    """默认是平台精选里的一个 skill。fork=True 时是它的副本（parent 指回它），from_other 表示从别处 fork 来的。"""
    fork = kw.get("fork", False)
    parent = None
    if fork:
        parent = SimpleNamespace(id=-1 if kw.get("from_other") else _src_id.setdefault(name, next(_ids)))
    rid = next(_ids) if fork else _src_id.setdefault(name, next(_ids))
    return SimpleNamespace(id=rid, name=name, website=kw.get("website", "对海作战"),
                           description=kw.get("description", "展示名\n简介"),
                           topics=kw.get("topics", ["preset"]), fork=fork, parent=parent)


class _Gitea:
    def __init__(self, orgs: dict[str, list]):
        self.orgs = orgs
        self.calls: list[tuple] = []
        self.fail_fork: set[str] = set()
        self.fail_meta: set[str] = set()
        self.fail_topics: set[str] = set()
        self.missing_orgs: set[str] = set()
        self.ready_after = 0  # fork 之后第几次查询才查得到

    async def list_repos_in_org(self, org, *, token, page, limit):
        assert token == "ADMIN"
        if org in self.missing_orgs:
            raise GiteaNotFound(404, "no such org")
        return self.orgs.get(org, [])[(page - 1) * limit : page * limit]

    async def fork_repo(self, owner, name, *, token, organization):
        if name in self.fail_fork:
            raise GiteaError(500, "boom")
        self.calls.append(("fork", owner, name, organization))
        # 真的 fork 出来是光秃秃的：分类、topics 都没有
        self._pending = (organization, _repo(name, website="", topics=[], description="", fork=True), self.ready_after)

    async def get_repo(self, org, name, *, token):
        o, repo, left = self._pending
        if left > 0:
            self._pending = (o, repo, left - 1)
            return None
        if repo not in self.orgs.setdefault(o, []):
            self.orgs[o].append(repo)
        return repo

    async def update_repo(self, org, name, *, token, website=None, description=None):
        if name in self.fail_meta:
            raise GiteaError(500, "boom")
        self.calls.append(("meta", name, website, description))
        for r in self.orgs.get(org, []):
            if r.name == name:
                r.website, r.description = website, description

    async def replace_repo_topics(self, org, name, topics, *, token):
        if name in self.fail_topics:
            raise GiteaError(500, "boom")
        self.calls.append(("topics", name, tuple(topics)))
        for r in self.orgs.get(org, []):
            if r.name == name:
                r.topics = list(topics)

    async def get_repo_topics(self, org, name, *, token):
        return ["has-tools"]


async def _nosleep(_):
    pass


async def _seed(g, sources=("BladeAI",)):
    copied, _complete = await featured_seed.ensure_pool_featured(g, "ADMIN", "pool-p1", sources, sleep=_nosleep)
    return copied


async def test_empty_pool_gets_everything_once_with_metadata():
    g = _Gitea({"BladeAI": [_repo("skill--a"), _repo("skill--b", topics=None), _repo("template--x")]})
    g.ready_after = 2
    assert await _seed(g) == 2
    assert [c for c in g.calls if c[0] == "fork"] == [
        ("fork", "BladeAI", "skill--a", "pool-p1"), ("fork", "BladeAI", "skill--b", "pool-p1"),
    ]  # 只复制 skill，模板不进精选
    assert ("meta", "skill--a", "对海作战", "展示名\n简介") in g.calls  # 分类、展示名不随 fork 过来，要补
    assert ("topics", "skill--a", ("preset",)) in g.calls  # 预装标记
    assert ("topics", "skill--b", ("has-tools",)) in g.calls  # 列表没带 topics 就回捞


async def test_seeded_pool_is_never_touched_again():
    g = _Gitea({"BladeAI": [_repo("skill--a"), _repo("skill--b")]})
    await _seed(g)
    g.orgs["pool-p1"].clear()  # 渠道管理员把精选删光了
    g.orgs["BladeAI"].append(_repo("skill--c"))  # 平台精选后来又加了
    g.calls.clear()
    assert await _seed(g) == 0
    featured_seed._done.clear()  # 进程重启：靠库里的标记
    assert await _seed(g) == 0
    assert g.calls == [] and g.orgs["pool-p1"] == []  # 删掉的不复活，新加的不自动同步


async def test_existing_names_are_kept_and_partial_failure_is_retried():
    g = _Gitea({
        "BladeAI": [_repo("skill--a"), _repo("skill--b"), _repo("skill--c")],
        "pool-p1": [_repo("Skill--A", website="渠道自己的")],  # 管理员先建了同名的
    })
    g.fail_fork = {"skill--b"}
    assert await _seed(g) == 1  # 只有 c 成功
    assert [c[2] for c in g.calls if c[0] == "fork"] == ["skill--c"]
    assert g.orgs["pool-p1"][0].website == "渠道自己的"  # 同名的不覆盖

    g.fail_fork.clear()
    g.calls.clear()
    assert await _seed(g) == 1  # 没留标记，下次把缺的 b 补上
    assert [c[2] for c in g.calls if c[0] == "fork"] == ["skill--b"]
    assert await _seed(g) == 0


async def test_half_finished_copies_get_their_metadata_on_the_next_run():
    # fork 成功但分类 / 标记没写上：下次不能因为"名字已存在"就跳过，否则它永远没有分类和预装标记
    g = _Gitea({"BladeAI": [_repo("skill--a")]})
    g.fail_meta = {"skill--a"}
    assert await _seed(g) == 0 and not featured_seed._done  # fork 出来了但没做成：不算数
    assert g.orgs["pool-p1"][0].website == ""

    g.fail_meta.clear()
    g.calls.clear()
    assert await _seed(g) == 1  # 没有新复制，补完了一个——同样要让预装重扫
    assert [c[0] for c in g.calls] == ["meta", "topics"]
    assert featured_seed._done == {"pool-p1"}

    # 分类写上了、topics 没写上：同样算没做完（否则预装标记永远丢了）
    async def seed4(g):
        return await featured_seed.ensure_pool_featured(g, "ADMIN", "pool-p4", ["BladeAI"], sleep=_nosleep)

    g3 = _Gitea({"BladeAI": [_repo("skill--a")]})
    g3.fail_topics = {"skill--a"}
    assert await seed4(g3) == (0, False)
    assert g3.orgs["pool-p4"][0].website == "对海作战" and g3.orgs["pool-p4"][0].topics == []
    g3.fail_topics.clear()
    assert await seed4(g3) == (1, True) and g3.orgs["pool-p4"][0].topics == ["preset"]

    # 只有展示名没写上（来源本身没有分类和 topics）：也算没做完
    g5 = _Gitea({"BladeAI": [_repo("skill--plain", website="", topics=[])]})
    g5.fail_meta = {"skill--plain"}
    assert await featured_seed.ensure_pool_featured(g5, "ADMIN", "pool-p6", ["BladeAI"], sleep=_nosleep) == (0, False)
    g5.fail_meta.clear()
    assert await featured_seed.ensure_pool_featured(g5, "ADMIN", "pool-p6", ["BladeAI"], sleep=_nosleep) == (1, True)
    assert g5.orgs["pool-p6"][0].description == "展示名\n简介"

    # 同名、但是从别处 fork 来的：不是我们灌的半成品，不碰
    g6 = _Gitea({"BladeAI": [_repo("skill--a")],
                 "pool-p7": [_repo("skill--a", website="", topics=[], description="", fork=True, from_other=True)]})
    assert await featured_seed.ensure_pool_featured(g6, "ADMIN", "pool-p7", ["BladeAI"], sleep=_nosleep) == (0, True)
    assert g6.calls == [] and g6.orgs["pool-p7"][0].website == ""

    # 管理员自己建的同名 skill（不是 fork）：哪怕没有分类和标记也不碰
    g4 = _Gitea({"BladeAI": [_repo("skill--a")], "pool-p5": [_repo("skill--a", website="", topics=[])]})
    assert await featured_seed.ensure_pool_featured(g4, "ADMIN", "pool-p5", ["BladeAI"], sleep=_nosleep) == (0, True)
    assert g4.calls == []

    # fork 迟迟不就绪同理（换一个渠道，上面那个已经留了标记）
    async def seed3(g):
        return await featured_seed.ensure_pool_featured(g, "ADMIN", "pool-p3", ["BladeAI"], sleep=_nosleep)

    g2 = _Gitea({"BladeAI": [_repo("skill--a")]})
    g2.ready_after = 10_000
    assert await seed3(g2) == (0, False)
    g2.orgs["pool-p3"] = [_repo("skill--a", website="", topics=[], description="", fork=True)]  # 后来就绪了
    g2.calls.clear()
    assert await seed3(g2) == (1, True) and [c[0] for c in g2.calls] == ["meta", "topics"]


async def test_empty_or_unreachable_source_leaves_no_marker():
    # 部署时的灌库还没跑完，平台精选是空的：这时留标记的话渠道精选就永远不灌了
    g = _Gitea({"BladeAI": []})
    assert await featured_seed.ensure_pool_featured(g, "ADMIN", "pool-p1", ["BladeAI"], sleep=_nosleep) == (0, False)
    g.orgs["BladeAI"].append(_repo("skill--a"))
    assert await _seed(g) == 1

    featured_seed._done.clear()
    g = _Gitea({"BladeAI": [_repo("skill--a")]})
    g.missing_orgs = {"Gone"}  # 一个来源读不了不影响另一个，但不算灌完
    assert await featured_seed.ensure_pool_featured(g, "ADMIN", "pool-p2", ["Gone", "BladeAI"], sleep=_nosleep) == (1, False)


async def test_more_than_one_page_of_sources():
    g = _Gitea({"BladeAI": [_repo(f"skill--{i:03d}") for i in range(120)]})
    assert await _seed(g) == 120


async def test_name_taken_midway_by_something_else_is_left_alone():
    g = _Gitea({"BladeAI": [_repo("skill--a")]})

    async def _taken(owner, name, *, token, organization):
        # 开始时渠道里还没有；fork 之前管理员抢先建了一个同名的
        g.orgs.setdefault(organization, []).append(_repo(name, website="管理员的", topics=[]))
        g._pending = (organization, g.orgs[organization][-1], 0)
        raise GiteaError(409, "already exists")

    g.fork_repo = _taken
    assert await featured_seed.ensure_pool_featured(g, "ADMIN", "pool-p1", ["BladeAI"], sleep=_nosleep) == (0, True)
    assert g.calls == [] and g.orgs["pool-p1"][0].website == "管理员的"


async def test_channels_do_not_queue_behind_each_other():
    import asyncio

    started, go = asyncio.Event(), asyncio.Event()
    g = _Gitea({"BladeAI": [_repo("skill--a")]})
    real = g.fork_repo

    async def _slow(owner, name, *, token, organization):
        if organization == "pool-slow":
            started.set()
            await go.wait()
        await real(owner, name, token=token, organization=organization)

    g.fork_repo = _slow
    slow = asyncio.create_task(featured_seed.ensure_pool_featured(g, "ADMIN", "pool-slow", ["BladeAI"], sleep=_nosleep))
    await started.wait()
    # 第一个渠道还卡着，第二个渠道照样灌完
    assert await asyncio.wait_for(
        featured_seed.ensure_pool_featured(g, "ADMIN", "pool-fast", ["BladeAI"], sleep=_nosleep), timeout=2
    ) == (1, True)
    go.set()
    assert await slow == (1, True)


async def test_fork_conflict_from_another_instance_is_not_a_failure():
    g = _Gitea({"BladeAI": [_repo("skill--a")]})
    real = g.fork_repo

    async def _conflict(owner, name, *, token, organization):
        await real(owner, name, token=token, organization=organization)  # 另一个实例刚 fork 好
        raise GiteaError(409, "already exists")

    g.fork_repo = _conflict
    assert await featured_seed.ensure_pool_featured(g, "ADMIN", "pool-p1", ["BladeAI"], sleep=_nosleep) == (1, True)


async def test_background_entry_skips_when_there_is_nothing_to_do(monkeypatch):
    import asyncio

    seeded: list[int] = []
    g = _Gitea({"BladeAI": [_repo("skill--a")]})
    featured_seed.seed_in_background(g, "", "pool-p1", ["BladeAI"])  # 没有 admin token
    featured_seed.seed_in_background(g, "ADMIN", "pool-p1", ["POOL-P1"])  # 来源就是自己
    assert not featured_seed._tasks

    monkeypatch.setattr(featured_seed.asyncio, "sleep", _nosleep)
    featured_seed.seed_in_background(g, "ADMIN", "pool-p1", ["BladeAI"], on_seeded=lambda: seeded.append(1))
    featured_seed.seed_in_background(g, "ADMIN", "pool-p1", ["BladeAI"], on_seeded=lambda: seeded.append(1))
    assert len(featured_seed._tasks) == 1  # 正在灌的不重复起
    await asyncio.gather(*featured_seed._tasks)
    assert seeded == [1] and [c[0] for c in g.calls][:1] == ["fork"]

    featured_seed.seed_in_background(g, "ADMIN", "pool-p1", ["BladeAI"], on_seeded=lambda: seeded.append(1))
    assert seeded == [1] and not featured_seed._tasks  # 已灌过：不再起任务


async def test_background_entry_backs_off_after_a_failure_but_still_reports_copies(monkeypatch):
    import asyncio

    seeded: list[int] = []
    g = _Gitea({"BladeAI": [_repo("skill--a"), _repo("skill--b")]})
    g.fail_fork = {"skill--b"}
    monkeypatch.setattr(featured_seed.asyncio, "sleep", _nosleep)
    featured_seed.seed_in_background(g, "ADMIN", "pool-p1", ["BladeAI"], on_seeded=lambda: seeded.append(1))
    await asyncio.gather(*featured_seed._tasks)
    assert seeded == [1]  # 复制了 a：预装该重扫了，哪怕没灌完
    g.calls.clear()
    featured_seed.seed_in_background(g, "ADMIN", "pool-p1", ["BladeAI"])
    assert not featured_seed._tasks and g.calls == []  # 冷却期内不再去撞

    monkeypatch.setattr(featured_seed.time, "monotonic", lambda: 10**9)
    g.fail_fork.clear()
    featured_seed.seed_in_background(g, "ADMIN", "pool-p1", ["BladeAI"])
    await asyncio.gather(*featured_seed._tasks)
    assert featured_seed._done == {"pool-p1"}


async def test_a_curators_own_fork_of_the_same_source_is_not_rewritten():
    # 渠道管理员自己从平台精选 fork 的，故意去掉了预装标记、改了简介：不是我们灌到一半的，不碰
    own = _repo("skill--a", fork=True, topics=[], description="渠道管理员改过的")
    g = _Gitea({"BladeAI": [_repo("skill--a"), _repo("skill--b")], "pool-p1": [own]})
    g.fail_fork = {"skill--b"}  # 别的没灌完，所以会重试
    assert await _seed(g) == 0 and await _seed(g) == 0
    assert not [c for c in g.calls if c[0] in ("meta", "topics")]
    assert own.description == "渠道管理员改过的" and own.topics == []


async def test_pending_state_survives_a_restart_without_a_token():
    assert await featured_seed.is_pending("pool-p1")
    await _seed(_Gitea({"BladeAI": [_repo("skill--a")]}))
    featured_seed._done.clear()  # 进程重启；没配 admin token 时后台任务不跑，得自己查库
    assert not await featured_seed.is_pending("Pool-P1")


async def test_same_name_in_a_later_source_does_not_drop_the_unfinished_marker():
    # 两个来源里有同名 skill，前一个 fork 出来了但元数据没写上：后一个不能把"没做完"的记号删掉
    first, second = _repo("skill--a"), SimpleNamespace(
        id=next(_ids), name="Skill--A", website="", description="", topics=[], fork=False, parent=None)
    g = _Gitea({"BladeAI": [first], "Other": [second]})
    g.fail_meta = {"skill--a"}
    assert await _seed(g, ("BladeAI", "Other")) == 0
    assert [c for c in g.calls if c[0] == "fork"] == [("fork", "BladeAI", "skill--a", "pool-p1")]
    g.fail_meta.clear()
    assert await _seed(g, ("BladeAI", "Other")) == 1 and g.orgs["pool-p1"][0].topics == ["preset"]


async def test_unfinished_copy_whose_source_is_gone_does_not_linger(caplog):
    g = _Gitea({"BladeAI": [_repo("skill--a"), _repo("skill--b")]})
    g.fail_meta = {"skill--a"}
    assert await _seed(g) == 1
    g.orgs["BladeAI"].pop(0)  # 来源这期间被删了：没有东西可以照着补
    assert await featured_seed.ensure_pool_featured(g, "ADMIN", "pool-p1", ["BladeAI"], sleep=_nosleep) == (0, True)
    assert await featured_seed._unfinished("pool-p1") == set()
    assert "skill--a" in caplog.text  # 留给渠道管理员手工补，日志里说得清是哪个


async def test_completion_by_another_worker_still_triggers_a_rescan(monkeypatch):
    import asyncio

    await _seed(_Gitea({"BladeAI": [_repo("skill--a")]}))  # 别的实例灌完了，库里有标记
    featured_seed._done.clear()
    seeded: list[int] = []
    g = _Gitea({"BladeAI": [_repo("skill--a")]})
    featured_seed.seed_in_background(g, "ADMIN", "pool-p1", ["BladeAI"], on_seeded=lambda: seeded.append(1))
    await asyncio.gather(*featured_seed._tasks)
    assert seeded == [1] and g.calls == []  # 自己什么都没复制，但这边上次扫的时候可能还是空的

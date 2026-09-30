"""把平台精选（presets.yaml 声明的 org）灌进渠道精选库（bo 投影的 ``pool-<渠道>`` org）。

新令牌的用户只看本渠道的精选。渠道 org 是 bo 在用户登录时才投影出来的，刚出来时是空的，
而部署时预置的 skill 都在平台精选 org 里——不灌的话，升级后「精选」页签是空的。

每个渠道 org 只灌一次（成功后在 pool_featured_seeds 留标记）：之后渠道管理员删掉的精选
不会复活，平台精选后来的改动也不会自动同步过来（收录 = 复制，见设计稿 §7）。
中途失败不留标记，过一会儿有人登录时把缺的补上。
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterable

from sqlalchemy.exc import IntegrityError

from . import database
from .gitea import service as gitea_service
from .gitea.client import GiteaClient
from .gitea.errors import GiteaError
from sqlmodel import select

from .skill_acl_models import PoolFeaturedSeed, PoolFeaturedSeedItem

logger = logging.getLogger(__name__)

_locks: dict[str, asyncio.Lock] = {}  # 按渠道各一把：渠道之间互不相干，不该互相排队
_done: set[str] = set()  # 本进程已确认灌过的渠道 org（省掉每次登录查一次库）
_running: set[str] = set()  # 正在灌的，别重复起任务
_retry_after: dict[str, float] = {}  # 上次没灌完的：过了这个时刻才再试
_tasks: set[asyncio.Task] = set()  # 持有引用，别让后台任务被回收
_warned_no_token = False
_FORK_READY_TRIES = 30
_RETRY_COOLDOWN = 600.0


def seed_in_background(
    client: GiteaClient,
    admin_token: str,
    pool_org: str,
    source_orgs: Iterable[str],
    on_seeded: Callable[[], None] | None = None,
) -> None:
    """登录路径上调：要灌就放到后台去，别让第一个登录的人等几十秒。

    on_seeded 在做成了东西（新复制或补完，哪怕没灌完）或确认已经灌完之后调一次，让预装尽快重扫。
    """
    global _warned_no_token
    key = pool_org.lower()
    if key in _done or key in _running or time.monotonic() < _retry_after.get(key, 0.0):
        return
    if not admin_token:
        if not _warned_no_token:
            _warned_no_token = True
            logger.warning("bh 未配 admin token，无法把平台精选灌进渠道精选库 %s，「精选」会是空的", pool_org)
        return
    sources = [o for o in source_orgs if o.lower() != key]
    if not sources:
        return

    async def _run() -> None:
        copied, complete = 0, False
        try:
            copied, complete = await ensure_pool_featured(client, admin_token, pool_org, sources)
            if not complete:
                _retry_after[key] = time.monotonic() + _RETRY_COOLDOWN
        except Exception:  # noqa: BLE001
            _retry_after[key] = time.monotonic() + _RETRY_COOLDOWN
            logger.exception("灌渠道精选失败 %s（稍后有人登录时再试）", pool_org)
        finally:
            _running.discard(key)
            # 灌完了但不是自己灌的（别的实例先做完）也要重扫：这边上一次扫的时候可能还是空的
            if (copied or complete) and on_seeded:
                on_seeded()

    _running.add(key)
    task = asyncio.ensure_future(_run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _all_repos(client: GiteaClient, token: str, org: str) -> list:
    out, page = [], 1
    while True:
        batch = await client.list_repos_in_org(org, token=token, page=page, limit=50)
        out += batch
        if len(batch) < 50:
            return out
        page += 1


async def _is_seeded(key: str) -> bool:
    async with database.async_session_factory() as session:
        return await session.get(PoolFeaturedSeed, key) is not None


async def _mark_seeded(key: str, copied: int) -> None:
    async with database.async_session_factory() as session:
        session.add(PoolFeaturedSeed(pool_org=key, copied=copied))
        try:
            await session.commit()
        except IntegrityError:  # 另一个实例先记上了
            await session.rollback()


async def _unfinished(key: str) -> set[str]:
    async with database.async_session_factory() as session:
        rows = await session.exec(select(PoolFeaturedSeedItem.repo_name).where(PoolFeaturedSeedItem.pool_org == key))
        return set(rows.all())


async def _begin(key: str, name: str) -> None:
    async with database.async_session_factory() as session:
        if await session.get(PoolFeaturedSeedItem, (key, name)) is None:
            session.add(PoolFeaturedSeedItem(pool_org=key, repo_name=name))
            try:
                await session.commit()
            except IntegrityError:  # 另一个实例先记上了
                await session.rollback()


async def _finish(key: str, name: str) -> None:
    async with database.async_session_factory() as session:
        row = await session.get(PoolFeaturedSeedItem, (key, name))
        if row is not None:
            await session.delete(row)
            await session.commit()


async def ensure_pool_featured(
    client: GiteaClient,
    admin_token: str,
    pool_org: str,
    source_orgs: Iterable[str],
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> tuple[int, bool]:
    """渠道精选库没灌过就灌。返回 (这次做成了几个——新复制的加补完的, 是否已经灌完)。

    数据库会话只在查标记、写标记时各开一下：中间是几十次 Gitea 调用，不能一直占着连接。
    """
    key = pool_org.lower()
    async with _locks.setdefault(key, asyncio.Lock()):
        if key in _done:
            return 0, True
        if await _is_seeded(key):
            _done.add(key)
            return 0, True

        # 渠道里的名字全都算占用（Gitea 的仓库名不分大小写，也不管是不是 skill）
        dest = {r.name.lower(): r for r in await _all_repos(client, admin_token, pool_org)}
        unfinished = await _unfinished(key)  # 上次 fork 了、但展示名 / 分类 / 标记没写全的
        started: set[str] = set()
        copied = failed = seen_sources = 0
        for src in source_orgs:
            try:
                repos = await _all_repos(client, admin_token, src)
            except GiteaError:
                failed += 1
                logger.warning("读平台精选 %s 失败", src, exc_info=True)
                continue
            for repo in repos:
                if not gitea_service.is_skill_repo(repo.name):
                    continue  # 只灌 skill；模板等其它资源不进精选
                seen_sources += 1
                name = repo.name.lower()
                if name in started:
                    continue  # 前一个来源里有同名的、这一轮已经动过（哪怕没做完）：名字归它
                existing = dest.get(name)
                try:
                    if existing is None:
                        started.add(name)
                        await _begin(key, name)  # fork 之前先记上：之后不管断在哪，下次都认得它
                        if not await _fork(client, admin_token, src, repo, pool_org, sleep):
                            if name not in unfinished:  # 以前留下的记号不是这次记的，不归这里删
                                await _finish(key, name)
                            continue  # 名字刚被别的仓库占了（不是这个来源的副本）：不碰它
                    else:
                        if name not in unfinished or not getattr(existing, "fork", False):
                            continue  # 渠道里已有同名的成品（管理员自己建的，或上次灌好的），不覆盖
                        if getattr(existing, "parent", None) is None:
                            # 列表里的 fork 不一定带 parent：单独取一次，才知道它是不是从这个来源来的
                            existing = await client.get_repo(pool_org, existing.name, token=admin_token) or existing
                        parent = getattr(existing, "parent", None)
                        if parent is None or parent.id != repo.id:
                            continue
                    topics = repo.topics
                    if topics is None:
                        topics = await client.get_repo_topics(src, repo.name, token=admin_token)
                    await _copy_metadata(client, admin_token, repo, pool_org, list(topics))
                    await _finish(key, name)
                    # 新复制的和补完的都算：补上预装标记之后它才装得上，同样要让预装重扫
                    copied += 1
                except GiteaError:
                    failed += 1
                    logger.exception("复制精选失败 %s/%s → %s", src, repo.name, pool_org)
                    continue
                dest[repo.name.lower()] = repo

        if failed:
            logger.warning("渠道精选 %s：复制 %d 个，失败 %d 处，稍后补", pool_org, copied, failed)
            return copied, False
        if not seen_sources:
            # 平台精选此刻是空的（部署时的灌库还没跑完）：不留标记，否则就永远不灌了
            logger.info("平台精选还是空的，渠道精选 %s 稍后再灌", pool_org)
            return 0, False
        # 记号还留着的：来源这期间被删 / 改名 / 重建了，没有东西可以照着补。副本留给渠道管理员
        # 自己处理，记号清掉——留着也永远补不上，还会在库里一直挂着。
        for name in await _unfinished(key):
            logger.warning("渠道精选 %s/%s 灌到一半，来源已不在，分类和标记需要渠道管理员手工补", pool_org, name)
            await _finish(key, name)
        await _mark_seeded(key, copied)
        _done.add(key)
        logger.info("渠道精选 %s 已从平台精选灌入 %d 个", pool_org, copied)
        return copied, True


async def is_pending(pool_org: str) -> bool:
    """这个渠道的精选库还没确认灌完。

    只看灌没灌完，不看本进程此刻灌不灌得了：现在没配 admin token、以后配上了（或有人手工
    灌了），副本照样会进来，老用户的切换不能在那之前就算完成。
    进程重启后 _done 是空的，以库里的标记为准——没配 token 时后台任务不会跑，没人替它补。
    """
    key = pool_org.lower()
    if key in _done:
        return False
    try:
        if await _is_seeded(key):
            _done.add(key)
            return False
    except Exception:  # noqa: BLE001
        logger.warning("查渠道精选标记失败 %s，这一轮按没灌完算", pool_org, exc_info=True)
    return True


async def _fork(client: GiteaClient, token: str, src: str, repo, pool_org: str, sleep) -> bool:
    """fork 并等它就绪。返回渠道里这个名字下的是不是**这个来源的副本**。

    不是（开始时还没有、fork 之前被管理员或别处抢先建了同名的）就返回 False，调用方不写它的
    元数据——"已有同名的不覆盖"对中途冒出来的也成立。
    """
    try:
        await client.fork_repo(src, repo.name, token=token, organization=pool_org)
    except GiteaError as exc:
        if exc.status_code != 409:  # 409 = 已经有了
            raise
    for _ in range(_FORK_READY_TRIES):  # fork 是异步的，等仓库就绪再写元数据
        got = await client.get_repo(pool_org, repo.name, token=token)
        if got is not None:
            parent = getattr(got, "parent", None)
            return bool(getattr(got, "fork", False)) and parent is not None and parent.id == repo.id
        await sleep(1)
    raise GiteaError(0, f"fork {pool_org}/{repo.name} 迟迟没有就绪")


async def _copy_metadata(client: GiteaClient, token: str, repo, pool_org: str, topics: list[str]) -> None:
    # 分类（website）、展示名与简介（description）、预装等标记（topics）都不随 fork 过来
    await client.update_repo(
        pool_org, repo.name, token=token, website=repo.website or "", description=repo.description or ""
    )
    await client.replace_repo_topics(pool_org, repo.name, topics, token=token)

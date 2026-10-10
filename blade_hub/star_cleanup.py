"""清读不到的 star（设计稿 §10「可加一个定时任务把不可读的 star 清掉，让计数好看」）。

安装 = star。人离开公司、分享被撤、Team 解散之后，他对那个仓库的 star 还在：/api/me/skills 会逐个复核
可读、不列出来，但仓库的安装数还算着他。这里定期把「star 了但已经读不到」的清掉。

- 只看 skill 仓库（``skill--`` 开头）；归档区 / 送副本中转区里的不碰（归档的恢复后安装要回来）。
- 每轮最多看 ``star_cleanup_batch`` 个仓库，下一轮接着往后，看完一遍从头再来；每次调 Gitea 之间歇
  ``star_cleanup_delay`` 秒。
- 判可读用 admin token 问 Gitea 这个人在仓库上的有效权限（含团队），``none`` 才清；
  问不准（报错）一律不动。清 star 用 admin token 的 Sudo 以他本人身份取消。
- 默认关（``star_cleanup_interval=0``）。失败只记日志，不影响别的。
"""

from __future__ import annotations

import asyncio
import logging

from .config import settings
from .gitea import service as gitea_service
from .gitea.errors import GiteaError

logger = logging.getLogger(__name__)

_SKIP_ORGS = {"bh-archive", "bh-departure-staging"}
_cursor = {"offset": 0}  # ponytail: 进程内游标（看到第几个仓库），重启从头扫；多实例各扫各的，动作幂等
_PAGE = 50


async def _pause() -> None:
    if settings.star_cleanup_delay > 0:
        await asyncio.sleep(settings.star_cleanup_delay)


async def cleanup_once(client, token: str) -> int:
    """看至多 star_cleanup_batch 个仓库，清掉读不到的 star。返回清了几个。

    游标记的是「看到第几个仓库」，不是页号：一页没看完（批次到了上限）下一轮从这一页的中间接着看。"""
    removed = 0
    budget = max(1, settings.star_cleanup_batch)
    while budget > 0:
        offset = _cursor["offset"]
        repos = await client.search_repos(token=token, page=offset // _PAGE + 1, limit=_PAGE)
        await _pause()
        todo = repos[offset % _PAGE:][:budget]
        if not todo:
            _cursor["offset"] = 0  # 扫完一遍，下一轮从头
            return removed
        for repo in todo:
            _cursor["offset"] += 1
            budget -= 1
            if repo.owner_login.casefold() in _SKIP_ORGS or not gitea_service.is_skill_repo(repo.name):
                continue
            if repo.stars_count <= 0:
                continue
            removed += await _clean_repo(client, token, repo)
        if len(repos) < _PAGE and offset % _PAGE + len(todo) >= len(repos):
            _cursor["offset"] = 0
            return removed
    return removed


async def _clean_repo(client, token: str, repo) -> int:
    """逐页看 star 了它的人。一页里清掉了人，后面的会往前挪，所以清过的这一页要重读，
    没清人才翻页；看过的人记下来跳过，同一页里只剩看过的就翻页（清不掉的也不会死循环）。"""
    removed = 0
    seen: set[str] = set()
    page = 1
    while True:
        try:
            users = await client.list_stargazers(repo.owner_login, repo.name, token=token, page=page, limit=50)
        except GiteaError:
            logger.warning("清 star：列 %s 的 star 失败", repo.full_name, exc_info=True)
            return removed
        await _pause()
        removed_here = 0
        for u in users:
            key = u.login.casefold()
            if key in seen or key == repo.owner_login.casefold():
                continue
            seen.add(key)
            try:
                perm = await client.collaborator_permission(repo.owner_login, repo.name, u.login, token=token)
                await _pause()
                if perm != "none":
                    continue
                await client.unstar_repo(repo.owner_login, repo.name, token=token, sudo=u.login)
                await _pause()
            except GiteaError:
                logger.warning("清 star：处理 %s 对 %s 的 star 失败", u.login, repo.full_name, exc_info=True)
                continue
            removed += 1
            removed_here += 1
            logger.info("清 star：%s 已读不到 %s，取消他的 star", u.login, repo.full_name)
        if len(users) < 50:
            return removed
        if not removed_here:
            page += 1


async def run_star_cleanup(interval: float) -> None:
    from .gitea.runtime import get_gitea_client

    while True:
        await asyncio.sleep(interval)
        client, token = get_gitea_client(), settings.gitea_admin_token
        if client is None or not token:
            continue
        try:
            n = await cleanup_once(client, token)
            if n:
                logger.info("清 star：本轮清了 %d 个", n)
        except Exception:  # noqa: BLE001
            logger.exception("清 star 失败")

"""skill 的旧路径转发：``/api/skills/{旧 org}/{旧名}...`` 一律改写成新路径再进路由。

迁入公司之后旧 id 不能失效：ba 的会话、用户的收藏、别人手里的链接都还是旧的。Gitea 自己也会给
转移过的仓库留跳转，但那只对 GET 生效、而且旧名字被重新占用就没了；bh 自己记一份，永久。

对照全量放在进程内、每分钟刷一次：一行 = 一次迁移，总量很小，不值得每个请求查一次库。
ponytail: 别的进程刚写的别名最多一分钟后才生效；要即时得走共享缓存。
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from urllib.parse import quote, unquote

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from . import database
from .skill_acl_models import SkillAlias

logger = logging.getLogger(__name__)

_TTL = 60.0
_BACKOFF = 10.0  # 刷新失败后隔这么久再试，别把库的故障放大到每个请求
_cache: dict[tuple[str, str], tuple[str, str, int | None]] = {}  # 旧路径 → (新 org, 新名, 目标仓库 id)
_loaded_at = -_TTL
_refreshing = asyncio.Lock()
# /api/skills/... 和 /api/me/skills/...（安装 / 卸载）都按旧路径寻址
_PATH = re.compile(r"^(/api/(?:me/)?skills/)([^/]+)/([^/]+)(/.*)?$")


def key(org: str, name: str) -> tuple[str, str]:
    return org.lower(), name.lower()


async def record(
    session: AsyncSession, old_org: str, old_name: str, new_org: str, new_name: str, repo_id: int | None = None
) -> None:
    o, n = key(old_org, old_name)
    row = await session.get(SkillAlias, (o, n))
    if row is None:
        row = SkillAlias(old_org=o, old_name=n, new_org=new_org, new_name=new_name, target_repo_id=repo_id)
    else:
        row.new_org, row.new_name, row.target_repo_id = new_org, new_name, repo_id  # 同一个旧路径再迁一次：指向最新的
    session.add(row)
    # 搬回来了（新路径以前是旧路径）：反向那条删掉，否则成环
    back = await session.get(SkillAlias, key(new_org, new_name))
    if back is not None:
        await session.delete(back)
    await session.commit()
    _cache.pop(key(new_org, new_name), None)
    _cache[(o, n)] = (new_org, new_name, repo_id)
    # 两个路径下住着谁都变了：占用缓存作废，不然刚迁完的一分钟里旧 URL 会被当成"有真仓库"而不改写
    _occupied.pop((o, n), None)
    _occupied.pop(key(new_org, new_name), None)


async def forget_old(session: AsyncSession, org: str, name: str) -> None:
    """这个路径下新建了真的仓库：不能再被旧别名遮住。

    链 A→B→C 里 B 被重新占用：删 B→C 之前把指向 B 的（A→B）改成直指 C，不然走 A 的老链接会落到
    B 上这个不相干的新仓库。
    """
    o, n = key(org, name)
    row = await session.get(SkillAlias, (o, n))
    target = (row.new_org, row.new_name) if row is not None else None
    # 指向这个路径的老链接（A→B）：B 还往下指（B→C）就改成直指 C；B 是终点（那个仓库已经删了、
    # 现在这里是个不相干的新仓库）就把它们删掉——老链接不能落到新仓库上
    incoming = (await session.exec(select(SkillAlias).where(SkillAlias.new_org == o, SkillAlias.new_name == n))).all()
    for up in incoming:
        if target is not None:
            up.new_org, up.new_name, up.target_repo_id = target[0], target[1], row.target_repo_id
            session.add(up)
            _cache[(up.old_org, up.old_name)] = (target[0], target[1], row.target_repo_id)
        else:
            await session.delete(up)
            _cache.pop((up.old_org, up.old_name), None)
    if row is not None:
        await session.delete(row)
    if row is not None or incoming:
        await session.commit()
    _cache.pop((o, n), None)
    _occupied.pop((o, n), None)


async def _refresh() -> None:
    global _loaded_at
    async with _refreshing:
        if time.monotonic() - _loaded_at < _TTL:
            return  # 别人刚刷过
        try:
            async with database.async_session_factory() as session:
                rows = (await session.exec(select(SkillAlias))).all()
        except Exception:  # noqa: BLE001
            logger.warning("读 skill_aliases 失败，暂按现有对照处理", exc_info=True)
            _loaded_at = time.monotonic() - _TTL + _BACKOFF
            return
        _cache.clear()
        _cache.update({(r.old_org, r.old_name): (r.new_org, r.new_name, r.target_repo_id) for r in rows})
        _loaded_at = time.monotonic()


def invalidate() -> None:
    global _loaded_at
    _loaded_at = -_TTL


async def resolve(org: str, name: str) -> tuple[str, str] | None:
    """旧路径 → 现在的路径；不是旧路径返回 None。多次迁移沿链走到头；成环（数据坏了）当没有。"""
    hit = await resolve_target(org, name)
    return (hit[0], hit[1]) if hit else None


async def resolve_target(org: str, name: str) -> tuple[str, str, int | None] | None:
    """同 resolve，多带链末那条记的目标仓库 id（老记录没有则 None）。"""
    if time.monotonic() - _loaded_at >= _TTL:
        await _refresh()
    cur = key(org, name)
    seen = {cur}
    out = None
    while (nxt := _cache.get(cur)) is not None:
        if key(nxt[0], nxt[1]) in seen:
            return None
        out = nxt
        cur = key(nxt[0], nxt[1])
        seen.add(cur)
    return out


_UNKNOWN = object()
_occupied: dict[tuple[str, str], tuple[object, float]] = {}  # 路径 → (住着的仓库 id 或 None, 时间)，记一分钟


async def _repo_id_at(org: str, name: str, *, mutating: bool) -> object:
    """这个路径下现在住着哪个仓库（id），没有则 None，问不到则 _UNKNOWN。问 Gitea（admin token）。

    结论只给读请求缓存：写 / 删每次都问——缓存期内旧路径可能被人建了仓库、新路径下的仓库可能被换掉
    （不经 bh 的路径、运维手建），改写会把写操作落到错的仓库上。"""
    hit = _occupied.get(key(org, name))
    if hit is not None and time.monotonic() - hit[1] < _TTL and not mutating:
        return hit[0]  # 写 / 删每次都问：缓存期内路径下的仓库可能被换掉
    from .config import settings
    from .gitea.runtime import get_gitea_client
    from .gitea import service as gitea_service

    client = get_gitea_client()
    if client is None or not settings.gitea_admin_token:
        return _UNKNOWN
    try:
        # 3xx（Gitea 自己的跳转）在客户端里当 404：那正是"这里已经没有了"
        repo = await client.get_repo(org, gitea_service.to_gitea_repo(name), token=settings.gitea_admin_token)
    except Exception:  # noqa: BLE001
        logger.warning("查路径下住着谁失败 %s/%s", org, name, exc_info=True)
        return _UNKNOWN  # 不缓存，下次再问
    rid = repo.id if repo is not None else None
    _occupied[key(org, name)] = (rid, time.monotonic())
    return rid


async def _rewrite_allowed(old: tuple[str, str], target: tuple[str, str, int | None], *, mutating: bool) -> bool:
    """改写得同时满足：旧路径下没有真仓库（新建 / fork / 运维手建 → 别名让路），新路径下住的还是
    当初迁过去的那个仓库（删了又建了别的 → 老链接不能落到它上）。问不到就不改写（fail closed）。"""
    at_old = await _repo_id_at(*old, mutating=mutating)
    if at_old is not None:
        return False  # 有仓库，或问不到
    if target[2] is None:
        return True  # 老记录没记目标 id：只能靠旧路径空着这一条
    at_new = await _repo_id_at(target[0], target[1], mutating=mutating)
    return at_new == target[2]


class SkillAliasMiddleware:
    """纯 ASGI：只改 scope 里的 path / raw_path，路由和依赖照常跑。

    别名命中时再确认：旧路径下没有真仓库（新建 / fork 出同名的、或删别名失败留下的），且新路径下住的
    还是当初迁过去的那个仓库。只有走旧路径的请求才会多这一两次 Gitea 查询，结果缓存一分钟。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            m = _PATH.match(scope["path"])
            if m:
                target = await resolve_target(m.group(2), m.group(3))  # path 已经解码过
                mutating = scope.get("method", "GET").upper() not in ("GET", "HEAD", "OPTIONS")
                if target is not None and await _rewrite_allowed((m.group(2), m.group(3)), target, mutating=mutating):
                    tail = m.group(4) or ""
                    new_path = f"{m.group(1)}{target[0]}/{target[1]}{tail}"
                    new_raw = f"{m.group(1)}{quote(target[0], safe='')}/{quote(target[1], safe='')}{quote(tail)}"
                    scope = dict(scope, path=new_path, raw_path=new_raw.encode())
        await self.app(scope, receive, send)


__all__ = ["SkillAliasMiddleware", "forget_old", "invalidate", "record", "resolve", "resolve_target", "unquote"]

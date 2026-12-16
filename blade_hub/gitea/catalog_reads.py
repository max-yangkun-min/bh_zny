"""技能目录读合并。权限、仓库和可见性结果不跨请求缓存。"""

import asyncio
import hashlib
import logging
import time
from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar

logger = logging.getLogger(__name__)
_DISPLAY_SECONDS = 10
_MAX_USERS = 256
_MAX_IDS = 4096
_org_pages = ContextVar("catalog_org_pages", default=None)


@contextmanager
def reuse_org_pages():
    """未建好索引时，预装同步和列表可能在同一请求中顺序扫描同一组织。"""
    pages = {}
    marker = _org_pages.set(pages)
    try:
        yield
    finally:
        pages.clear()
        _org_pages.reset(marker)


class CatalogReads:
    """每个 Gitea 客户端独立；只保留在途读取和用于展示的已安装 ID。"""

    def __init__(self):
        self._pending = {}
        self._installed = OrderedDict()
        self._generation = object()

    def invalidate(self):
        # 管理员代操作和仓库转移也可能改变其他用户的结果。
        self._generation = object()
        self._installed.clear()

    async def _once(self, key, fetch):
        task = self._pending.get(key)
        if task is None or task.done():
            task = asyncio.create_task(fetch())
            self._pending[key] = task

            def finished(done):
                if self._pending.get(key) is done:
                    del self._pending[key]
                if not done.cancelled():
                    done.exception()  # 所有等待者已取消时也回收异常。

            task.add_done_callback(finished)
        return await asyncio.shield(task)

    async def page(self, path, token, page, limit, fetch):
        key = (self._generation, hashlib.sha256(token.encode()).digest(), path, page, limit)
        pages = _org_pages.get() if path.startswith("/orgs/") else None
        if pages is not None and key in pages:
            return pages[key]
        result = await self._once(key, fetch)
        if pages is not None and key[0] is self._generation and len(pages) < 40:
            pages[key] = result
        return result

    async def display_ids(self, access, fetch):
        generation = self._generation
        key = (access.user.id, access.gitea_username, access.tenant.pool_id,
               access.tenant.org_id, hashlib.sha256(access.token.encode()).digest())
        cached = self._installed.get(key)
        if cached and cached[0] > time.monotonic():
            logger.info("hub_catalog_stars cache=hit")
            return set(cached[1])

        async def load():
            started = time.monotonic()
            ids = frozenset(await fetch())
            if generation is self._generation and len(ids) <= _MAX_IDS:
                self._installed[key] = (time.monotonic() + _DISPLAY_SECONDS, ids)
                self._installed.move_to_end(key)
                if len(self._installed) > _MAX_USERS:
                    self._installed.popitem(last=False)
            logger.info("hub_catalog_stars cache=miss duration_ms=%.1f", (time.monotonic() - started) * 1000)
            return ids

        return set(await self._once((generation, key), load))

"""索引流水线：pending 文档 → 拉内容 → 解析 → 切片 → embedding → 写库。

一个后台协程串行消费（SQLite 单 writer 天然匹配），embedding 内部可并发；按 owner
轮转取任务，一个人的大导入不饿死别人。进程内单例，lifespan 里 start/stop。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path

import httpx

from ..config import settings
from .chunk import chunk_pages
from .embedding import safe_embed
from .parse import UnsupportedFile, parse_bytes
from .store import KBStore

logger = logging.getLogger(__name__)

_store: KBStore | None = None
_indexer: "Indexer | None" = None


def get_store() -> KBStore:
    global _store
    if _store is None:
        _store = KBStore(settings.kb_db_path)
    return _store


def configure_store(path: str) -> KBStore:
    """测试/重配用。"""
    global _store
    if _store is not None:
        _store.close()
    _store = KBStore(path)
    return _store


class Indexer:
    def __init__(self, store: KBStore, *, idle_poll: float = 30.0):
        self.store = store
        self._busy = False
        self._wake = asyncio.Event()
        self._stop = False
        self._task: asyncio.Task | None = None
        self._last_owner: str | None = None
        self._idle_poll = idle_poll

    async def start(self) -> None:
        n = await asyncio.to_thread(self.store.reset_stuck_indexing)
        if n:
            logger.info("kb: %d 份上次未完成的文档重新排队", n)
        self._stop = False
        self._task = asyncio.create_task(self._loop(), name="kb-indexer")

    async def stop(self) -> None:
        self._stop = True
        self._wake.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    def kick(self) -> None:
        self._wake.set()

    async def drain(self, timeout: float = 30.0) -> None:
        """测试用：等到没有 pending/indexing。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            self.kick()
            doc = await asyncio.to_thread(self.store.next_pending)
            busy = doc is not None or self._busy
            if not busy:
                return
            await asyncio.sleep(0.05)

    async def _loop(self) -> None:
        while not self._stop:
            exclude = [self._last_owner] if self._last_owner is not None else []
            doc = await asyncio.to_thread(self.store.next_pending, exclude)
            if doc is None:
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=self._idle_poll)
                except asyncio.TimeoutError:
                    pass
                continue
            self._busy = True
            try:
                await self.process(doc)
            except Exception:
                logger.exception("kb: 索引文档 %s 时未捕获异常", doc.get("id"))
            finally:
                self._busy = False
            self._last_owner = doc.get("owner_user_id") or ""

    async def _fetch(self, doc: dict) -> bytes:
        if doc.get("local_path"):
            p = Path(doc["local_path"])
            data = await asyncio.to_thread(p.read_bytes)
            return data
        url = doc.get("content_url") or ""
        if not url:
            raise RuntimeError("文档没有可拉取的内容来源")
        headers = {}
        if settings.blade_os_service_token and settings.blade_os_base_url and url.startswith(
            settings.blade_os_base_url.rstrip("/")
        ):
            headers["Authorization"] = f"Bearer {settings.blade_os_service_token}"
        async with httpx.AsyncClient(timeout=settings.blade_os_http_timeout * 4, follow_redirects=True) as c:
            resp = await c.get(url, headers=headers)
            resp.raise_for_status()
            return resp.content

    async def process(self, doc: dict) -> None:
        doc_id = int(doc["id"])
        kb_id = int(doc["kb_id"])
        await asyncio.to_thread(self.store.set_document_status, doc_id, "indexing")
        try:
            data = await self._fetch(doc)
            content_hash = hashlib.sha256(data).hexdigest()
            pages = await asyncio.to_thread(parse_bytes, doc["path"], data)
            chunks = chunk_pages(pages)
            vecs = None
            if chunks:
                vecs = await safe_embed([c.text for c in chunks])
                if vecs and not self.store.ensure_vec_dim(len(vecs[0])):
                    vecs = None
            await asyncio.to_thread(self.store.replace_chunks, doc_id, kb_id, chunks, vecs)
            await asyncio.to_thread(self.store.mark_ready, doc_id, content_hash)
            logger.info("kb: 文档 %s 索引完成，%d 块", doc["path"], len(chunks))
        except UnsupportedFile as exc:
            await asyncio.to_thread(self.store.set_document_status, doc_id, "failed", str(exc))
        except Exception as exc:
            logger.warning("kb: 文档 %s 索引失败: %s", doc.get("path"), exc)
            await asyncio.to_thread(self.store.set_document_status, doc_id, "failed", f"{type(exc).__name__}: {exc}")
        finally:
            if doc.get("local_path"):
                try:
                    Path(doc["local_path"]).unlink(missing_ok=True)
                except OSError:
                    pass


def get_indexer() -> Indexer:
    global _indexer
    if _indexer is None:
        _indexer = Indexer(get_store())
    return _indexer


def reset_indexer() -> None:
    global _indexer
    _indexer = None


async def notify_bos_unsubscribe(subscription_ids: list[str]) -> None:
    """bh 删库/解绑 → 通知 bos 撤订阅。bos 没配就算了；失败只记日志（bos 侧有对账）。"""
    if not subscription_ids or not settings.blade_os_enabled():
        return
    base = settings.blade_os_base_url.rstrip("/")
    headers = {"Authorization": f"Bearer {settings.blade_os_service_token}"} if settings.blade_os_service_token else {}
    async with httpx.AsyncClient(timeout=settings.blade_os_http_timeout, headers=headers) as c:
        for sid in subscription_ids:
            try:
                r = await c.delete(f"{base}/api/v1/kb-subscriptions/{sid}")
                if r.status_code >= 300 and r.status_code != 404:
                    logger.warning("kb: 通知 bos 撤订阅 %s 失败: %s %s", sid, r.status_code, r.text[:200])
            except Exception as exc:
                logger.warning("kb: 通知 bos 撤订阅 %s 异常: %s", sid, exc)

"""索引流水线：pending 文档 → 拉内容 → 解析 → 切片 → embedding → 写库。

一个后台协程串行消费（SQLite 单 writer 天然匹配），embedding 内部可并发；按 owner
轮转取任务，一个人的大导入不饿死别人。进程内单例，lifespan 里 start/stop。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..config import settings
from ..endpoints import optional_service_url
from .chunk import chunk_pages
from .embedding import get_embedder, safe_embed
from .parse import UnsupportedFile, parse_bytes
from .store import KBStore

logger = logging.getLogger(__name__)

_MAX_FETCH_BYTES = 50 * 1024 * 1024


def content_url_allowed(url: str) -> bool:
    """``content_url`` 是否允许拉取——origin 必须精确等于内部投影里的 bos 地址。

    bos 事件里的 ``content_url`` 是它自己签发的下载链接，永远落在自己 origin 上；
    放开成"任意 http(s) 地址"等于把索引器变成一个能被调用方指挥的内网请求代理
    （抓到的正文还会进索引、能被搜索读出来）。禁重定向只挡住了重定向型 SSRF，
    挡不住直接写内网地址，所以这里按 origin 白名单做硬门。
    bos 没配 = 没有任何允许的 origin，一律拒绝（fail closed）。
    """
    base = optional_service_url("os")
    if not base:
        return False
    try:
        parts, bos = urlsplit(url), urlsplit(base)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return False
    # 比 scheme + netloc（含端口）整体，不做前缀/后缀匹配：``bos.example.com.evil.tld``
    # 这类同前缀域名必须判否。netloc 里可能带 userinfo，用 hostname/port 拆开比更稳。
    try:
        same_host = (parts.hostname or "").lower() == (bos.hostname or "").lower()
        same_port = parts.port == bos.port
    except ValueError:
        return False
    return parts.scheme == bos.scheme and same_host and same_port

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
            # clear 放在查库**之前**：kick() 可能正好落在"查完发现没有行、协程还没恢复"这个
            # 窗口——查完之后再 clear 会把这次并发唤醒直接吞掉，新入队的文档只能傻等
            # idle_poll 超时。clear 提前后，这期间的 kick() 会重新把 _wake 置位，wait()
            # 立刻返回，不会漏掉。
            self._wake.clear()
            exclude = [self._last_owner] if self._last_owner is not None else []
            doc = await asyncio.to_thread(self.store.next_pending, exclude)
            if doc is None:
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
            return await asyncio.to_thread(p.read_bytes)
        url = doc.get("content_url") or ""
        if not url:
            raise RuntimeError("文档没有可拉取的内容来源")
        if not content_url_allowed(url):
            # 只校验 scheme 不够：调用方（auth 关时甚至是匿名的 require_service）能拿
            # 到 subscription_id 后入队任意内网地址，抓回来的内容会被索引、再从搜索
            # 接口读出去——SSRF + 数据外泄。硬门：origin 必须精确等于配置的 bos。
            raise RuntimeError(f"content_url 不在允许的 bos origin 内: {url[:80]}")
        headers = {}
        if settings.blade_os_service_token:
            headers["Authorization"] = f"Bearer {settings.blade_os_service_token}"
        # 不跟随重定向（避免跳到别的 origin 带票/内网探测），流式读并封顶。
        async with httpx.AsyncClient(timeout=settings.blade_os_http_timeout * 4, follow_redirects=False) as c:
            async with c.stream("GET", url, headers=headers) as resp:
                resp.raise_for_status()
                buf = bytearray()
                async for part in resp.aiter_bytes():
                    buf.extend(part)
                    if len(buf) > _MAX_FETCH_BYTES:
                        raise RuntimeError("内容超过 50MB 上限")
                return bytes(buf)

    async def process(self, doc: dict) -> None:
        doc_id = int(doc["id"])
        kb_id = int(doc["kb_id"])
        snap = await asyncio.to_thread(self.store.claim, doc_id)
        if snap is None:
            return  # 已被别的循环/事件改走
        # 只在真正跑到终态（成功/CAS 放弃/失败）时才清理本地暂存文件；应用关闭时
        # stop() 会 cancel 这个任务，asyncio.CancelledError 会跳过下面所有赋值直接进
        # finally——此时文档还停在 indexing，不能删文件，否则重启重置回 pending 后
        # _fetch() 会发现文件已经没了，永久失败。
        terminal = False
        try:
            data = await self._fetch(snap)
            content_hash = hashlib.sha256(data).hexdigest()
            pages = await asyncio.to_thread(parse_bytes, snap["path"], data)
            chunks = chunk_pages(pages)
            vecs = None
            if chunks:
                vecs = await safe_embed([c.text for c in chunks])
                if vecs and not self.store.ensure_vec_dim(len(vecs[0])):
                    vecs = None
            written = await asyncio.to_thread(
                self.store.replace_chunks,
                doc_id,
                kb_id,
                chunks,
                vecs,
                snapshot=snap,
                embedding_model=get_embedder().name if vecs else "",
            )
            if not written:
                logger.info("kb: 文档 %s 索引期间被更新，放弃本次结果等下一轮", snap["path"])
                terminal = True  # 新事件已经带着新内容把文档改回 pending，这份旧快照的文件可以删了
                return
            await asyncio.to_thread(self.store.mark_ready, doc_id, content_hash)
            terminal = True
            logger.info("kb: 文档 %s 索引完成，%d 块", snap["path"], len(chunks))
        except UnsupportedFile as exc:
            await asyncio.to_thread(self.store.set_document_status, doc_id, "failed", str(exc), only_if_indexing=True)
            terminal = True
        except Exception as exc:
            logger.warning("kb: 文档 %s 索引失败: %s", snap.get("path"), exc)
            await asyncio.to_thread(
                self.store.set_document_status, doc_id, "failed", f"{type(exc).__name__}: {exc}", only_if_indexing=True
            )
            terminal = True
        finally:
            local = snap.get("local_path")
            if local and (terminal or not self._still_owns(doc_id, local)):
                # terminal：跑完了（ready / failed / CAS 放弃），这份快照的文件没人再要。
                # 非 terminal（被 cancel，如关机）：本来要把文件留给重启后的重试——但只有
                # 「文档行还指着这份文件」时这个理由才成立。如果索引期间同名文件被重新
                # 上传，upsert_document 会把行换成新文件、并**有意**不删这份旧的（说好留给
                # 本 worker 处理）；这时候再跳过清理，旧文件就两头没人管、永久泄漏。
                try:
                    Path(local).unlink(missing_ok=True)
                except OSError:
                    pass

    def _still_owns(self, doc_id: int, local_path: str) -> bool:
        """文档行是否仍然指向这份暂存文件（决定被取消时该不该删它）。

        同步调用：这条路径跑在取消/关机时的 finally 里，再 await 一次 to_thread 有被
        二次取消、清理跑不完的风险；这只是一次带索引的单行 SELECT，直接调就好。
        """
        try:
            row = self.store.get_document(doc_id)
        except Exception:  # 库都读不了就别在关机路径上再抛错，宁可漏删也别盖掉原异常
            return True
        return bool(row) and row.get("local_path") == local_path


def get_indexer() -> Indexer:
    global _indexer
    if _indexer is None:
        _indexer = Indexer(get_store())
    return _indexer


def reset_indexer() -> None:
    global _indexer
    _indexer = None


async def notify_bos_unsubscribe(subscription_ids: list[str]) -> None:
    """bh 删库/解绑 → 通知 bos 撤订阅（后端互调，走内部投影）。bos 没配就算了；
    失败只记日志（bos 侧有对账）。"""
    if not subscription_ids:
        return
    base = optional_service_url("os")
    if not base:
        return
    headers = {"Authorization": f"Bearer {settings.blade_os_service_token}"} if settings.blade_os_service_token else {}
    async with httpx.AsyncClient(timeout=settings.blade_os_http_timeout, headers=headers) as c:
        for sid in subscription_ids:
            try:
                r = await c.delete(f"{base}/api/v1/kb-subscriptions/{sid}")
                if r.status_code >= 300 and r.status_code != 404:
                    logger.warning("kb: 通知 bos 撤订阅 %s 失败: %s %s", sid, r.status_code, r.text[:200])
            except Exception as exc:
                logger.warning("kb: 通知 bos 撤订阅 %s 异常: %s", sid, exc)

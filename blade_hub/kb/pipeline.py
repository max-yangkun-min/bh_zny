"""索引流水线：pending 文档 → 读源文件 → 解析 → 切片 → 写 FTS。

一个后台协程串行消费（SQLite 单 writer 天然匹配）；按 owner
轮转取任务，一个人的大导入不饿死别人。进程内单例，lifespan 里 start/stop。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import datetime, timezone
from pathlib import Path

from ..config import settings
from .engines import weknora as _weknora  # noqa: F401 — import 即注册
from .engines.local import install as _install_local
from .external import resolve as _resolve
from .store import KBStore

logger = logging.getLogger(__name__)

_store: KBStore | None = None
_indexer: "Indexer | None" = None


_install_local(lambda: get_store())


def get_store() -> KBStore:
    global _store
    if _store is None:
        _store = KBStore(settings.kb_db_path)
    return _store


def configure_store(path: str) -> KBStore:
    """测试/重配用。换库文件时顺手把 indexer 单例也丢掉：它还攥着旧 store 的连接，
    旧连接已 close，之后谁用到 get_indexer() 都会撞「Cannot operate on a closed database」。"""
    global _store, _indexer
    if _store is not None:
        _store.close()
    _store = KBStore(path)
    _indexer = None
    return _store


def _age_seconds(iso: str) -> float:
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds()
    except ValueError:
        return 0.0


class Indexer:
    def __init__(self, store: KBStore, *, idle_poll: float = 30.0):
        self.store = store
        self._busy = False
        self._wake = asyncio.Event()
        self._stop = False
        self._task: asyncio.Task | None = None
        self._sweep_task: asyncio.Task | None = None
        self._last_owner: str | None = None
        self._idle_poll = idle_poll

    async def start(self) -> None:
        n = await asyncio.to_thread(self.store.reset_stuck_indexing)
        if n:
            logger.info("kb: %d 份上次未完成的文档重新排队", n)
        self._stop = False
        self._task = asyncio.create_task(self._loop(), name="kb-indexer")
        self._sweep_task = asyncio.create_task(self._sweep_loop(), name="kb-external-sweep")

    async def stop(self) -> None:
        self._stop = True
        self._wake.set()
        for attr in ("_task", "_sweep_task"):
            task = getattr(self, attr)
            if task:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
                setattr(self, attr, None)

    def kick(self) -> None:
        self._wake.set()

    async def drain(self, timeout: float = 30.0) -> None:
        """测试用：等到没有 pending，且外部引擎没有还在 indexing 的行（每轮顺手巡检一次）。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            self.kick()
            doc = await asyncio.to_thread(self.store.next_pending)
            busy = doc is not None or self._busy
            if not busy:
                if not await asyncio.to_thread(self.store.list_external_indexing, 1):
                    return
                await self.sweep_external()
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
        if not doc.get("local_path"):
            raise RuntimeError("文档没有源文件")
        return await asyncio.to_thread(Path(doc["local_path"]).read_bytes)

    async def process(self, doc: dict) -> None:
        doc_id = int(doc["id"])
        kb_id = int(doc["kb_id"])
        snap = await asyncio.to_thread(self.store.claim, doc_id)
        if snap is None:
            return  # 已被别的循环/事件改走
        # 源文件索引完**保留**（预览 / 重建索引靠它）。只有一种情况要删：文档行已经不再
        # 指向这份文件（同名重传换了新文件、或文档被删）——那时这份旧文件没人再引用。
        # 被 cancel（关机）时也走同一条判断，行还指着它就留着给重启后的重试。
        try:
            kb = await asyncio.to_thread(self.store.get_collection, kb_id) or {}
            engine, cfg = await asyncio.to_thread(_resolve, self.store, kb)
            data = await self._fetch(snap)
            content_hash = hashlib.sha256(data).hexdigest()
            if snap.get("external_doc_id"):
                if snap.get("content_hash") == content_hash:
                    # 上次已经传到平台、bh 提交前崩了（或 reindex-all 打回的）：内容没变，不再上传，交给巡检
                    logger.info("kb: 文档 %s 已在平台侧（%s），只等解析", snap["path"], snap["external_doc_id"])
                    return
                # 同名重传 / 网盘刷新换了内容：远端那份是旧的，删掉再传（删不掉只记日志，不阻塞新内容）
                try:
                    await engine.delete_doc(cfg, kb["external_kb_id"], snap["external_doc_id"])
                except Exception as e:  # noqa: BLE001
                    logger.warning("kb: 删除平台侧旧文档 %s 失败: %s", snap["external_doc_id"], e)
            result = await engine.ingest(cfg, kb, snap, data)
            if not result.written:
                logger.info("kb: 文档 %s 索引期间被更新，放弃本次结果等下一轮", snap["path"])
                return
            if result.status == "failed":
                await asyncio.to_thread(self.store.set_document_status, doc_id, "failed", result.error, only_if_indexing=True)
                return
            if result.external_doc_id:
                await self._adopt_external(engine, cfg, kb, snap, result, content_hash)
                return
            await asyncio.to_thread(self.store.mark_ready, doc_id, content_hash)
            logger.info("kb: 文档 %s 索引完成，%d 块", snap["path"], result.chunks)
        except Exception as exc:
            logger.warning("kb: 文档 %s 索引失败: %s", snap.get("path"), exc)
            await asyncio.to_thread(
                self.store.set_document_status, doc_id, "failed", f"{type(exc).__name__}: {exc}", only_if_indexing=True
            )
        finally:
            local = snap.get("local_path")
            if local and not self._still_owns(doc_id, local):
                # 索引期间同名文件被重新上传：upsert_document 把行换成新文件、并**有意**不删
                # 这份旧的（说好留给本 worker 处理）；文档被删同理。这里不删就永久泄漏。
                try:
                    Path(local).unlink(missing_ok=True)
                except OSError:
                    pass

    async def _adopt_external(self, engine, cfg, kb: dict, snap: dict, result, content_hash: str) -> None:
        """外部引擎上传后的幂等规则（设计 §5）：平台按内容去重返回已有远端 id 时，同库已有别的行映射到它
        就判重（绝不让两行指向同一份远端文档），否则认领；回填只在行仍 indexing 时生效。"""
        doc_id = int(snap["id"])
        ext_id = result.external_doc_id
        if result.error == "duplicate":
            other = await asyncio.to_thread(self.store.find_document_by_external_id, int(snap["kb_id"]), ext_id)
            if other and int(other["id"]) != doc_id:
                await asyncio.to_thread(
                    self.store.set_document_status, doc_id, "failed",
                    f"平台里已有相同内容的文档：{other['path']}", only_if_indexing=True,
                )
                return
        status = "ready" if result.status == "ready" else "indexing"
        ok = await asyncio.to_thread(
            self.store.set_external_doc_id, ext_id, snapshot=snap, status=status, content_hash=content_hash,
        )
        if not ok:
            # 上传期间行被删 / 被换掉：远端那份没人认，尽力删掉
            logger.info("kb: 文档 %s 上传期间被改走，删除平台侧 %s", snap["path"], ext_id)
            try:
                await engine.delete_doc(cfg, kb["external_kb_id"], ext_id)
            except Exception as e:  # noqa: BLE001
                logger.warning("kb: 删除平台侧文档 %s 失败: %s", ext_id, e)
            return
        logger.info("kb: 文档 %s 已上传到 %s（%s），%s", snap["path"], engine.name, ext_id, status)

    async def _sweep_loop(self) -> None:
        """外部引擎的状态巡检：平台侧解析是异步的，worker 传完就走，这里每隔几秒问一遍。"""
        while not self._stop:
            try:
                await self.sweep_external()
            except Exception:
                logger.exception("kb: 外部状态巡检异常")
            await asyncio.sleep(settings.kb_external_sweep_interval)

    async def sweep_external(self) -> int:
        """按平台分组并发问：一个平台不通（每次请求等到超时）不能拖住别的平台的文档。组内串行。"""
        rows = await asyncio.to_thread(self.store.list_external_indexing)
        groups: dict[tuple, list[dict]] = {}
        for row in rows:
            groups.setdefault((row.get("engine"), row.get("platform_id"), row.get("user_key") or ""), []).append(row)
        counts = await asyncio.gather(*(self._sweep_group(g) for g in groups.values()))
        return sum(counts)

    async def _sweep_group(self, rows: list[dict]) -> int:
        n = 0
        for row in rows:
            doc_id = int(row["id"])
            if _age_seconds(row.get("updated_at", "")) > settings.kb_external_index_timeout:
                # 超时也走 (远端 id, hash) 的 CAS：期间被换内容重传的行不该被标失败
                if await asyncio.to_thread(
                    self.store.finish_external, doc_id, "failed", "平台侧解析超时",
                    external_doc_id=row["external_doc_id"], content_hash=row.get("content_hash") or "",
                ):
                    n += 1
                continue
            try:
                engine, cfg = await asyncio.to_thread(_resolve, self.store, row)
                st = await engine.doc_status(cfg, row["external_kb_id"], row["external_doc_id"])
            except Exception as e:  # noqa: BLE001 — 平台暂时不通，下一轮再问；这一组剩下的也别再撞了
                logger.warning("kb: 查询平台侧状态失败 doc=%s: %s", doc_id, e)
                return n
            if st.status in ("ready", "failed"):
                # CAS：问的期间行可能已换内容重传（远端 id / hash 变了），旧远端的结果不能落到新内容上
                if await asyncio.to_thread(
                    self.store.finish_external, doc_id, st.status, st.error,
                    external_doc_id=row["external_doc_id"], content_hash=row.get("content_hash") or "",
                ):
                    n += 1
        return n

    def _still_owns(self, doc_id: int, local_path: str) -> bool:
        """文档行是否仍然指向这份源文件（决定跑完 / 被取消时该不该删它）。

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

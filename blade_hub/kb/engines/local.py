"""本地引擎：SQLite FTS5 + jieba，就是 v2 的那条路，收进引擎接口后行为不变。

id 空间直接用 bh 自己的 kb_id / doc_id（字符串化）；create_kb / delete_kb / delete_doc 是空操作，
因为 bh 的表就是它的存储。
"""

from __future__ import annotations

import asyncio
import time
from threading import Event
from typing import Any

from ..chunk import chunk_pages
from ..parse import SUPPORTED_EXT, IndexingCancelled, UnsupportedFile, parse_bytes
from . import Capabilities, DocStatus, EngineHit, IngestResult, ProbeResult, register


class LocalEngine:
    name = "local"
    caps = Capabilities(
        multi_kb_search=True,
        doc_filter=True,
        hit_page=True,
        download=True,
        per_user_key=False,
        max_file_mb=50,
        supported_ext=frozenset(SUPPORTED_EXT),
    )

    def __init__(self, store_getter) -> None:
        self._store = store_getter  # 兜底：调用方没在 cfg 里给 store 时才用全局单例

    def _pick(self, cfg: dict[str, Any]):
        # 用调用方（Indexer）自己的 store：它 claim / mark_ready 用的是哪个库，切片就得写进哪个库，
        # 否则测试或多实例场景下 CAS 会对不上、切片写错库
        return cfg.get("store") or self._store()

    async def probe(self, cfg: dict[str, Any]) -> ProbeResult:
        return ProbeResult(ok=True, version="fts5")

    async def create_kb(self, cfg: dict[str, Any], name: str, description: str) -> str:
        return ""

    async def find_kb(self, cfg: dict[str, Any], name: str) -> str | None:
        return None  # 本地没有远端库

    async def delete_kb(self, cfg: dict[str, Any], external_kb_id: str) -> None:
        return None

    async def ingest(self, cfg: dict[str, Any], kb: dict[str, Any], doc: dict[str, Any], data: bytes) -> IngestResult:
        """解析 → 按库设置切片 → 事务内替换切片。doc 是 claim() 时的快照，用来做 CAS。"""
        store = self._pick(cfg)
        cancelled = Event()

        def prepare():
            last_stage, last_write = "", 0.0
            last_total = -1
            completed = total = 0

            def report(stage, done=0, count=0):
                nonlocal last_stage, last_write, last_total, completed, total
                if cancelled.is_set():
                    raise IndexingCancelled()
                completed, total = done, count
                now = time.monotonic()
                if stage == last_stage and count == last_total and now - last_write < 1 and (count == 0 or done != count):
                    return
                if not store.set_index_progress(doc, stage, done, count):
                    raise IndexingCancelled()
                last_stage, last_write = stage, now
                last_total = count

            report("parsing")
            pages = parse_bytes(doc["path"], data, progress=report)
            report("chunking", completed, total)
            chunks = chunk_pages(pages, mode=kb.get("chunk_mode") or "section")
            embeddings = None
            if kb.get("retrieval_mode") == "smart":
                from ..embedding import get_embedder

                report("embedding", completed, total)
                embedder = get_embedder()
                chunks = embedder.prepare_chunks(chunks)
                embeddings = embedder.encode([c.text for c in chunks])
            report("saving", completed, total)
            return chunks, embeddings

        try:
            chunks, embeddings = await asyncio.to_thread(prepare)
        except asyncio.CancelledError:
            cancelled.set()  # to_thread 不会随协程取消；当前受限 OCR 操作结束后即停。
            raise
        except IndexingCancelled:
            return IngestResult(status="ready", written=False)
        except UnsupportedFile as exc:
            return IngestResult(status="failed", error=str(exc))
        written = await asyncio.to_thread(
            store.replace_chunks, int(doc["id"]), int(doc["kb_id"]), chunks, snapshot=doc, embeddings=embeddings
        )
        return IngestResult(status="ready", chunks=len(chunks), written=written)

    async def doc_status(self, cfg: dict[str, Any], external_kb_id: str, external_doc_id: str) -> DocStatus:
        row = await asyncio.to_thread(self._pick(cfg).get_document, int(external_doc_id))
        return DocStatus(status=row["status"], error=row.get("error", "")) if row else DocStatus(status="failed", error="文档不存在")

    async def delete_doc(self, cfg: dict[str, Any], external_kb_id: str, external_doc_id: str) -> None:
        return None

    async def search(
        self,
        cfg: dict[str, Any],
        external_kb_ids: list[str],
        query: str,
        top_k: int,
        external_doc_ids: list[str] | None = None,
    ) -> list[EngineHit]:
        kb_ids = [int(x) for x in external_kb_ids]
        doc_ids = [int(x) for x in external_doc_ids] if external_doc_ids else None
        hits = await asyncio.to_thread(
            self._pick(cfg).search, kb_ids=kb_ids, query=query, top_k=top_k, doc_ids=doc_ids
        )
        return [
            EngineHit(
                external_kb_id=str(h.kb_id),
                external_doc_id=str(h.doc_id),
                chunk_id=str(h.chunk_id),
                text=h.text,
                title=h.title,
                page=h.meta.get("page"),
                position=None,
                heading=str(h.meta.get("heading") or ""),
                raw_score=h.score,
            )
            for h in hits
        ]


def install(store_getter) -> LocalEngine:
    return register(LocalEngine(store_getter))  # type: ignore[arg-type]

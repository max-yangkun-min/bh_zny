"""页面进度的持久化、真实路由、重建与过期任务隔离。"""
import asyncio
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from blade_hub.kb import parse
from blade_hub.kb.engines import local
from blade_hub.kb.pipeline import Indexer
from blade_hub.kb.store import KBStore, ChunkIn
from tests.test_kb import api  # noqa: F401
from tests.test_kb_pdf_ocr import _document, _pdf


def test_v8_upgrade_preserves_index_and_source(tmp_path):
    store, kb_id, did = _document(tmp_path, _pdf("Native text"))
    snapshot = store.claim(did)
    store.replace_chunks(did, kb_id, [ChunkIn(0, "Native text")], snapshot=snapshot)
    store.mark_ready(did, "hash")
    source = store.get_document(did)["local_path"]
    store.close()
    with sqlite3.connect(tmp_path / "kb.db") as conn:
        for col in ("index_stage", "processed_pages", "total_pages"):
            conn.execute(f"ALTER TABLE kb_documents DROP COLUMN {col}")
        conn.execute("ALTER TABLE kb_collections DROP COLUMN keyword_weight_percent")
        conn.execute("ALTER TABLE kb_collections DROP COLUMN semantic_rerank")
        conn.execute("UPDATE kb_meta SET value='8' WHERE key='schema_version'")
    store = KBStore(tmp_path / "kb.db")
    try:
        assert store.get_collection(kb_id)["keyword_weight_percent"] is None
        assert store.get_collection(kb_id)["semantic_rerank"] == 0
        assert store.get_document(did)["status"] == "ready"
        assert store.get_document(did)["local_path"] == source
        assert store.search(kb_ids=[kb_id], query="Native")[0].doc_id == did
        assert store.get_document(did)["total_pages"] == 0
    finally:
        store.close()


def test_claim_resets_progress_and_rejects_old_writer(tmp_path):
    store, _, did = _document(tmp_path, _pdf("Native text"))
    try:
        old = store.claim(did)
        assert store.set_index_progress(old, "ocr", 117, 232)
        assert store.get_document(did)["updated_at"] == old["updated_at"]
        assert store.list_documents(old["kb_id"])[0]["processed_pages"] == 117
        store.reset_stuck_indexing()
        new = store.claim(did)
        assert store.get_document(did)["processed_pages"] == 0
        assert not store.set_index_progress(old, "ocr", 118, 232)
        assert store.set_index_progress(new, "ocr", 1, 232)
        store.delete_document(did)
        assert not store.set_index_progress(new, "ocr", 2, 232)
    finally:
        store.close()


# fixture 同名参数是正常的 pytest 注入。
@pytest.mark.usefixtures("api")
async def test_progress_routes_remain_responsive_during_ocr(api, monkeypatch):  # noqa: F811
    started, release = threading.Event(), threading.Event()

    def recognize(*args):
        started.set()
        assert release.wait(5), "OCR 不能阻塞事件循环或路由"
        return "Recognized report"

    monkeypatch.setattr(parse, "_ocr_pdf_page", recognize)
    c, headers, store = api["c"], api["alice"], api["store"]
    kb_id = (await c.post("/api/kb", headers=headers, json={"name": "识别进度"})).json()["id"]
    upload = await c.post(f"/api/kb/{kb_id}/upload", headers=headers,
                          files={"files": ("scan.pdf", _pdf("", ""), "application/pdf")})
    did = upload.json()[0]["id"]
    task = asyncio.create_task(Indexer(store).process(store.get_document(did)))
    try:
        assert await asyncio.to_thread(started.wait, 3)
        for url in (f"/api/kb/{kb_id}/documents?status=indexing", f"/api/kb/{kb_id}/documents/{did}"):
            r = await asyncio.wait_for(c.get(url, headers=headers), 2)
            assert r.status_code == 200
            doc = r.json()[0] if isinstance(r.json(), list) else r.json()
            assert doc["index_stage"] == "ocr" and doc["processed_pages"] == 0 and doc["total_pages"] == 2
        assert not task.done()
    finally:
        release.set()
        await task
    doc = (await c.get(f"/api/kb/{kb_id}/documents/{did}", headers=headers)).json()
    assert doc["status"] == "ready" and doc["processed_pages"] == doc["total_pages"] == 2


async def test_requeued_document_stops_old_ocr(tmp_path, monkeypatch):
    store, _, did = _document(tmp_path, _pdf("", ""))
    calls = []
    ticks = iter(range(0, 100, 2))
    monkeypatch.setattr(local, "time", SimpleNamespace(monotonic=lambda: next(ticks)))

    def recognize(source, page):
        calls.append(page)
        store.set_document_status(did, "pending")
        store.claim(did)
        return "Old content"

    monkeypatch.setattr(parse, "_ocr_pdf_page", recognize)
    task = Indexer(store).process(store.get_document(did))
    try:
        await task
        assert calls == [1]
        assert store.get_document(did)["status"] == "indexing"
        assert store.get_document(did)["processed_pages"] == 0
        assert store.get_document(did)["chunk_count"] == 0
    finally:
        store.close()


async def test_cancelled_indexing_stops_worker_after_current_page(tmp_path, monkeypatch):
    store, _, did = _document(tmp_path, _pdf("", ""))
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    calls = []
    original = local.parse_bytes

    def recognize(source, page):
        calls.append(page)
        entered.set()
        assert release.wait(3)
        return "Scanned text"

    def parsing(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        finally:
            finished.set()

    monkeypatch.setattr(parse, "_ocr_pdf_page", recognize)
    monkeypatch.setattr(local, "parse_bytes", parsing)
    task = asyncio.create_task(Indexer(store).process(store.get_document(did)))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release.set()
        assert await asyncio.to_thread(finished.wait, 2)
        assert calls == [1]
        assert store.get_document(did)["processed_pages"] == 0
        assert store.get_document(did)["status"] == "indexing"  # 沿用重启时重新排队
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.to_thread(finished.wait, 2)
        store.close()


async def test_fast_text_pages_throttle_progress_writes(tmp_path, monkeypatch):
    store, _, did = _document(tmp_path, _pdf(*(["Native text"] * 232)))
    original = store.set_index_progress
    writes = []

    def report(*args):
        writes.append(args[1:])
        return original(*args)

    monkeypatch.setattr(store, "set_index_progress", report)
    monkeypatch.setattr(local, "time", SimpleNamespace(monotonic=lambda: 0))
    try:
        await Indexer(store).process(store.get_document(did))
        assert store.get_document(did)["status"] == "ready"
        assert ("parsing", 0, 232) in writes
        assert writes[-1] == ("saving", 232, 232)
        assert len(writes) == 5
    finally:
        store.close()

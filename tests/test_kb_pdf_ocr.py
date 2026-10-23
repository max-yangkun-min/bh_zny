"""PDF 文字层、逐页 OCR、索引接线与 event loop 回归；扫描样本只有图片。"""
from __future__ import annotations

import asyncio
import io
import subprocess
import threading
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

from blade_hub.kb import parse
from blade_hub.kb.pipeline import Indexer
from blade_hub.kb.store import KBStore

SCAN = Path(__file__).parent / "fixtures/kb/scan-zh-en.pdf"


def _pdf(*texts: str) -> bytes:
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=595, height=842)
        if text:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                     NameObject("/Subtype"): NameObject("/Type1"),
                                     NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 20 Tf 50 750 Td ({text}) Tj ET".encode())
            page[NameObject("/Contents")] = writer._add_object(stream)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_text_pdf_never_runs_ocr(monkeypatch):
    def unexpected(*args):
        pytest.fail("文字 PDF 不应启动 OCR 或创建临时文件")
    monkeypatch.setattr(parse.subprocess, "run", unexpected)
    monkeypatch.setattr(parse.tempfile, "TemporaryDirectory", unexpected)
    assert parse.parse_bytes("text.PDF", _pdf("Native text")) == [(1, "Native text")]


def test_mixed_pdf_page_numbers_and_cleanup(monkeypatch):
    calls = []
    def recognize(source, page):
        assert source.read_bytes() == data
        calls.append((source, page))
        return "" if page == 2 else "扫描文字\x00\n"
    monkeypatch.setattr(parse, "_ocr_pdf_page", recognize)
    data = _pdf("Original text", "", "")
    assert parse.parse_bytes("mixed.pdf", data) == [(1, "Original text"), (3, "扫描文字")]
    assert [page for _, page in calls] == [2, 3]
    assert calls[0][0] == calls[1][0]
    assert not calls[0][0].parent.exists()


def test_empty_pdf_is_not_ready(monkeypatch):
    monkeypatch.setattr(parse, "_ocr_pdf_page", lambda *args: " \n")
    with pytest.raises(parse.UnsupportedFile, match="未识别到可检索文字"):
        parse.parse_bytes("blank.pdf", _pdf(""))


@pytest.mark.parametrize("error, message", [
    (FileNotFoundError(), "本地文字识别组件"),
    (subprocess.CalledProcessError(1, "tesseract", stderr=b"missing chi_sim"), "识别失败"),
    (subprocess.TimeoutExpired("tesseract", 60), "识别超时"),
], ids=["missing-program", "missing-language-or-bad-pdf", "timeout"])
@pytest.mark.parametrize("step", ["pdftoppm", "tesseract"])
def test_ocr_failure_cleans_temporary_files(monkeypatch, error, message, step):
    sources = []
    def run(command, **kwargs):
        if command[0] == "pdftoppm":
            sources.append(Path(command[-2]))
        assert kwargs["timeout"] <= 60
        assert kwargs["env"]["OMP_THREAD_LIMIT"] == "1"
        if command[0] == step:
            raise error
        return subprocess.CompletedProcess(command, 0, stdout=b"")
    monkeypatch.setattr(parse.subprocess, "run", run)
    with pytest.raises(parse.UnsupportedFile, match=message):
        parse.parse_bytes("scan.pdf", _pdf(""))
    assert sources and not sources[0].parent.exists()


def test_long_pdf_keeps_processing_after_ten_minutes(monkeypatch):
    import time

    elapsed = 0
    progress = []

    def run(command, **kwargs):
        nonlocal elapsed
        assert kwargs["timeout"] == 60
        elapsed += 3
        return subprocess.CompletedProcess(command, 0, stdout=b"Scanned text")

    monkeypatch.setattr(time, "monotonic", lambda: elapsed)
    monkeypatch.setattr(parse.subprocess, "run", run)
    pages = parse.parse_bytes("scan.pdf", _pdf(*([""] * 232)), progress=lambda *p: progress.append(p))
    assert elapsed > 600 and len(pages) == 232
    assert pages[-1] == (232, "Scanned text")
    assert progress[0] == ("ocr", 0, 232) and progress[-1] == ("ocr", 232, 232)


def _document(tmp_path, data):
    store = KBStore(str(tmp_path / "kb.db"))
    kb = store.create_collection(owner_user_id="u", name="扫描报告库")
    src = store.add_source(kb["id"], type="upload")
    file = tmp_path / "report.pdf"
    file.write_bytes(data)
    doc_id, _ = store.upsert_document(kb_id=kb["id"], source_id=src["id"],
                                    path="report.pdf", title="report.pdf", mtime=1,
                                    size=len(data), local_path=str(file))
    return store, kb["id"], doc_id


async def test_real_scanned_pdf_index_search_and_reindex(tmp_path):
    # CI 安装与镜像相同的程序和语言数据；这里不 skip，缺依赖就应失败。
    assert PdfReader(SCAN).pages[0].extract_text() == ""
    writer = PdfWriter()
    writer.append(io.BytesIO(_pdf("Native text before scan")))
    writer.add_blank_page(width=595, height=842)
    writer.append(SCAN)
    out = io.BytesIO()
    writer.write(out)
    store, kb_id, doc_id = _document(tmp_path, out.getvalue())
    try:
        indexer = Indexer(store)
        for _ in range(2):
            await indexer.process(store.get_document(doc_id))
            doc = store.get_document(doc_id)
            assert doc["status"] == "ready", doc["error"]
            assert doc["chunk_count"] == 2
            for query in ("营业收入", "revenue"):
                hits = store.search(kb_ids=[kb_id], query=query)
                assert hits and hits[0].meta["page"] == 3
            assert store.search(kb_ids=[kb_id], query="Native")[0].meta["page"] == 1
            store.set_document_status(doc_id, "pending")  # 现有手动重建入口的状态更新
    finally:
        store.close()


async def test_ocr_does_not_block_event_loop_and_failure_is_visible(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    def recognize(*args):
        entered.set()
        if not release.wait(timeout=3):
            raise AssertionError("event loop 在 OCR 结束前未能继续执行")
        raise parse.UnsupportedFile("PDF 第 1 页文字识别失败")
    monkeypatch.setattr(parse, "_ocr_pdf_page", recognize)
    store, _, doc_id = _document(tmp_path, _pdf(""))
    task = asyncio.create_task(Indexer(store).process(store.get_document(doc_id)))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        # 若 OCR 堵塞 event loop，此处到达前 recognize 就已超时失败。
        assert not task.done()
        release.set()
        await task
        doc = store.get_document(doc_id)
        assert doc["status"] == "failed" and "文字识别失败" in doc["error"]
        assert doc["chunk_count"] == 0
    finally:
        release.set()
        await task
        store.close()

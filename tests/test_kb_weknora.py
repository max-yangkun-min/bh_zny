"""WeKnora 适配器：respx 假服务器，覆盖探测 / 建库 / 上传（含 409 去重）/ 状态映射 / 检索 / 删除。"""

from __future__ import annotations

import httpx
import pytest
import respx

from blade_hub.kb.engines import get_engine
from blade_hub.kb.engines.probe import run_probe
from blade_hub.kb.engines.weknora import WeKnoraEngine, WeKnoraError

BASE = "http://wk.test"
CFG = {"base_url": BASE, "api_key": "sk-1"}


@pytest.fixture
def wk():
    with respx.mock(base_url=BASE + "/api/v1", assert_all_called=False) as m:
        yield m


def _ok(data, code=200):
    return httpx.Response(code, json={"success": True, "data": data})


def test_registered():
    e = get_engine("weknora")
    assert isinstance(e, WeKnoraEngine) and not e.caps.multi_kb_search and e.caps.doc_filter and not e.caps.hit_page


async def test_probe_checks_key_version_and_embedding(wk):
    e = WeKnoraEngine()
    wk.get("/system/capabilities").mock(return_value=httpx.Response(401))
    assert "api_key" in (await e.probe(CFG)).error
    wk.get("/system/capabilities").mock(return_value=httpx.Response(404))
    assert "版本过低" in (await e.probe(CFG)).error
    wk.get("/system/capabilities").mock(return_value=_ok({"edition": "lite", "capabilities": {}}))
    wk.get("/system/info").mock(return_value=httpx.Response(500))
    assert "system/info → 500" in (await e.probe(CFG)).error
    wk.get("/system/info").mock(return_value=_ok({"edition": "lite"}))
    assert "无法识别" in (await e.probe(CFG)).error
    wk.get("/system/info").mock(return_value=_ok({"version": "dev"}))
    assert "无法识别" in (await e.probe(CFG)).error
    wk.get("/system/info").mock(return_value=_ok({"version": "0.8.0rc1"}))
    assert "无法识别" in (await e.probe(CFG)).error  # 不是 SemVer 形态，不猜
    wk.get("/system/info").mock(return_value=_ok({"version": "0.8.0-rc-1"}))
    assert "0.8.0-rc-1 过低" in (await e.probe(CFG)).error  # 预发布标识里允许连字符：能解析，并按预发布低于 0.8.0
    wk.get("/system/info").mock(return_value=_ok({"version": "0.8.0-rc.1"}))
    assert "过低" in (await e.probe(CFG)).error  # 预发布版低于同号正式版
    wk.get("/system/info").mock(return_value=_ok({"version": "v0.7.9"}))
    assert "0.7.9 过低" in (await e.probe(CFG)).error
    wk.get("/system/info").mock(return_value=_ok({"version": "v0.8.1", "vector_store_engine": "pg"}))
    wk.get("/models").mock(return_value=httpx.Response(403))
    assert "embedding_model_id" in (await e.probe(CFG)).error
    wk.get("/models").mock(return_value=_ok([{"id": "m-llm", "type": "KnowledgeQA"}, {"id": "m-llm2", "type": "KnowledgeQA", "is_default": True}, {"id": "m-emb", "type": "Embedding"}]))
    r = await e.probe(CFG)
    assert r.ok and r.version == "v0.8.1"
    assert r.detail == {"edition": "lite", "vector_store": "pg", "embedding_model_id": "m-emb", "summary_model_id": "m-llm2"}
    # 受限 key 拿不到 /system/info：版本留空但不算失败
    wk.get("/system/info").mock(return_value=httpx.Response(403))
    r = await e.probe({**CFG, "embedding_model_id": "m-x"})
    assert r.ok and r.version == "" and r.detail["embedding_model_id"] == "m-x"
    # 拿到 X-API-Key 头，base_url 自动补 /api/v1
    assert wk.calls.last.request.headers["X-API-Key"] == "sk-1"


async def test_create_ingest_status_search_delete(wk):
    e = WeKnoraEngine()
    cfg = {**CFG, "embedding_model_id": "m-emb"}
    wk.get("/knowledge-bases").mock(return_value=_ok([{"id": "kb-0", "name": "other"}, {"id": "kb-1", "name": "blade-kb-u-n"}]))
    assert await e.find_kb(cfg, "blade-kb-u-n") == "kb-1"
    assert await e.find_kb(cfg, "nope") is None
    wk.get("/models").mock(return_value=httpx.Response(403))
    create = wk.post("/knowledge-bases").mock(return_value=_ok({"id": "kb-1"}, 201))
    assert await e.create_kb(cfg, "n", "d") == "kb-1"
    import json

    body = json.loads(create.calls.last.request.content)
    assert body["embedding_model_id"] == "m-emb" and "summary_model_id" not in body  # /models 403 → 拿不到就不带
    wk.get("/models").mock(return_value=_ok([{"id": "m-llm", "type": "KnowledgeQA"}]))
    await e.create_kb(cfg, "n", "d")
    assert json.loads(create.calls.last.request.content)["summary_model_id"] == "m-llm"
    await e.create_kb({**cfg, "summary_model_id": "m-x"}, "n", "d")
    assert json.loads(create.calls.last.request.content)["summary_model_id"] == "m-x"

    up = wk.post("/knowledge-bases/kb-1/knowledge/file").mock(return_value=_ok({"id": "k-1", "parse_status": "pending"}))
    kb = {"external_kb_id": "kb-1"}
    res = await e.ingest(cfg, kb, {"title": "a.md"}, b"# hi")
    assert res.status == "indexing" and res.external_doc_id == "k-1"
    body = up.calls.last.request.content
    assert b'name="channel"' in body and b"api" in body and b'filename="a.md"' in body
    # 平台 MD5 去重：409 带已有文档
    up.mock(return_value=httpx.Response(409, json={"success": False, "code": "duplicate_file", "data": {"id": "k-old"}}))
    res = await e.ingest(cfg, kb, {"title": "a.md"}, b"# hi")
    assert res.status == "indexing" and res.external_doc_id == "k-old" and res.error == "duplicate"
    # 超大文件本地就拒
    assert (await e.ingest(cfg, kb, {"title": "big"}, b"x" * (51 * 1024 * 1024))).status == "failed"

    st = wk.get("/knowledge/k-1")
    for remote, local in [("processing", "indexing"), ("finalizing", "ready"), ("completed", "ready"), ("cancelled", "failed")]:
        st.mock(return_value=_ok({"id": "k-1", "parse_status": remote}))
        assert (await e.doc_status(cfg, "kb-1", "k-1")).status == local
    st.mock(return_value=_ok({"id": "k-1", "parse_status": "failed", "error_message": "docreader down"}))
    d = await e.doc_status(cfg, "kb-1", "k-1")
    assert d.status == "failed" and d.error == "docreader down"
    st.mock(return_value=httpx.Response(404))
    assert (await e.doc_status(cfg, "kb-1", "k-1")).status == "failed"

    search = wk.post("/knowledge-bases/kb-1/hybrid-search").mock(return_value=_ok([
        {"id": "c1", "content": "琥珀色鲸落", "knowledge_id": "k-1", "chunk_index": 3, "knowledge_title": "a.md", "start_at": 120, "score": 0.0163},
        {"id": "c2", "content": "别的", "knowledge_id": "k-2", "chunk_index": 0, "score": 0.0159},
    ]))
    hits = await e.search(cfg, ["kb-1"], "鲸落", 5, external_doc_ids=["k-1", "k-2"])
    req = json.loads(search.calls.last.request.content)
    assert req == {"query_text": "鲸落", "match_count": 5, "knowledge_ids": ["k-1", "k-2"]}
    assert hits[0].chunk_id == "weknora:k-1:3" and hits[0].position == 120 and hits[0].raw_score == 0.0163
    assert [h.external_kb_id for h in hits] == ["kb-1", "kb-1"]
    hits = await e.search(cfg, ["kb-1"], "鲸落", 5)
    assert "knowledge_ids" not in json.loads(search.calls.last.request.content)
    with pytest.raises(ValueError):  # 多库由上层扇出
        await e.search(cfg, ["kb-1", "kb-2"], "x", 5)

    # 删文档是异步的：DELETE 200 后轮询到 404 才返回
    wk.delete("/knowledge/k-1").mock(return_value=_ok(None))
    st.mock(side_effect=[_ok({"id": "k-1", "parse_status": "deleting"}), httpx.Response(404)])
    import asyncio as _aio

    real_sleep = _aio.sleep
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("blade_hub.kb.engines.weknora.asyncio.sleep", lambda *_: real_sleep(0))
        await e.delete_doc(cfg, "kb-1", "k-1")
        assert st.call_count == 2 + 6  # 前面状态映射用了 6 次
        # 409 撞上正在删的：等一轮再传成功
        up.mock(side_effect=[
            httpx.Response(409, json={"success": False, "data": {"id": "k-old", "parse_status": "deleting"}}),
            _ok({"id": "k-new", "parse_status": "pending"}),
        ])
        res = await e.ingest(cfg, kb, {"title": "a.md"}, b"# hi")
        assert res.status == "indexing" and res.external_doc_id == "k-new"
        # 一直在删：放弃，failed 交给用户重试
        up.mock(return_value=httpx.Response(409, json={"success": False, "data": {"id": "k-old", "parse_status": "deleting"}}))
        assert (await e.ingest(cfg, kb, {"title": "a.md"}, b"# hi")).status == "failed"
        # 一直删不掉：报错而不是装成功
        mp.setattr("blade_hub.kb.engines.weknora._DELETE_WAIT_S", 0.01)
        st.mock(return_value=_ok({"id": "k-1", "parse_status": "deleting"}))
        with pytest.raises(WeKnoraError, match="仍存在"):
            await e.delete_doc(cfg, "kb-1", "k-1")
    wk.delete("/knowledge/k-1").mock(return_value=httpx.Response(404))
    st.mock(return_value=httpx.Response(404))
    await e.delete_doc(cfg, "kb-1", "k-1")  # 404 视为成功
    wk.delete("/knowledge-bases/kb-1").mock(return_value=httpx.Response(500, json={"message": "boom"}))
    with pytest.raises(WeKnoraError, match="boom"):
        await e.delete_kb(cfg, "kb-1")
    # 删库异步：DELETE 200 后等到 GET 404
    wk.delete("/knowledge-bases/kb-1").mock(return_value=_ok(None))
    getkb = wk.get("/knowledge-bases/kb-1").mock(side_effect=[_ok({"id": "kb-1"}), httpx.Response(404)])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("blade_hub.kb.engines.weknora.asyncio.sleep", lambda *_: real_sleep(0))
        await e.delete_kb(cfg, "kb-1")
        assert getkb.call_count == 2
        mp.setattr("blade_hub.kb.engines.weknora._DELETE_WAIT_S", 0.01)
        getkb.mock(return_value=_ok({"id": "kb-1"}))
        with pytest.raises(WeKnoraError, match="仍存在"):
            await e.delete_kb(cfg, "kb-1")


async def test_full_probe_against_fake_server(wk):
    """engines/probe.py 的全链路跑在 WeKnora 假服务器上：建临时库 → 传文本 → 轮询 → 检索 → 删库。"""
    wk.get("/system/capabilities").mock(return_value=_ok({"edition": "lite"}))
    wk.get("/system/info").mock(return_value=_ok({"version": "0.8.0"}))
    wk.get("/models").mock(return_value=httpx.Response(403))  # 受限 key：对话模型拿不到也不影响探测
    wk.post("/knowledge-bases").mock(return_value=_ok({"id": "kb-tmp"}, 201))
    wk.post("/knowledge-bases/kb-tmp/knowledge/file").mock(return_value=_ok({"id": "k-p", "parse_status": "pending"}))
    wk.get("/knowledge/k-p").mock(side_effect=[_ok({"id": "k-p", "parse_status": "processing"}), _ok({"id": "k-p", "parse_status": "finalizing"})])
    wk.post("/knowledge-bases/kb-tmp/hybrid-search").mock(return_value=_ok([{"content": "……琥珀色鲸落。", "knowledge_id": "k-p", "chunk_index": 0}]))
    deleted = wk.delete("/knowledge-bases/kb-tmp").mock(return_value=_ok(None))
    wk.get("/knowledge-bases/kb-tmp").mock(return_value=httpx.Response(404))
    import asyncio

    real = asyncio.sleep
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("blade_hub.kb.engines.probe.asyncio.sleep", lambda *_: real(0))
        r = await run_probe(WeKnoraEngine(), {**CFG, "embedding_model_id": "m"}, timeout=5)
    assert r.ok, r.error
    assert deleted.called

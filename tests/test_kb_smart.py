"""默认离线；真实中英文模型回归在 54 记录，单测覆盖存储与产品接线。"""

import asyncio

# 复用路由 fixture，与测试参数同名是 pytest 的正常注入方式。
# ruff: noqa: F811
import sqlite3
import threading
from array import array
from pathlib import Path

import pytest

from blade_hub.kb import embedding, pipeline
from blade_hub.kb.engines.local import LocalEngine
from blade_hub.kb.store import ChunkIn, KBStore
from tests.test_kb import api  # noqa: F401 — 复用真实路由/鉴权/索引 fixture


def vec(axis=0):
    values = [0.0] * 384
    values[axis] = 1.0
    return array("f", values).tobytes()


class FakeEmbedder:
    def check_files(self):
        pass

    def prepare_chunks(self, chunks):
        return chunks

    def encode(self, texts, *, query=False):
        return [vec(0 if query or "China" in text else 1) for text in texts]


@pytest.fixture
def model(monkeypatch):
    instance = FakeEmbedder()
    monkeypatch.setattr(embedding, "get_embedder", lambda: instance)
    return instance


def document(store, kb, path, chunks, vectors=None):
    source = store.get_or_create_source(kb["id"], "upload")
    did, _ = store.upsert_document(kb_id=kb["id"], source_id=source["id"], path=path, title=path, mtime=1, size=10)
    snapshot = store.claim(did)
    store.replace_chunks(did, kb["id"], chunks, snapshot=snapshot, embeddings=vectors)
    store.mark_ready(did, "hash")
    return did


def test_v7_upgrade_preserves_documents_and_keyword_default(tmp_path):
    path = tmp_path / "kb.db"
    store = KBStore(path)
    kb = store.create_collection(owner_user_id="alice", name="资料")
    did = document(store, kb, "report.txt", [ChunkIn(0, "Revenue increased")])
    store.close()
    with sqlite3.connect(path) as conn:
        for col in ("index_stage", "processed_pages", "total_pages"):
            conn.execute(f"ALTER TABLE kb_documents DROP COLUMN {col}")
        conn.execute("ALTER TABLE kb_collections DROP COLUMN retrieval_mode")
        conn.execute("ALTER TABLE kb_collections DROP COLUMN keyword_weight_percent")
        conn.execute("ALTER TABLE kb_collections DROP COLUMN semantic_rerank")
        conn.execute("UPDATE kb_meta SET value='7' WHERE key='schema_version'")
    store = KBStore(path)
    assert store.get_collection(kb["id"])["retrieval_mode"] == "keyword"
    assert store.get_document(did)["status"] == "ready"
    assert store.search(kb_ids=[kb["id"]], query="Revenue")[0].doc_id == did


def test_hybrid_filters_before_limit_and_vectors_follow_chunk_lifetime(tmp_path, model):
    store = KBStore(tmp_path / "kb.db")
    own = store.create_collection(owner_user_id="alice", name="自己的", retrieval_mode="smart")
    private = store.create_collection(owner_user_id="bob", name="别人的", retrieval_mode="smart")
    document(store, private, "private.txt", [ChunkIn(0, "China private strategy")], [vec()])
    target = document(store, own, "allowed/strategy.txt", [ChunkIn(0, "China policy " * 30, {"page": 18})], [vec()])
    other = document(store, own, "elsewhere.txt", [ChunkIn(0, "China excluded")], [vec()])
    assert store._keyword_search(kb_ids=[own["id"]], query="中国政策") == []
    hits = store.search(kb_ids=[own["id"]], query="中国政策", top_k=1, doc_ids=[target], path_prefix="allowed/")
    assert len(hits) == 1 and hits[0].doc_id == target and hits[0].meta["page"] == 18
    store.set_document_status(target, "source_missing")
    assert store.search(kb_ids=[own["id"]], query="中国政策", doc_ids=[target]) == []
    store.delete_document(other)
    assert store._read().execute("SELECT count(*) FROM kb_embeddings").fetchone()[0] == 2
    store.replace_chunks(target, own["id"], [ChunkIn(0, "Replacement")], embeddings=[vec(1)])
    assert store._read().execute("SELECT count(*) FROM kb_embeddings").fetchone()[0] == 2
    # 坏向量插入失败，原切片和原向量一起保留。
    with pytest.raises(sqlite3.IntegrityError):
        store.replace_chunks(target, own["id"], [ChunkIn(0, "Invalid")], embeddings=[b"bad"])
    assert store.list_chunks(target)[0][0]["text"] == "Replacement"
    store.delete_collection(own["id"])
    assert store._read().execute("SELECT count(*) FROM kb_embeddings").fetchone()[0] == 1


def test_keyword_never_loads_model_and_body_beats_repeated_headers(tmp_path, monkeypatch):
    monkeypatch.setattr(embedding, "get_embedder", lambda: pytest.fail("关键词库不加载模型"))
    store = KBStore(tmp_path / "kb.db")
    kb = store.create_collection(owner_user_id="u", name="关键词")
    did = document(store, kb, "defense strategy", [
        *[ChunkIn(i, "UNCLASSIFIED", {"page": i + 1}) for i in range(12)],
        ChunkIn(12, "Policy in the Indo-Pacific region. " * 30, {"page": 18}),
    ])
    hits = store.search(kb_ids=[kb["id"]], query="defense strategy", top_k=1, rerank=True)
    assert hits[0].doc_id == did and hits[0].meta["page"] == 18



def test_relevant_short_semantic_answer_is_not_excluded(tmp_path, model):
    store = KBStore(tmp_path / "kb.db")
    kb = store.create_collection(owner_user_id="u", name="简明回答", retrieval_mode="smart")
    did = document(store, kb, "policy.txt", [
        *[ChunkIn(i, "Unrelated long passage " * 20) for i in range(40)],
        ChunkIn(40, "China policy: deter conflict.", {"page": 21}),
    ], [vec(1)] * 40 + [vec(0)])
    hits = store.search(kb_ids=[kb["id"]], query="中国政策", top_k=1)
    assert hits[0].doc_id == did and hits[0].meta["page"] == 21
    assert store.search(kb_ids=[kb["id"]], query="   ") == []


async def test_create_switch_index_and_permission_paths(api, model):
    client, headers = api["c"], api["alice"]
    created = await client.post("/api/kb", json={
        "name": "智能库", "retrieval_mode": "smart", "semantic_rerank": True,
    }, headers=headers)
    assert created.status_code == 201 and created.json()["retrieval_mode"] == "smart"
    assert created.json()["semantic_rerank"] is True
    kid = created.json()["id"]
    assert (await client.post("/api/kb", json={"name": "非法", "retrieval_mode": "unknown"}, headers=headers)).status_code == 422
    upload = await client.post(f"/api/kb/{kid}/upload", files={"files": ("strategy.txt", b"China policy " * 40)}, headers=headers)
    assert upload.status_code == 202
    await api["drain"]()
    query = {"q": "中国政策", "top_k": 1, "kb_ids": [kid]}
    assert (await client.post("/api/kb/search", json=query, headers=headers)).json()["hits"]
    assert (await client.post("/api/kb/search", json=query, headers=api["bob"])).json()["hits"] == []
    assert (await client.patch(f"/api/kb/{kid}", json={"retrieval_mode": "keyword"}, headers=headers)).status_code == 200
    await api["drain"]()
    assert not (await client.post("/api/kb/search", json=query, headers=headers)).json()["hits"]
    assert api["store"]._read().execute("SELECT count(*) FROM kb_embeddings").fetchone()[0] == 0
    assert (await client.patch(f"/api/kb/{kid}", json={"retrieval_mode": "smart"}, headers=headers)).status_code == 200
    await api["drain"]()
    assert (await client.post(f"/api/kb/{kid}/search", json=query, headers=headers)).json()["hits"]


async def test_smart_keyword_weight_changes_rank_without_reindex(api, model, monkeypatch):
    client, headers, store = api["c"], api["alice"], api["store"]
    created = await client.post("/api/kb", json={
        "name": "加权检索", "retrieval_mode": "smart", "keyword_weight_percent": 70,
    }, headers=headers)
    assert created.status_code == 201 and created.json()["keyword_weight_percent"] == 70
    kid = created.json()["id"]
    url = f"/api/kb/{kid}"
    upload = await client.post(f"{url}/upload", files=[
        ("files", ("policy.txt", b"Domestic policy memo")),
        ("files", ("brief.txt", b"China policy memo")),
    ], headers=headers)
    assert upload.status_code == 202
    await api["drain"]()
    index = store._read().execute("SELECT chunk_id, embedding FROM kb_embeddings ORDER BY chunk_id").fetchall()
    monkeypatch.setattr(pipeline.Indexer, "kick", lambda _: pytest.fail("调整比例不应触发索引"))

    async def search(rerank=None):
        query = {"q": "policy", "top_k": 2, "kb_ids": [kid]}
        if rerank is not None:
            query["rerank"] = rerank
        result = await client.post("/api/kb/search", json=query, headers=headers)
        assert result.status_code == 200
        return result.json()["hits"]

    assert (await search())[0]["path"] == "policy.txt"
    assert (await search(rerank=True))[0]["path"] == "brief.txt"
    enabled = await client.patch(url, json={"semantic_rerank": True}, headers=headers)
    assert enabled.status_code == 200 and enabled.json()["semantic_rerank"] is True
    assert (await search())[0]["path"] == "brief.txt"
    assert (await search(rerank=False))[0]["path"] == "policy.txt"
    disabled = await client.patch(url, json={"semantic_rerank": False}, headers=headers)
    assert disabled.status_code == 200 and disabled.json()["semantic_rerank"] is False
    assert (await search())[0]["path"] == "policy.txt"
    for percent, first in [(30, "brief.txt"), (0, "brief.txt"), (100, "policy.txt"), (None, "policy.txt")]:
        changed = await client.patch(url, json={"keyword_weight_percent": percent}, headers=headers)
        assert changed.status_code == 200 and changed.json()["keyword_weight_percent"] == percent
        detail = (await client.get(url, headers=headers)).json()
        assert detail["keyword_weight_percent"] == percent and detail["status"]["ready"] == 2
        hits = await search()
        assert hits[0]["path"] == first
        if percent == 100:
            assert await search(rerank=True) == hits
        if percent is None:
            assert hits[0]["score"] == pytest.approx(1 / 61 + 1 / 62)
    assert store._read().execute("SELECT chunk_id, embedding FROM kb_embeddings ORDER BY chunk_id").fetchall() == index
    for invalid in (-1, 101, 33.3, True):
        assert (await client.patch(url, json={"keyword_weight_percent": invalid}, headers=headers)).status_code == 422


async def test_smart_settings_stay_consistent_across_mode_and_weight_changes(api, model):
    client, headers = api["c"], api["alice"]
    created = await client.post("/api/kb", json={
        "name": "设置一致", "retrieval_mode": "smart", "keyword_weight_percent": 70, "semantic_rerank": True,
    }, headers=headers)
    assert created.status_code == 201
    url = f"/api/kb/{created.json()['id']}"

    # 切回关键词：两项智能检索设置一并清掉，响应原样回写也能保存
    switched = await client.patch(url, json={"retrieval_mode": "keyword"}, headers=headers)
    assert switched.status_code == 200
    body = switched.json()
    assert body["keyword_weight_percent"] is None and body["semantic_rerank"] is False
    resend = {k: body[k] for k in ("retrieval_mode", "keyword_weight_percent", "semantic_rerank")}
    assert (await client.patch(url, json=resend, headers=headers)).status_code == 200

    # 关键词占 100% 时重排不会执行，按关闭保存（建库和修改都一样）
    back = await client.patch(url, json={"retrieval_mode": "smart", "semantic_rerank": True}, headers=headers)
    assert back.status_code == 200 and back.json()["semantic_rerank"] is True
    full_keyword = await client.patch(url, json={"keyword_weight_percent": 100}, headers=headers)
    assert full_keyword.status_code == 200 and full_keyword.json()["semantic_rerank"] is False
    still_off = await client.patch(url, json={"semantic_rerank": True}, headers=headers)
    assert still_off.status_code == 200 and still_off.json()["semantic_rerank"] is False
    created_full = await client.post("/api/kb", json={
        "name": "全关键词", "retrieval_mode": "smart", "keyword_weight_percent": 100, "semantic_rerank": True,
    }, headers=headers)
    assert created_full.status_code == 201 and created_full.json()["semantic_rerank"] is False

    # 改名之类的请求不碰检索设置
    tuned = await client.patch(url, json={"keyword_weight_percent": 60, "semantic_rerank": True}, headers=headers)
    assert tuned.status_code == 200 and tuned.json()["semantic_rerank"] is True
    renamed = await client.patch(url, json={"name": "改个名"}, headers=headers)
    assert renamed.status_code == 200
    assert renamed.json()["keyword_weight_percent"] == 60 and renamed.json()["semantic_rerank"] is True

    # 开关只接受真正的布尔值
    for invalid in ("yes", 1, "true"):
        assert (await client.patch(url, json={"semantic_rerank": invalid}, headers=headers)).status_code == 422
        assert (await client.post("/api/kb", json={
            "name": f"非法{invalid}", "retrieval_mode": "smart", "semantic_rerank": invalid,
        }, headers=headers)).status_code == 422
        assert (await client.post("/api/kb/search", json={"q": "x", "rerank": invalid}, headers=headers)).status_code == 422


async def test_legacy_inconsistent_settings_are_returned_as_effective_values(api, model):
    """2610 保存的库可能留着不生效的组合，读出来按实际生效值返回，原样回写也能保存。"""
    client, headers, store = api["c"], api["alice"], api["store"]
    keyword = (await client.post("/api/kb", json={"name": "旧关键词库"}, headers=headers)).json()
    full = (await client.post("/api/kb", json={"name": "旧全关键词库", "retrieval_mode": "smart"}, headers=headers)).json()
    store.update_collection(keyword["id"], keyword_weight_percent=70, semantic_rerank=True)
    store.update_collection(full["id"], keyword_weight_percent=100, semantic_rerank=True)

    listed = {kb["id"]: kb for kb in (await client.get("/api/kb", headers=headers)).json()}
    for kid, weight in ((keyword["id"], None), (full["id"], 100)):
        detail = (await client.get(f"/api/kb/{kid}", headers=headers)).json()
        for view in (detail, listed[kid]):
            assert view["keyword_weight_percent"] == weight and view["semantic_rerank"] is False
        resend = {k: detail[k] for k in ("retrieval_mode", "keyword_weight_percent", "semantic_rerank")}
        assert (await client.patch(f"/api/kb/{kid}", json=resend, headers=headers)).status_code == 200

    # 不生效的旧值不会因为这次保存重新生效
    store.update_collection(keyword["id"], keyword_weight_percent=70, semantic_rerank=True)
    store.update_collection(full["id"], keyword_weight_percent=100, semantic_rerank=True)
    to_smart = await client.patch(f"/api/kb/{keyword['id']}", json={"retrieval_mode": "smart"}, headers=headers)
    assert to_smart.json()["keyword_weight_percent"] is None and to_smart.json()["semantic_rerank"] is False
    lowered = await client.patch(f"/api/kb/{full['id']}", json={"keyword_weight_percent": 60}, headers=headers)
    assert lowered.json()["keyword_weight_percent"] == 60 and lowered.json()["semantic_rerank"] is False
    assert store.get_collection(full["id"])["semantic_rerank"] in (0, False)

    # 只传 null 的模式/重排等于没传，不清库里的值
    store.update_collection(full["id"], keyword_weight_percent=60, semantic_rerank=True)
    for body in ({"retrieval_mode": None}, {"semantic_rerank": None}):
        assert (await client.patch(f"/api/kb/{full['id']}", json=body, headers=headers)).status_code == 200
        row = store.get_collection(full["id"])
        assert row["keyword_weight_percent"] == 60 and row["semantic_rerank"] in (1, True)


def test_rerank_scores_bm25_candidates_outside_vector_window(tmp_path, model):
    store = KBStore(tmp_path / "kb.db")
    kb = store.create_collection(
        owner_user_id="u", name="语义重排", retrieval_mode="smart", keyword_weight_percent=70,
    )
    weak = document(store, kb, "policy.txt", [ChunkIn(0, "Domestic policy memo")], [vec(2)])
    strong_vector = array("f", [0.8, 0.6] + [0.0] * 382).tobytes()
    strong = document(store, kb, "brief.txt", [ChunkIn(0, "China policy memo")], [strong_vector])
    document(store, kb, "other.txt", [ChunkIn(i, "Other content") for i in range(48)], [vec()] * 48)

    options = {"kb_ids": [kb["id"]], "query": "policy", "top_k": 12}
    fused = store.search(**options)
    reranked = store.search(**options, rerank=True)
    assert [hit.doc_id for hit in fused[:2]] == [weak, strong]
    assert [hit.doc_id for hit in reranked[-2:]] == [strong, weak]
    assert {hit.chunk_id: hit.score for hit in reranked} == {hit.chunk_id: hit.score for hit in fused}


async def test_missing_model_is_actionable_and_index_failure_is_not_ready(api, monkeypatch):
    missing = embedding.Embedder(Path(api["store"].path).parent / "missing")
    monkeypatch.setattr(embedding, "get_embedder", lambda: missing)
    response = await api["c"].post("/api/kb", json={"name": "缺模型", "retrieval_mode": "smart"}, headers=api["alice"])
    assert response.status_code == 503 and "关键词检索" in response.json()["detail"]
    store = api["store"]
    kb = store.create_collection(owner_user_id=api["alice_id"], name="故障库", retrieval_mode="smart")
    path = Path(store.path).parent / "source.txt"
    path.write_text("China strategy")
    source = store.get_or_create_source(kb["id"], "upload")
    did, _ = store.upsert_document(kb_id=kb["id"], source_id=source["id"], path="source.txt", title="source", local_path=str(path), mtime=1, size=14)
    await pipeline.Indexer(store).process(store.get_document(did))
    assert store.get_document(did)["status"] == "failed"
    assert store._read().execute("SELECT count(*) FROM kb_embeddings").fetchone()[0] == 0


async def test_inference_does_not_block_event_loop(tmp_path, monkeypatch):
    started, release = threading.Event(), threading.Event()

    class SlowModel(FakeEmbedder):
        def encode(self, texts, *, query=False):
            started.set()
            assert release.wait(5)
            return super().encode(texts, query=query)

    monkeypatch.setattr(embedding, "get_embedder", lambda: SlowModel())
    store = KBStore(tmp_path / "kb.db")
    kb = store.create_collection(owner_user_id="u", name="智能", retrieval_mode="smart")
    source = store.get_or_create_source(kb["id"], "upload")
    did, _ = store.upsert_document(kb_id=kb["id"], source_id=source["id"], path="strategy.txt", title="strategy", mtime=1, size=12)
    snapshot = store.claim(did)
    task = asyncio.create_task(LocalEngine(lambda: store).ingest({}, kb, snapshot, b"China policy"))
    try:
        assert await asyncio.wait_for(asyncio.to_thread(started.wait, 3), timeout=4)
        # 推理仍在等待，但协程和数据库读可继续执行。
        assert not task.done()
        assert await asyncio.to_thread(store.get_collection, kb["id"])
    finally:
        release.set()
    assert (await task).status == "ready"

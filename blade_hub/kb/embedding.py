"""Embedding / Rerank 提供方。

- ``local``：进程内 fastembed（ONNX，CPU），默认 bge-base-zh；权重随镜像预置。
- ``openai_compatible``：外部 ``/v1/embeddings``（vLLM / ollama / 网关）。
- ``none``：无向量，只 BM25。

模型重活跑在线程里（``asyncio.to_thread``），别堵事件循环。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Protocol, Sequence

import httpx

from ..config import settings

logger = logging.getLogger(__name__)


class Embedder(Protocol):
    name: str

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class NoneEmbedder:
    name = "none"

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return []


class OpenAICompatibleEmbedder:
    def __init__(self, base_url: str, model: str, api_key: str = "", timeout: float = 60.0):
        self.name = model
        self._url = base_url.rstrip("/") + "/embeddings"
        self._model = model
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._timeout = timeout

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        out: list[list[float]] = []
        async with httpx.AsyncClient(timeout=self._timeout, headers=self._headers) as client:
            for start in range(0, len(texts), 64):
                part = list(texts[start : start + 64])
                resp = await client.post(self._url, json={"model": self._model, "input": part})
                resp.raise_for_status()
                data = sorted(resp.json()["data"], key=lambda d: d.get("index", 0))
                out.extend([list(map(float, d["embedding"])) for d in data])
        return out


class LocalEmbedder:
    """fastembed 懒加载：首次调用才加载 ONNX（几秒），失败则整体退化为 none。"""

    def __init__(self, model: str):
        self.name = model
        self._model_name = model
        self._model = None
        self._lock = asyncio.Lock()

    def _load(self):
        from fastembed import TextEmbedding  # type: ignore

        return TextEmbedding(model_name=self._model_name)

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        async with self._lock:
            if self._model is None:
                self._model = await asyncio.to_thread(self._load)

        def _run():
            return [list(map(float, v)) for v in self._model.embed(list(texts), batch_size=32)]  # type: ignore[union-attr]

        return await asyncio.to_thread(_run)


class LocalReranker:
    def __init__(self, model: str):
        self.name = model
        self._model_name = model
        self._model = None
        self._lock = asyncio.Lock()

    def _load(self):
        from fastembed.rerank.cross_encoder import TextCrossEncoder  # type: ignore

        return TextCrossEncoder(model_name=self._model_name)

    async def rerank(self, query: str, docs: Sequence[str]) -> list[float]:
        if not docs:
            return []
        async with self._lock:
            if self._model is None:
                self._model = await asyncio.to_thread(self._load)

        def _run():
            return [float(s) for s in self._model.rerank(query, list(docs))]  # type: ignore[union-attr]

        return await asyncio.to_thread(_run)


_embedder: Embedder | None = None
_reranker: LocalReranker | None = None
_embed_failed = False


def build_embedder() -> Embedder:
    provider = (settings.embedding_provider or "none").strip().lower()
    if provider == "openai_compatible" and settings.embedding_base_url.strip():
        return OpenAICompatibleEmbedder(
            settings.embedding_base_url, settings.embedding_model, settings.embedding_api_key
        )
    if provider == "local":
        try:
            import fastembed  # noqa: F401
        except Exception:
            logger.warning("EMBEDDING_PROVIDER=local 但未安装 fastembed：知识库只有 BM25 检索")
            return NoneEmbedder()
        return LocalEmbedder(settings.embedding_model)
    return NoneEmbedder()


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        _embedder = build_embedder()
    return _embedder


def set_embedder(e: Embedder | None) -> None:
    """测试注入。"""
    global _embedder, _embed_failed
    _embedder = e
    _embed_failed = False


async def safe_embed(texts: Sequence[str]) -> list[list[float]] | None:
    """embedding 挂了不阻塞索引：记一次错、退化成只 BM25（返回 None）。"""
    global _embed_failed
    e = get_embedder()
    if isinstance(e, NoneEmbedder):
        return None
    try:
        vecs = await e.embed(texts)
        _embed_failed = False
        return vecs or None
    except Exception as exc:
        if not _embed_failed:
            logger.exception("embedding 失败，本轮只建 BM25 索引: %s", exc)
        _embed_failed = True
        return None


def get_reranker() -> LocalReranker | None:
    global _reranker
    if not settings.rerank_enabled:
        return None
    if _reranker is None:
        try:
            import fastembed  # noqa: F401
        except Exception:
            logger.warning("RERANK_ENABLED 但未安装 fastembed：跳过 rerank")
            return None
        _reranker = LocalReranker(settings.rerank_model)
    return _reranker


def set_reranker(r: LocalReranker | None) -> None:
    global _reranker
    _reranker = r

import logging
import threading

import numpy as np

from ..embeddings.base import EmbeddingProvider
from .document import SearchDocument

logger = logging.getLogger(__name__)


def _document_text(document: SearchDocument) -> str:
    return document.text


class EmbeddingSearch:
    def __init__(self, provider: EmbeddingProvider) -> None:
        self._provider = provider
        self._doc_ids: list[str] = []
        self._id_to_idx: dict[str, int] = {}
        self._embeddings: np.ndarray | None = None
        self._lock = threading.Lock()

    def rebuild(self, documents: list[SearchDocument]) -> None:
        if not documents:
            with self._lock:
                self._doc_ids = []
                self._id_to_idx = {}
                self._embeddings = None
            return
        ids = [doc.id for doc in documents]
        texts = [_document_text(doc) for doc in documents]
        embeddings = self._provider.encode(texts)
        with self._lock:
            self._doc_ids = ids
            self._id_to_idx = {doc_id: i for i, doc_id in enumerate(ids)}
            self._embeddings = embeddings
        logger.info("Embedding index rebuilt with %d documents", len(documents))

    def upsert(self, document: SearchDocument) -> None:
        """Encode a single document and insert or replace it in the index."""
        text = _document_text(document)
        # Encode outside lock to avoid blocking searches during API call
        vec = self._provider.encode([text])
        with self._lock:
            idx = self._id_to_idx.get(document.id)
            if idx is not None:
                # Replace existing row
                self._embeddings[idx] = vec[0]
            else:
                # Append new row
                if self._embeddings is not None:
                    self._embeddings = np.vstack([self._embeddings, vec])
                else:
                    self._embeddings = vec
                self._doc_ids.append(document.id)
                self._id_to_idx[document.id] = len(self._doc_ids) - 1
        logger.info("Embedding upsert: %s", document.id)

    def remove(self, doc_id: str) -> None:
        """Remove a document from the embedding index."""
        with self._lock:
            idx = self._id_to_idx.get(doc_id)
            if idx is None:
                return
            self._embeddings = np.delete(self._embeddings, idx, axis=0)
            self._doc_ids.pop(idx)
            # Rebuild idx mapping after deletion
            self._id_to_idx = {stored_doc_id: i for i, stored_doc_id in enumerate(self._doc_ids)}
            if len(self._doc_ids) == 0:
                self._embeddings = None
        logger.info("Embedding remove: %s", doc_id)

    def _snapshot(self) -> tuple[list[str], np.ndarray | None]:
        """Return a consistent snapshot of (doc_ids, embeddings) under the lock."""
        with self._lock:
            return list(self._doc_ids), self._embeddings

    def find_similar(
        self, text: str, exclude_id: str | set[str] | None = None, threshold: float = 0.9
    ) -> list[tuple[str, float]]:
        """Return [(doc_id, score), ...] for documents above the similarity threshold.

        `exclude_id` can be a single doc_id or a set of doc_ids to skip.
        """
        doc_ids, embeddings = self._snapshot()
        if embeddings is None or not doc_ids:
            logger.debug("find_similar: no embeddings or empty index")
            return []

        if isinstance(exclude_id, str):
            excludes: set[str] = {exclude_id}
        elif exclude_id is None:
            excludes = set()
        else:
            excludes = set(exclude_id)

        query_vec = self._provider.encode([text])
        norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
        norms = np.where(norms == 0, 1, norms)
        normed = embeddings / norms

        q_norm = np.linalg.norm(query_vec)
        if q_norm > 0:
            query_vec = query_vec / q_norm

        scores = (normed @ query_vec.T).flatten()

        # Log top-5 scores for debugging
        top_indices = np.argsort(scores)[::-1][:5]
        for idx in top_indices:
            doc_id = doc_ids[idx]
            if doc_id in excludes:
                continue
            logger.debug("find_similar: %s -> %.4f (threshold=%.2f)", doc_id, scores[idx], threshold)

        results: list[tuple[str, float]] = []
        for i, doc_id in enumerate(doc_ids):
            if doc_id in excludes:
                continue
            if scores[i] >= threshold:
                results.append((doc_id, float(scores[i])))

        results.sort(key=lambda x: x[1], reverse=True)
        logger.debug("find_similar: %d results above threshold %.2f", len(results), threshold)
        return results

    # #60: Return only top_k instead of all
    def search(self, query: str, top_k: int | None = 10) -> dict[str, float]:
        doc_ids, embeddings = self._snapshot()
        if embeddings is None or not doc_ids:
            logger.debug("Embedding search: empty index")
            return {}

        query_vec = self._provider.encode([query])
        norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
        norms = np.where(norms == 0, 1, norms)
        normed = embeddings / norms

        q_norm = np.linalg.norm(query_vec)
        if q_norm > 0:
            query_vec = query_vec / q_norm

        scores = (normed @ query_vec.T).flatten()

        # Only return top_k results instead of all
        if top_k is not None and len(scores) > top_k:
            top_indices = np.argpartition(scores, -top_k)[-top_k:]
            return {
                doc_ids[i]: float(scores[i])
                for i in top_indices
            }

        return {
            doc_ids[i]: float(scores[i])
            for i in range(len(doc_ids))
        }

import logging
import threading

import numpy as np

from ..embeddings.base import EmbeddingProvider
from ..models import SkillInfo

logger = logging.getLogger(__name__)


def _skill_text(s: SkillInfo) -> str:
    """Build the text representation used for embedding a skill."""
    return f"{s.name} {s.description} {s.content[:200]}"


class EmbeddingSearch:
    def __init__(self, provider: EmbeddingProvider) -> None:
        self._provider = provider
        self._skill_ids: list[str] = []
        self._id_to_idx: dict[str, int] = {}
        self._embeddings: np.ndarray | None = None
        self._lock = threading.Lock()

    def rebuild(self, skills: list[SkillInfo]) -> None:
        if not skills:
            with self._lock:
                self._skill_ids = []
                self._id_to_idx = {}
                self._embeddings = None
            return
        ids = [s.id for s in skills]
        texts = [_skill_text(s) for s in skills]
        embeddings = self._provider.encode(texts)
        with self._lock:
            self._skill_ids = ids
            self._id_to_idx = {sid: i for i, sid in enumerate(ids)}
            self._embeddings = embeddings
        logger.info("Embedding index rebuilt with %d skills", len(skills))

    def upsert(self, skill: SkillInfo) -> None:
        """Encode a single skill and insert or replace it in the index."""
        text = _skill_text(skill)
        # Encode outside lock to avoid blocking searches during API call
        vec = self._provider.encode([text])
        with self._lock:
            idx = self._id_to_idx.get(skill.id)
            if idx is not None:
                # Replace existing row
                self._embeddings[idx] = vec[0]
            else:
                # Append new row
                if self._embeddings is not None:
                    self._embeddings = np.vstack([self._embeddings, vec])
                else:
                    self._embeddings = vec
                self._skill_ids.append(skill.id)
                self._id_to_idx[skill.id] = len(self._skill_ids) - 1
        logger.info("Embedding upsert: %s", skill.id)

    def remove(self, skill_id: str) -> None:
        """Remove a skill from the embedding index."""
        with self._lock:
            idx = self._id_to_idx.get(skill_id)
            if idx is None:
                return
            self._embeddings = np.delete(self._embeddings, idx, axis=0)
            self._skill_ids.pop(idx)
            # Rebuild idx mapping after deletion
            self._id_to_idx = {sid: i for i, sid in enumerate(self._skill_ids)}
            if len(self._skill_ids) == 0:
                self._embeddings = None
        logger.info("Embedding remove: %s", skill_id)

    def _snapshot(self) -> tuple[list[str], np.ndarray | None]:
        """Return a consistent snapshot of (skill_ids, embeddings) under the lock."""
        with self._lock:
            return list(self._skill_ids), self._embeddings

    def find_similar(
        self, text: str, exclude_id: str | None = None, threshold: float = 0.9
    ) -> list[tuple[str, float]]:
        """Return [(skill_id, score), ...] for skills above the similarity threshold."""
        skill_ids, embeddings = self._snapshot()
        if embeddings is None or not skill_ids:
            logger.debug("find_similar: no embeddings or empty index")
            return []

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
            sid = skill_ids[idx]
            if sid == exclude_id:
                continue
            logger.debug("find_similar: %s -> %.4f (threshold=%.2f)", sid, scores[idx], threshold)

        results: list[tuple[str, float]] = []
        for i, skill_id in enumerate(skill_ids):
            if skill_id == exclude_id:
                continue
            if scores[i] >= threshold:
                results.append((skill_id, float(scores[i])))

        results.sort(key=lambda x: x[1], reverse=True)
        logger.debug("find_similar: %d results above threshold %.2f", len(results), threshold)
        return results

    # #60: Return only top_k instead of all
    def search(self, query: str, top_k: int | None = 10) -> dict[str, float]:
        skill_ids, embeddings = self._snapshot()
        if embeddings is None or not skill_ids:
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
                skill_ids[i]: float(scores[i])
                for i in top_indices
            }

        return {
            skill_ids[i]: float(scores[i])
            for i in range(len(skill_ids))
        }

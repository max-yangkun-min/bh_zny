import logging

import numpy as np

from ..embeddings.base import EmbeddingProvider
from ..models import SkillInfo

logger = logging.getLogger(__name__)


class EmbeddingSearch:
    def __init__(self, provider: EmbeddingProvider) -> None:
        self._provider = provider
        self._skill_ids: list[str] = []
        self._embeddings: np.ndarray | None = None

    def rebuild(self, skills: list[SkillInfo]) -> None:
        self._skill_ids = [s.id for s in skills]
        if not skills:
            self._embeddings = None
            return
        # #62: Include content snippet for better semantic matching
        texts = [f"{s.name} {s.description} {s.content[:200]}" for s in skills]
        self._embeddings = self._provider.encode(texts)
        logger.info("Embedding index rebuilt with %d skills", len(skills))

    def find_similar(
        self, text: str, exclude_id: str | None = None, threshold: float = 0.9
    ) -> list[tuple[str, float]]:
        """Return [(skill_id, score), ...] for skills above the similarity threshold."""
        if self._embeddings is None or not self._skill_ids:
            logger.debug("find_similar: no embeddings or empty index")
            return []

        query_vec = self._provider.encode([text])
        norms = np.linalg.norm(self._embeddings, axis=1, keepdims=True)
        norms = np.where(norms == 0, 1, norms)
        normed = self._embeddings / norms

        q_norm = np.linalg.norm(query_vec)
        if q_norm > 0:
            query_vec = query_vec / q_norm

        scores = (normed @ query_vec.T).flatten()

        # Log top-5 scores for debugging
        top_indices = np.argsort(scores)[::-1][:5]
        for idx in top_indices:
            sid = self._skill_ids[idx]
            if sid == exclude_id:
                continue
            logger.debug("find_similar: %s -> %.4f (threshold=%.2f)", sid, scores[idx], threshold)

        results: list[tuple[str, float]] = []
        for i, skill_id in enumerate(self._skill_ids):
            if skill_id == exclude_id:
                continue
            if scores[i] >= threshold:
                results.append((skill_id, float(scores[i])))

        results.sort(key=lambda x: x[1], reverse=True)
        logger.debug("find_similar: %d results above threshold %.2f", len(results), threshold)
        return results

    # #60: Return only top_k instead of all
    def search(self, query: str, top_k: int | None = 10) -> dict[str, float]:
        if self._embeddings is None or not self._skill_ids:
            return {}

        query_vec = self._provider.encode([query])
        norms = np.linalg.norm(self._embeddings, axis=1, keepdims=True)
        norms = np.where(norms == 0, 1, norms)
        normed = self._embeddings / norms

        q_norm = np.linalg.norm(query_vec)
        if q_norm > 0:
            query_vec = query_vec / q_norm

        scores = (normed @ query_vec.T).flatten()

        # Only return top_k results instead of all
        if top_k is not None and len(scores) > top_k:
            top_indices = np.argpartition(scores, -top_k)[-top_k:]
            return {
                self._skill_ids[i]: float(scores[i])
                for i in top_indices
            }

        return {
            self._skill_ids[i]: float(scores[i])
            for i in range(len(self._skill_ids))
        }

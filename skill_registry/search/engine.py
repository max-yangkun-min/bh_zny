import logging
import threading

from ..config import settings
from ..models import SearchResult, SkillInfo
from ..registry import ChangeEvent, ChangeType
from .bm25 import BM25Search
from .embedding import EmbeddingSearch

logger = logging.getLogger(__name__)


# #58: Better normalization — don't collapse single results to 1.0
def _normalize(scores: dict[str, float]) -> dict[str, float]:
    if not scores:
        return {}
    max_s = max(scores.values())
    min_s = min(scores.values())
    rng = max_s - min_s
    if rng == 0:
        # All same score: use a moderate fixed value instead of 1.0
        # This prevents a single result from always getting score 1.0
        if max_s > 0:
            return {k: 0.5 for k in scores}
        return {k: 0.0 for k in scores}
    return {k: (v - min_s) / rng for k, v in scores.items()}


class SearchEngine:
    def __init__(self) -> None:
        self._bm25 = BM25Search()
        self._embedding: EmbeddingSearch | None = None
        self._skills: dict[str, SkillInfo] = {}
        self._update_lock = threading.Lock()

    def init_embedding(self) -> None:
        provider_type = settings.embedding_provider
        if provider_type == "none":
            return

        try:
            if provider_type == "local":
                from ..embeddings.local import LocalEmbeddingProvider
                provider = LocalEmbeddingProvider(settings.embedding_model)
            elif provider_type == "openai":
                from ..embeddings.openai import OpenAIEmbeddingProvider
                provider = OpenAIEmbeddingProvider(
                    api_key=settings.openai_api_key,
                    model=settings.openai_embedding_model,
                    base_url=settings.openai_base_url,
                )
            else:
                logger.warning("Unknown embedding provider: %s", provider_type)
                return
            self._embedding = EmbeddingSearch(provider)
            logger.info("Embedding search enabled: %s", provider_type)
        except Exception:
            logger.warning("Failed to init embedding provider, falling back to BM25 only", exc_info=True)

    def rebuild(self, skills: dict[str, SkillInfo] | None = None) -> None:
        if skills is not None:
            # #38: Store our own copy
            self._skills = dict(skills)
        skill_list = list(self._skills.values())
        self._bm25.rebuild(skill_list)
        if self._embedding:
            try:
                self._embedding.rebuild(skill_list)
            except Exception:
                logger.warning("Embedding rebuild failed", exc_info=True)

    def update(self, event: ChangeEvent, skills: dict[str, SkillInfo] | None = None) -> None:
        """Handle a change event with incremental embedding when possible."""
        with self._update_lock:
            # Always refresh our skills snapshot
            if skills is not None:
                self._skills = dict(skills)

            # Full rebuild path: FULL event, incremental disabled, or no embedding
            if (
                event.type == ChangeType.FULL
                or not settings.incremental_embedding
                or not self._embedding
            ):
                logger.debug("Search update: full rebuild (event=%s)", event.type.value)
                self.rebuild()
                return

            # Incremental path: update _skills dict, BM25 full rebuild, embedding incremental
            if event.type == ChangeType.UPSERT and event.skill:
                self._skills[event.skill.id] = event.skill
            elif event.type == ChangeType.REMOVE and event.skill_id:
                self._skills.pop(event.skill_id, None)

            logger.debug("Search update: incremental %s for %s", event.type.value, event.skill_id)
            # BM25 is cheap — always full rebuild
            self._bm25.rebuild(list(self._skills.values()))

            # Embedding incremental with fallback
            try:
                if event.type == ChangeType.UPSERT and event.skill:
                    self._embedding.upsert(event.skill)
                elif event.type == ChangeType.REMOVE and event.skill_id:
                    self._embedding.remove(event.skill_id)
            except Exception:
                logger.warning("Incremental embedding update failed, falling back to full rebuild", exc_info=True)
                try:
                    self._embedding.rebuild(list(self._skills.values()))
                except Exception:
                    logger.warning("Embedding full rebuild also failed", exc_info=True)

    def check_similarity(
        self, text: str, exclude_id: str | None = None
    ) -> list[tuple[str, float]]:
        """Return similar skills above the configured threshold. Empty list if no embedding."""
        threshold = settings.similarity_threshold
        logger.debug("check_similarity: text=%r, exclude_id=%s, threshold=%s, embedding=%s",
                      text[:80], exclude_id, threshold, self._embedding is not None)
        if threshold <= 0 or not self._embedding:
            logger.debug("check_similarity: skipped (threshold<=0 or no embedding)")
            return []
        try:
            results = self._embedding.find_similar(text, exclude_id=exclude_id, threshold=threshold)
            logger.info("check_similarity: text=%r, exclude_id=%s, threshold=%s, matches=%d %s",
                        text[:80], exclude_id, threshold, len(results),
                        [(sid, round(score, 4)) for sid, score in results])
            return results
        except Exception:
            # #63: Configurable failure policy
            logger.warning("Similarity check failed", exc_info=True)
            if settings.similarity_check_strict:
                raise
            return []

    def search(self, query: str, top_k: int = 10, candidates: set[str] | None = None) -> list[SearchResult]:
        # Always fetch all scores to avoid truncation inaccuracy, then filter by candidates if specified
        bm25_scores = self._bm25.search(query, top_k=None)
        if candidates is not None:
            bm25_scores = {k: v for k, v in bm25_scores.items() if k in candidates}
        bm25_norm = _normalize(bm25_scores)

        if self._embedding:
            try:
                emb_scores = self._embedding.search(query, top_k=None)
                if candidates is not None:
                    emb_scores = {k: v for k, v in emb_scores.items() if k in candidates}
                emb_norm = _normalize(emb_scores)
            except Exception:
                logger.warning("Embedding search failed", exc_info=True)
                emb_norm = {}
        else:
            emb_norm = {}

        # Merge scores — #57: Use normalized weights
        all_ids = set(bm25_norm) | set(emb_norm)
        merged: dict[str, float] = {}

        if emb_norm:
            bw, ew = settings.normalized_weights()
        else:
            bw, ew = 1.0, 0.0

        for sid in all_ids:
            merged[sid] = bw * bm25_norm.get(sid, 0.0) + ew * emb_norm.get(sid, 0.0)

        sorted_ids = sorted(merged, key=lambda x: merged[x], reverse=True)[:top_k]

        results = []
        for sid in sorted_ids:
            skill = self._skills.get(sid)
            if skill:
                results.append(SearchResult(
                    id=skill.id,
                    name=skill.name,
                    description=skill.description,
                    score=round(merged[sid], 4),
                ))
        logger.debug("Search: q=%r top_k=%d results=%d", query, top_k, len(results))
        return results

    @property
    def embedding_ready(self) -> bool:
        return self._embedding is not None


search_engine = SearchEngine()

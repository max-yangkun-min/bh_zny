import logging
import threading

from ..config import settings
from ..models import SearchResult, SkillInfo
from ..registry import ChangeEvent, ChangeType
from .bm25 import BM25Search
from .document import SearchDocument, skill_document_id, skill_to_document
from .embedding import EmbeddingSearch

logger = logging.getLogger(__name__)

_TOOL_DOC_TYPES = {"mcp", "http"}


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
        self._documents: dict[str, SearchDocument] = {}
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
            self._replace_skill_documents(skills)
        documents = list(self._documents.values())
        self._bm25.rebuild(documents)
        if self._embedding:
            try:
                self._embedding.rebuild(documents)
            except Exception:
                logger.warning("Embedding rebuild failed", exc_info=True)

    def update(self, event: ChangeEvent, skills: dict[str, SkillInfo] | None = None) -> None:
        """Handle a change event with incremental embedding when possible."""
        with self._update_lock:
            # Always refresh our skills snapshot
            if skills is not None:
                self._replace_skill_documents(skills)

            # Full rebuild path: FULL event, incremental disabled, or no embedding
            if (
                event.type == ChangeType.FULL
                or not settings.incremental_embedding
                or not self._embedding
            ):
                logger.debug("Search update: full rebuild (event=%s)", event.type.value)
                self.rebuild()
                return

            # Incremental path: update _documents, BM25 full rebuild, embedding incremental
            if event.type == ChangeType.UPSERT and event.skill:
                document = skill_to_document(event.skill)
                self._documents[document.id] = document
            elif event.type == ChangeType.REMOVE and event.skill_id:
                self._documents.pop(skill_document_id(event.skill_id), None)

            logger.debug("Search update: incremental %s for %s", event.type.value, event.skill_id)
            # BM25 is cheap — always full rebuild
            self._bm25.rebuild(list(self._documents.values()))

            # Embedding incremental with fallback
            try:
                if event.type == ChangeType.UPSERT and event.skill:
                    self._embedding.upsert(skill_to_document(event.skill))
                elif event.type == ChangeType.REMOVE and event.skill_id:
                    self._embedding.remove(skill_document_id(event.skill_id))
            except Exception:
                logger.warning("Incremental embedding update failed, falling back to full rebuild", exc_info=True)
                try:
                    self._embedding.rebuild(list(self._documents.values()))
                except Exception:
                    logger.warning("Embedding full rebuild also failed", exc_info=True)

    def update_tools(
        self,
        tools_docs: list[SearchDocument],
        provider_id: int | None = None,
    ) -> None:
        with self._update_lock:
            provider_prefixes = set()
            if provider_id is not None:
                provider_prefixes.add(f"tool:{provider_id}:")
            else:
                provider_prefixes = {
                    self._tool_provider_prefix(doc.id)
                    for doc in tools_docs
                    if doc.id.startswith("tool:")
                }
            if provider_prefixes:
                self._documents = {
                    doc_id: doc
                    for doc_id, doc in self._documents.items()
                    if not any(doc_id.startswith(prefix) for prefix in provider_prefixes)
                }
            for doc in tools_docs:
                self._documents[doc.id] = doc
            self._rebuild_indexes()

    def remove_tools(self, doc_ids: list[str]) -> None:
        with self._update_lock:
            for doc_id in doc_ids:
                self._documents.pop(doc_id, None)
            self._rebuild_indexes()

    def check_similarity(
        self, text: str, exclude_id: str | set[str] | None = None
    ) -> list[tuple[str, float]]:
        """Return similar skills above the configured threshold. Empty list if no embedding.

        `exclude_id` may be a single skill id (e.g. "org/name") or a set of them.
        """
        threshold = settings.similarity_threshold
        logger.debug("check_similarity: text=%r, exclude_id=%s, threshold=%s, embedding=%s",
                      text[:80], exclude_id, threshold, self._embedding is not None)
        if threshold <= 0 or not self._embedding:
            logger.debug("check_similarity: skipped (threshold<=0 or no embedding)")
            return []
        if isinstance(exclude_id, str):
            embedding_excludes: str | set[str] | None = skill_document_id(exclude_id)
        elif exclude_id is None:
            embedding_excludes = None
        else:
            embedding_excludes = {skill_document_id(sid) for sid in exclude_id}
        try:
            results = self._embedding.find_similar(
                text,
                exclude_id=embedding_excludes,
                threshold=threshold,
            )
            skill_results = [
                (self._result_id_for_document_id(doc_id), score)
                for doc_id, score in results
                if self._documents.get(doc_id) and self._documents[doc_id].doc_type == "skill"
            ]
            logger.info("check_similarity: text=%r, exclude_id=%s, threshold=%s, matches=%d %s",
                        text[:80], exclude_id, threshold, len(skill_results),
                        [(sid, round(score, 4)) for sid, score in skill_results])
            return skill_results
        except Exception:
            # #63: Configurable failure policy
            logger.warning("Similarity check failed", exc_info=True)
            if settings.similarity_check_strict:
                raise
            return []

    def search(
        self,
        query: str,
        top_k: int = 10,
        candidates: set[str] | None = None,
        doc_type: str | None = None,
    ) -> list[SearchResult]:
        # Always fetch all scores to avoid truncation inaccuracy, then filter by candidates if specified
        allowed_ids = self._allowed_ids(candidates=candidates, doc_type=doc_type)
        bm25_scores = self._bm25.search(query, top_k=None)
        if allowed_ids is not None:
            bm25_scores = {k: v for k, v in bm25_scores.items() if k in allowed_ids}
        bm25_norm = _normalize(bm25_scores)

        if self._embedding:
            try:
                emb_scores = self._embedding.search(query, top_k=None)
                if allowed_ids is not None:
                    emb_scores = {k: v for k, v in emb_scores.items() if k in allowed_ids}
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
        for doc_id in sorted_ids:
            document = self._documents.get(doc_id)
            if document:
                results.append(SearchResult(
                    id=self._result_id_for_document(document),
                    name=document.name,
                    description=document.description,
                    score=round(merged[doc_id], 4),
                    type=document.doc_type,
                    health_status=document.health_status,
                ))
        logger.debug("Search: q=%r top_k=%d type=%r results=%d", query, top_k, doc_type, len(results))
        return results

    @property
    def embedding_ready(self) -> bool:
        return self._embedding is not None

    def _replace_skill_documents(self, skills: dict[str, SkillInfo]) -> None:
        self._documents = {
            doc_id: doc
            for doc_id, doc in self._documents.items()
            if doc.doc_type != "skill"
        }
        for skill in skills.values():
            document = skill_to_document(skill)
            self._documents[document.id] = document

    def _rebuild_indexes(self) -> None:
        documents = list(self._documents.values())
        self._bm25.rebuild(documents)
        if self._embedding:
            try:
                self._embedding.rebuild(documents)
            except Exception:
                logger.warning("Embedding rebuild failed", exc_info=True)

    def _allowed_ids(
        self,
        candidates: set[str] | None,
        doc_type: str | None,
    ) -> set[str] | None:
        allowed_ids: set[str] | None = None
        if candidates is not None:
            normalized_candidates = set(candidates)
            normalized_candidates.update(
                skill_document_id(candidate)
                for candidate in candidates
                if not candidate.startswith(("skill:", "tool:"))
            )
            allowed_ids = {
                doc_id for doc_id in normalized_candidates
                if doc_id in self._documents
            }
        normalized_doc_type = self._normalize_doc_type(doc_type)
        if normalized_doc_type is not None:
            type_ids = {
                doc_id for doc_id, document in self._documents.items()
                if (
                    document.doc_type in _TOOL_DOC_TYPES
                    if normalized_doc_type == "tool"
                    else document.doc_type == normalized_doc_type
                )
            }
            allowed_ids = type_ids if allowed_ids is None else allowed_ids & type_ids
        return allowed_ids

    def _normalize_doc_type(self, doc_type: str | None) -> str | None:
        if doc_type is None:
            return None
        normalized = doc_type.strip().lower()
        if not normalized or normalized == "all":
            return None
        return normalized

    def _result_id_for_document(self, document: SearchDocument) -> str:
        return self._result_id_for_document_id(document.id)

    def _result_id_for_document_id(self, doc_id: str) -> str:
        if doc_id.startswith("skill:"):
            return doc_id.removeprefix("skill:")
        return doc_id

    def _tool_provider_prefix(self, doc_id: str) -> str:
        _, provider_id, _ = doc_id.split(":", 2)
        return f"tool:{provider_id}:"


search_engine = SearchEngine()

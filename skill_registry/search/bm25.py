import logging

import jieba
from rank_bm25 import BM25Okapi

from .document import SearchDocument

logger = logging.getLogger(__name__)


class BM25Search:
    def __init__(self) -> None:
        self._doc_ids: list[str] = []
        self._raw_texts: list[str] = []
        self._bm25: BM25Okapi | None = None

    def rebuild(self, documents: list[SearchDocument]) -> None:
        self._doc_ids = [doc.id for doc in documents]
        self._raw_texts = [doc.text for doc in documents]
        if not documents:
            self._bm25 = None
            return
        tokenized = [list(jieba.cut(text)) for text in self._raw_texts]
        self._bm25 = BM25Okapi(tokenized)
        logger.info("BM25 index rebuilt with %d documents", len(documents))

    # #59: Actually respect top_k to avoid scanning full result set
    def search(self, query: str, top_k: int | None = 10) -> dict[str, float]:
        if not self._bm25 or not self._doc_ids:
            logger.debug("BM25 search: empty index")
            return {}

        tokens = list(jieba.cut(query))
        scores = self._bm25.get_scores(tokens)

        results: dict[str, float] = {}
        for i, doc_id in enumerate(self._doc_ids):
            score = float(scores[i])
            # Substring bonus: if query is a substring of the raw text
            if query and query in self._raw_texts[i]:
                score += 5.0
            if score > 0:
                results[doc_id] = score

        # Return only top_k results
        if top_k is not None and len(results) > top_k:
            sorted_items = sorted(results.items(), key=lambda x: x[1], reverse=True)[:top_k]
            return dict(sorted_items)
        return results

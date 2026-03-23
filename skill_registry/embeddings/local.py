import logging

import numpy as np

from .base import EmbeddingProvider

logger = logging.getLogger(__name__)


class LocalEmbeddingProvider(EmbeddingProvider):
    def __init__(self, model_name: str = "BAAI/bge-small-zh-v1.5") -> None:
        from sentence_transformers import SentenceTransformer

        logger.info("Loading local embedding model: %s", model_name)
        try:
            self._model = SentenceTransformer(model_name)
        except Exception:
            logger.error("Failed to load local embedding model: %s", model_name, exc_info=True)
            raise
        logger.info("Local embedding model loaded: %s", model_name)

    def encode(self, texts: list[str]) -> np.ndarray:
        logger.debug("Local encode: %d texts", len(texts))
        return self._model.encode(texts, normalize_embeddings=True)

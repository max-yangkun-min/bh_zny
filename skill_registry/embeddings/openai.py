import logging

import numpy as np

from .base import EmbeddingProvider

logger = logging.getLogger(__name__)


class OpenAIEmbeddingProvider(EmbeddingProvider):
    def __init__(self, api_key: str, model: str = "text-embedding-3-small", base_url: str = "") -> None:
        from openai import OpenAI

        kwargs = {"api_key": api_key}
        if base_url:
            kwargs["base_url"] = base_url
        self._client = OpenAI(**kwargs)
        self._model = model

        # Validate model by making a probe request
        try:
            self._client.embeddings.create(input=["ping"], model=self._model)
        except Exception as exc:
            raise RuntimeError(
                f"OpenAI embedding probe failed (model={model}, base_url={base_url or '(default)'}): {exc}"
            ) from exc

        logger.info("OpenAI embedding provider initialized: model=%s base_url=%s", model, base_url or "(default)")

    def encode(self, texts: list[str], batch_size: int = 32) -> np.ndarray:
        all_embeddings = []
        total_batches = (len(texts) + batch_size - 1) // batch_size
        logger.debug("Encoding %d texts in %d batches", len(texts), total_batches)
        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]
            batch_num = i // batch_size + 1
            try:
                resp = self._client.embeddings.create(input=batch, model=self._model)
            except Exception:
                logger.error("OpenAI embedding API call failed: batch %d/%d", batch_num, total_batches, exc_info=True)
                raise
            all_embeddings.extend(d.embedding for d in resp.data)
            logger.debug("Encoded batch %d/%d (%d texts)", batch_num, total_batches, len(batch))
        return np.array(all_embeddings, dtype=np.float32)

"""离线多语言 embedding。固定模型；不从请求或环境中下载权重。"""

from __future__ import annotations

import threading
from pathlib import Path

MODEL_REVISION = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
MODEL_ID = f"multilingual-e5-small-int8:{MODEL_REVISION}"
DIMENSIONS = 384
MODEL_DIR = Path(__file__).resolve().parents[2] / "models/multilingual-e5-small"


class EmbeddingUnavailable(RuntimeError):
    pass


class Embedder:
    def __init__(self, directory: Path = MODEL_DIR):
        self.directory = directory
        self._lock = threading.RLock()
        self._session = None

    def check_files(self) -> None:
        if not all((self.directory / name).is_file() for name in ("model_int8.onnx", "tokenizer.json")):
            raise EmbeddingUnavailable("智能检索模型尚未安装，请联系管理员；也可选择关键词检索")

    def _load(self) -> None:
        if self._session is not None:
            return
        self.check_files()
        import onnxruntime as ort
        from tokenizers import Tokenizer

        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        tokenizer = Tokenizer.from_file(str(self.directory / "tokenizer.json"))
        tokenizer.enable_truncation(max_length=512)
        tokenizer.enable_padding()
        session = ort.InferenceSession(
            str(self.directory / "model_int8.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self._tokenizer = tokenizer
        self._session = session

    def prepare_chunks(self, chunks):
        """按 token 限长，保留原文和页码，不能只给长中文块的前半段生成向量。"""
        from .store import ChunkIn

        with self._lock:
            self._load()
            self._tokenizer.no_truncation()
            self._tokenizer.no_padding()
            out = []
            try:
                for chunk in chunks:
                    encoded = self._tokenizer.encode(chunk.text, add_special_tokens=False)
                    for start in range(0, len(encoded.ids), 400):
                        stop = min(start + 440, len(encoded.ids))
                        a = encoded.offsets[start][0]
                        b = encoded.offsets[stop - 1][1]
                        out.append(ChunkIn(len(out), chunk.text[a:b], dict(chunk.meta)))
                        if stop == len(encoded.ids):
                            break
            finally:
                self._tokenizer.enable_truncation(max_length=512)
                self._tokenizer.enable_padding()
            return out

    def encode(self, texts: list[str], *, query: bool = False) -> list[bytes]:
        import numpy as np

        with self._lock:
            self._load()
            vectors = []
            prefix = "query: " if query else "passage: "
            for start in range(0, len(texts), 8):
                batch = self._tokenizer.encode_batch([prefix + t for t in texts[start : start + 8]])
                feeds = {
                    "input_ids": np.array([e.ids for e in batch], dtype=np.int64),
                    "attention_mask": np.array([e.attention_mask for e in batch], dtype=np.int64),
                }
                if any(i.name == "token_type_ids" for i in self._session.get_inputs()):
                    feeds["token_type_ids"] = np.array([e.type_ids for e in batch], dtype=np.int64)
                hidden = self._session.run(None, feeds)[0]
                mask = feeds["attention_mask"][..., None]
                pooled = (hidden * mask).sum(axis=1) / mask.sum(axis=1)
                pooled /= np.linalg.norm(pooled, axis=1, keepdims=True).clip(min=1e-12)
                vectors.extend(v.astype("<f4").tobytes() for v in pooled)
            return vectors


_embedder = Embedder()


def get_embedder() -> Embedder:
    return _embedder

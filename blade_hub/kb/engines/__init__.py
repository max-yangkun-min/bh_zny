"""知识库引擎抽象（docs/knowledge-base-external-engines.md §2）。

一个引擎 = 一种「文档进去、命中出来」的后端：本地 FTS5 是一个，WeKnora / Dify 等外部平台各一个。
引擎只管索引与检索，不感知 bh 的用户和权限；权限全在路由层按 bh 的表判。

七家外部平台的差异（上传是否自动解析、状态怎么轮询、命中带不带页码、能不能多库联检…）
收敛成：六个动作 + 一个探测 + 一份能力声明。命中统一按名次给，分数量纲各家不同、不做比较。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

# 沿用 kb_documents 现有的五态，不新造：外部平台的「异步解析中」也存成 indexing
DocState = Literal["pending", "indexing", "ready", "failed", "source_missing"]


@dataclass(frozen=True, slots=True)
class Capabilities:
    multi_kb_search: bool = False  # 一次请求搜多库；否则由 bh 逐库扇出再按名次合并
    doc_filter: bool = False  # search 支持按文档 id 过滤；不支持的由 bh 超取后过滤
    hit_page: bool = False  # 命中带页码
    download: bool = True  # 能拿回原文件（bh 自己留了源文件，外部引擎这项只影响「从平台取」）
    per_user_key: bool = False  # 支持库级用用户自己的 key
    min_version: str = ""  # 低于此版本探测直接拒绝，不做兼容
    max_file_mb: int = 50
    supported_ext: frozenset[str] = frozenset()


@dataclass(slots=True)
class ProbeResult:
    ok: bool
    version: str = ""
    detail: dict[str, Any] = field(default_factory=dict)  # embedding 模型等，给管理页展示
    error: str = ""


@dataclass(slots=True)
class IngestResult:
    """一份文档送进引擎的结果。

    ready：已可检索（本地引擎同步切完）；indexing：平台在异步解析，之后靠状态巡检轮询 doc_status；
    failed：解析失败。written=False 表示 CAS 失败（索引期间文档被更新），本次结果已丢弃。"""

    status: DocState
    external_doc_id: str = ""
    chunks: int = 0
    error: str = ""
    written: bool = True


@dataclass(slots=True)
class DocStatus:
    status: DocState
    error: str = ""


@dataclass(slots=True)
class EngineHit:
    """引擎返回的一条命中；名次就是列表顺序，raw_score 只做展示 / 调试。"""

    external_kb_id: str  # 本地引擎填 bh 的 kb_id 字符串
    external_doc_id: str  # 本地引擎填 bh 的 doc_id 字符串
    chunk_id: str  # 本地是 kb_chunks 整数 id 的字符串；外部是 "<engine>:<external_doc_id>:<chunk>"，稳定不撞
    text: str
    title: str = ""
    page: int | None = None
    position: int | None = None  # 块序号 / 字符偏移等，各家自定义，只用来定位
    heading: str = ""
    raw_score: float | None = None


@runtime_checkable
class Engine(Protocol):
    name: str
    caps: Capabilities

    async def probe(self, cfg: dict[str, Any]) -> ProbeResult: ...
    async def create_kb(self, cfg: dict[str, Any], name: str, description: str) -> str: ...
    async def find_kb(self, cfg: dict[str, Any], name: str) -> str | None:
        """按名字找远端库（建库丢响应后重试用；接入准入条件，见设计 §5）。找不到返回 None。"""
        ...
    async def delete_kb(self, cfg: dict[str, Any], external_kb_id: str) -> None: ...
    async def ingest(self, cfg: dict[str, Any], kb: dict[str, Any], doc: dict[str, Any], data: bytes) -> IngestResult: ...
    async def doc_status(self, cfg: dict[str, Any], external_kb_id: str, external_doc_id: str) -> DocStatus: ...
    async def delete_doc(self, cfg: dict[str, Any], external_kb_id: str, external_doc_id: str) -> None: ...
    async def search(
        self,
        cfg: dict[str, Any],
        external_kb_ids: list[str],
        query: str,
        top_k: int,
        external_doc_ids: list[str] | None = None,
    ) -> list[EngineHit]: ...


_REGISTRY: dict[str, Engine] = {}


def register(engine: Engine) -> Engine:
    _REGISTRY[engine.name] = engine
    return engine


def get_engine(name: str) -> Engine:
    try:
        return _REGISTRY[name]
    except KeyError:
        raise KeyError(f"未知的知识库引擎: {name}") from None


def engine_names() -> list[str]:
    return sorted(_REGISTRY)

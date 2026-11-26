from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, StrictBool, field_validator

Visibility = Literal["private", "pending", "public"]


def _normalized_name(v: str | None) -> str | None:
    """库名统一 strip；纯空白视为非法。

    建库存的是 ``name.strip()``，改名以前存的是 PATCH 原值——两边不一致的话，已有 ``foo``
    时把别的库改名成 ``" foo "`` 能绕过 (owner, name) 唯一索引，落出一个肉眼完全重复的
    名字；纯空白也能过 min_length=1 校验、变成一个空白标签。归一化放在 schema 上，
    建/改两条路径共用同一套规则。
    """
    if v is None:
        return None
    v = v.strip()
    if not v:
        raise ValueError("名称不能为空或纯空白")
    return v


ChunkMode = Literal["section", "fixed"]
RetrievalMode = Literal["keyword", "smart"]


class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=2000)
    auto_search: bool = True  # 主人的库是否进对话默认检索范围（不进就只能 @ 用）
    agent_hint: str = Field(default="", max_length=2000)  # 给智能助手的使用说明
    retrieval_mode: RetrievalMode = "keyword"
    keyword_weight_percent: int | None = Field(default=None, strict=True, ge=0, le=100)
    semantic_rerank: StrictBool = False
    chunk_mode: ChunkMode = "section"
    user_dict: str = Field(default="", max_length=20000)  # 专有名词，一行一个
    platform_id: int | None = None  # 给了就是外部库：bh 用平台公用 key 替用户在平台上建库

    _strip_name = field_validator("name")(_normalized_name)


class CollectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    auto_search: bool | None = None
    agent_hint: str | None = Field(default=None, max_length=2000)
    retrieval_mode: RetrievalMode | None = None
    keyword_weight_percent: int | None = Field(default=None, strict=True, ge=0, le=100)
    semantic_rerank: StrictBool | None = None
    chunk_mode: ChunkMode | None = None
    user_dict: str | None = Field(default=None, max_length=20000)

    _strip_name = field_validator("name")(_normalized_name)


class CollectionOut(BaseModel):
    id: int
    name: str
    description: str
    visibility: Visibility
    owner_user_id: str | None
    owner_name: str | None = None  # 市场卡片显示用
    installed: bool = False  # 当前用户是否已安装（自己的库恒 False）
    reviewed_at: str | None = None
    reject_reason: str = ""
    auto_search: bool = True
    agent_hint: str = ""
    retrieval_mode: RetrievalMode = "keyword"
    keyword_weight_percent: int | None = None  # None = 默认等权 RRF
    semantic_rerank: bool = False
    chunk_mode: ChunkMode = "section"
    user_dict: str | None = None  # 只在详情 / 建库 / 改库响应里给；列表不带（一份最多 20KB）
    engine: str = "local"
    platform_id: int | None = None
    platform_name: str | None = None
    doc_count: int = 0
    ready_count: int = 0
    created_at: str
    updated_at: str


class DocumentOut(BaseModel):
    id: int
    kb_id: int
    reindexable: bool = False  # 有本地源文件才能重建（上传件索引后保留，正常都有）
    source_type: Literal["upload", "bos"] = "upload"
    source_path: str = ""  # source=bos 时的网盘路径
    path: str
    title: str
    mtime: int
    size: int
    status: str
    error: str
    chunk_count: int
    index_stage: str = ""  # 进度字段仅在 status=indexing 时有效
    processed_pages: int = 0
    total_pages: int = 0
    updated_at: str


class CollectionDetail(CollectionOut):
    status: dict[str, int] = {}
    supported_ext: list[str] = []  # 这个库能收的扩展名：本地按解析器，外部按引擎能力表（上传器 / 网盘选择器用）


class RejectIn(BaseModel):
    reason: str = Field(default="", max_length=1000)


class FromBosIn(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=50)  # 文件或目录；目录递归展开，最多 200 个文件


class FromBosError(BaseModel):
    path: str
    error: str


class FromBosOut(BaseModel):
    documents: list[DocumentOut] = []
    errors: list[FromBosError] = []


class RefreshOut(BaseModel):
    # queued：网盘上变了、已重新拉取排队索引；unchanged：mtime+size 没变；source_missing：网盘里没了
    status: Literal["queued", "unchanged", "source_missing"]


class RefreshAllOut(BaseModel):
    queued: int = 0
    unchanged: int = 0
    source_missing: int = 0
    skipped: int = 0  # 正在索引中、这轮没碰的（网盘上可能已变，需要再刷一次）
    errors: list[FromBosError] = []


class SearchFilters(BaseModel):
    doc_ids: list[int] = []
    path_prefix: str = ""


class SearchIn(BaseModel):
    q: str = Field(min_length=1, max_length=2000)
    kb_ids: list[int] | None = None
    top_k: int = Field(default=8, ge=1, le=80)
    # mode 为兼容字段，实际召回方式按知识库设置。
    mode: Literal["hybrid", "bm25", "vector"] = "bm25"
    rerank: StrictBool | None = None  # 不传则使用各库配置，显式传值只覆盖本次查询
    filters: SearchFilters = SearchFilters()


class HitOut(BaseModel):
    chunk_id: int | str  # 外部引擎是 "<engine>:<external_doc_id>:<chunk>"
    kb_id: int
    kb_name: str
    doc_id: int
    title: str
    path: str
    score: float
    bm25: float | None = None
    text: str
    meta: dict[str, Any] = {}
    preview_url: str | None = None


class SearchOut(BaseModel):
    took_ms: int
    hits: list[HitOut]


class ChunkOut(BaseModel):
    id: int
    ord: int
    text: str
    meta: dict[str, Any] = {}


# ---------------------------------------------------------------- 外部平台（管理员）
class PlatformCreate(BaseModel):
    engine: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=100)
    config: dict[str, Any] = Field(default_factory=dict)  # base_url / api_key / …，各引擎自定；key 类字段落库前加密

    _strip_name = field_validator("name")(_normalized_name)


class PlatformUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    config: dict[str, Any] | None = None  # PATCH 语义；key 类字段传 "***" 或空表示不改

    _strip_name = field_validator("name")(_normalized_name)


class PlatformOut(BaseModel):
    id: int
    engine: str
    name: str
    config: dict[str, Any]  # 已脱敏
    probe_ok: bool
    probe_version: str = ""
    probe_error: str = ""
    probed_at: str | None = None
    kb_count: int = 0
    created_by: str = ""
    created_at: str
    updated_at: str


class PlatformPublicOut(BaseModel):
    """给建库对话框选平台用：不带配置，只列探测通过的。"""

    id: int
    engine: str
    name: str


class EngineOut(BaseModel):
    name: str
    min_version: str = ""
    max_file_mb: int
    supported_ext: list[str]

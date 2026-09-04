from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

Visibility = Literal["private", "shared", "public"]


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


class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=2000)
    visibility: Visibility = "private"

    _strip_name = field_validator("name")(_normalized_name)


class CollectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    visibility: Visibility | None = None

    _strip_name = field_validator("name")(_normalized_name)


class CollectionOut(BaseModel):
    id: int
    name: str
    description: str
    visibility: str
    owner_user_id: str | None
    doc_count: int = 0
    ready_count: int = 0
    embedding_model: str = ""
    created_at: str
    updated_at: str


class SourceOut(BaseModel):
    id: int
    kb_id: int
    type: str
    root_path: str
    bos_subscription_id: str
    status: str
    doc_count: int = 0
    last_event_at: str | None = None
    created_at: str


class DocumentOut(BaseModel):
    id: int
    kb_id: int
    source_id: int
    reindexable: bool = False  # 有 content_url 或本地源文件（上传件索引后保留）才能重建
    path: str
    title: str
    mtime: int
    size: int
    status: str
    error: str
    chunk_count: int
    updated_at: str


class CollectionDetail(CollectionOut):
    sources: list[SourceOut] = []
    status: dict[str, int] = {}
    shares: list[str] = []


class SourceCreateBosFile(BaseModel):
    type: Literal["bos_file"]
    root_path: str = Field(min_length=1)
    subscription_id: str = Field(min_length=1)
    # 服务票（bos）调用时必填：代表哪个用户（bo 的 sub，与 bh 用户 id 同源）；用户票调用时忽略。
    owner_user_id: str | None = None


class SharesIn(BaseModel):
    # bh 用户名或用户 id 都行：先按用户名查，查不到当 id。
    recipients: list[str] = Field(min_length=1)


class KBEvent(BaseModel):
    op: Literal["upsert", "delete", "rename"]
    path: str = Field(min_length=1)
    old_path: str | None = None
    mtime: int = 0
    size: int = 0
    content_url: str = ""


class KBEventsIn(BaseModel):
    subscription_id: str = Field(min_length=1)
    events: list[KBEvent] = Field(min_length=1, max_length=1000)


class SearchFilters(BaseModel):
    doc_ids: list[int] = []
    path_prefix: str = ""


class SearchIn(BaseModel):
    q: str = Field(min_length=1, max_length=2000)
    kb_ids: list[int] | None = None
    top_k: int = Field(default=8, ge=1, le=80)
    mode: Literal["hybrid", "bm25", "vector"] = "hybrid"
    rerank: bool = True
    filters: SearchFilters = SearchFilters()


class HitOut(BaseModel):
    chunk_id: int
    kb_id: int
    kb_name: str
    doc_id: int
    title: str
    path: str
    score: float
    bm25: float | None = None
    vector: float | None = None
    rerank: float | None = None
    text: str
    meta: dict[str, Any] = {}
    preview_url: str | None = None


class SearchOut(BaseModel):
    took_ms: int
    hits: list[HitOut]

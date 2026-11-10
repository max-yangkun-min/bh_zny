"""Request / response schemas for the unified resource API."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class CreateResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    subtype: str
    driver: str | None = None
    name: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)


class UpdateResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    config: dict[str, Any] | None = None


class ResourceResponse(BaseModel):
    id: int
    type: str
    subtype: str
    driver: str | None = None
    name: str
    description: str
    tags: list[str]
    config: dict[str, Any]
    created_at: str
    updated_at: str
    is_owner: bool | None = None
    last_tested_at: str | None = None
    last_test_ok: bool | None = None
    last_test_level: str | None = None
    last_test_msg: str | None = None


class TestResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 只测已存资源（读库解密 secret、结果落库）。注册前预检（传 config）暂未做——
    # 见 adversarial-review：匿名 config 分支=未鉴权 SSRF，且没接进任何注册页，故删。
    id: int
    test_message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)] | None = None


class TestResourceResult(BaseModel):
    # ok=None 表示 skip（本地/文件路径资源，无需测试）——故可空。
    ok: bool | None = None
    # ok=绿 / warn=黄(4xx·5xx 可达但异常) / fail=红(连不上) / skip=本地资源无需测。
    level: str | None = None
    message: str
    latency_ms: float
    # 服务端落库后的时间——前端用它更新徽章，避免客户端时钟漂移/未截断 message。
    tested_at: str
    reply: str | None = None


class A2AMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]


class ResourceListResponse(BaseModel):
    items: list[ResourceResponse]
    total: int


class ResourceDetailResponse(ResourceResponse):
    """Detail view (currently identical to ResourceResponse)."""

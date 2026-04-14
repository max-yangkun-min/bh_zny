"""Unified request / response schemas for all resource types."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------

class CreateResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str                          # "datasource" | "tool" | "knowledgebase" | "scenario"
    subtype: str
    driver: str | None = None
    name: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)
    extra: dict[str, Any] = Field(default_factory=dict)


class UpdateResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    config: dict[str, Any] | None = None
    extra: dict[str, Any] | None = None


class ActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    params: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------

class ActionDefResponse(BaseModel):
    key: str
    label: str
    group: str = "default"
    description: str = ""
    params_schema: dict[str, Any] | None = None
    dangerous: bool = False


class ResourceResponse(BaseModel):
    id: int
    type: str
    subtype: str
    driver: str | None = None
    name: str
    description: str
    tags: list[str]
    config: dict[str, Any]
    status: str | None = None
    status_message: str | None = None
    last_checked_at: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)
    official_skill_id: str | None = None
    capabilities: list[str] = Field(default_factory=list)  # backward compat
    actions: list[ActionDefResponse] = Field(default_factory=list)
    created_at: str
    updated_at: str
    is_owner: bool | None = None
    is_installed: bool | None = None


class ResourceListResponse(BaseModel):
    items: list[ResourceResponse]
    total: int


class DiscoveredToolResponse(BaseModel):
    id: int
    resource_id: int
    tool_key: str
    name: str
    description: str
    input_schema: dict[str, Any]
    extra: dict[str, Any]
    created_at: str
    updated_at: str


class HealthLogResponse(BaseModel):
    id: int
    resource_id: int
    status: str
    message: str | None
    latency_ms: int | None
    checked_at: str


class ResourceDetailResponse(ResourceResponse):
    tools: list[DiscoveredToolResponse] = Field(default_factory=list)
    health_check_logs: list[HealthLogResponse] = Field(default_factory=list)


class ActionResultResponse(BaseModel):
    success: bool
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
    latency_ms: float | None = None


class ConfigFieldResponse(BaseModel):
    key: str
    label: str
    field_type: str
    placeholder: str = ""
    required: bool = False
    default: Any = None
    options: list[str] | None = None
    secret: bool = False


class TemplateResponse(BaseModel):
    type: str
    subtype: str
    driver: str | None = None
    display_name: str
    description: str
    official_skill_id: str | None = None
    capabilities: list[str]  # backward compat
    actions: list[ActionDefResponse] = Field(default_factory=list)
    fields: list[ConfigFieldResponse]
    defaults: dict[str, Any]


# ---------------------------------------------------------------------------
# Legacy aliases (used by old routers, will be removed with them)
# ---------------------------------------------------------------------------

ResourceItemResponse = ResourceResponse

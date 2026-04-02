from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


DataSourceSubtype = Literal["db", "email", "file"]
KBSubtype = Literal["dify"]
AgentSubtype = Literal["mcp", "http"]


class CreateResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    subtype: str
    driver: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class UpdateResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    config: dict[str, Any] | None = None


class ResourceItemResponse(BaseModel):
    """Unified response format for all resource types."""
    id: int
    type: str
    name: str
    description: str
    tags: list[str]
    subtype: str
    driver: str | None = None
    config: dict[str, Any]
    created_at: str
    updated_at: str
    status: str | None = None
    status_message: str | None = None
    last_tested_at: str | None = None


class ResourceListResponse(BaseModel):
    items: list[ResourceItemResponse]
    total: int

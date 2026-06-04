"""Request / response schemas for the unified resource API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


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


class ResourceListResponse(BaseModel):
    items: list[ResourceResponse]
    total: int


class ResourceDetailResponse(ResourceResponse):
    """Detail view (currently identical to ResourceResponse)."""

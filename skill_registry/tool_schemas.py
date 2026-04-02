from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .resource_schemas import ResourceItemResponse


ProviderType = Literal["mcp", "http"]
HealthStatus = Literal["healthy", "unhealthy", "unknown"]
JsonValue = dict[str, Any] | list[Any] | str | int | float | bool | None


class RegisterProviderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider_type: ProviderType
    name: str
    description: str = ""
    url: str
    tags: list[str] = Field(default_factory=list)
    config: dict[str, JsonValue] = Field(default_factory=dict)


class UpdateProviderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    url: str | None = None
    tags: list[str] | None = None
    config: dict[str, JsonValue] | None = None


class ToolResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider_id: int
    tool_key: str
    name: str
    description: str
    input_schema_json: str
    extra_json: str
    created_at: str
    updated_at: str


class HealthCheckLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider_id: int
    status: Literal["healthy", "unhealthy"]
    message: str | None = None
    latency_ms: int | None = None
    checked_at: str


class ProviderDetailResponse(ResourceItemResponse):
    """Detail response extends the unified item format with tools and logs."""
    tools: list[ToolResponse] = Field(default_factory=list)
    health_check_logs: list[HealthCheckLogResponse] = Field(default_factory=list)

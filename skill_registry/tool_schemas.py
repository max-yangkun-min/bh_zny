from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


ProviderType = Literal["mcp", "openapi", "n8n", "dify"]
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


class ProviderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    provider_type: ProviderType
    name: str
    description: str
    normalized_url: str
    config_json: str
    secrets_json: str
    openapi_spec_cache: str | None = None
    health_status: HealthStatus
    health_message: str | None = None
    last_checked_at: str | None = None
    tool_count: int = 0
    tags: str
    created_at: str
    updated_at: str


class ProviderDetailResponse(ProviderResponse):
    tools: list[ToolResponse] = Field(default_factory=list)
    health_check_logs: list[HealthCheckLogResponse] = Field(default_factory=list)


class ProviderListResponse(BaseModel):
    providers: list[ProviderResponse]
    total: int

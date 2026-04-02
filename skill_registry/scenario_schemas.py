from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class CreateScenarioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    examples: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    image: str | None = None


class UpdateScenarioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    examples: list[str] | None = None
    skills: list[str] | None = None
    image: str | None = None


class ScenarioResponse(BaseModel):
    id: int
    type: str = "scenario"
    name: str
    description: str
    examples: list[str]
    skills: list[str]
    image: str | None
    created_at: str
    updated_at: str


class ScenarioListResponse(BaseModel):
    items: list[ScenarioResponse]
    total: int

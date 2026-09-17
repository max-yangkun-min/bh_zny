"""Schemas for the dynamic public configuration manifest."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class PublicAssetOut(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    url: str | None = None


class PublicConfigOut(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    version: int = Field(ge=1)
    values: dict[str, Any]
    assets: dict[str, PublicAssetOut]

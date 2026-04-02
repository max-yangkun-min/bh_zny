from __future__ import annotations

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from .tool_models import utcnow_iso


class Scenario(SQLModel, table=True):
    __tablename__ = "scenarios"
    __table_args__ = (
        sa.UniqueConstraint("name", name="uq_scenarios_name"),
    )

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    description: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    examples_json: str = Field(default="[]", sa_column=sa.Column(sa.Text(), nullable=False))
    skills_json: str = Field(default="[]", sa_column=sa.Column(sa.Text(), nullable=False))
    image: str | None = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    created_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
    updated_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))

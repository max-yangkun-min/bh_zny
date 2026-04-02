from __future__ import annotations

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from .tool_models import utcnow_iso


class DataSource(SQLModel, table=True):
    __tablename__ = "data_sources"
    __table_args__ = (
        sa.UniqueConstraint("subtype", "name", name="uq_data_sources_subtype_name"),
    )

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    description: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    tags: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    subtype: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    driver: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    config_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    secrets_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    created_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
    updated_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
    status: str = Field(default="unknown", sa_column=sa.Column(sa.Text(), nullable=False, server_default="unknown"))
    status_message: str | None = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    last_tested_at: str | None = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))


class KnowledgeBase(SQLModel, table=True):
    __tablename__ = "knowledge_bases"
    __table_args__ = (
        sa.UniqueConstraint("subtype", "name", name="uq_knowledge_bases_subtype_name"),
    )

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    description: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    tags: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    subtype: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    driver: str | None = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    config_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    secrets_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    created_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
    updated_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))


class Agent(SQLModel, table=True):
    __tablename__ = "agents"
    __table_args__ = (
        sa.UniqueConstraint("subtype", "name", name="uq_agents_subtype_name"),
    )

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    description: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    tags: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    subtype: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    driver: str | None = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    config_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    secrets_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    created_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
    updated_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))

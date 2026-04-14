"""Unified resource model.

The ``Resource`` model is the single table that replaces ``DataSource``,
``KnowledgeBase``, ``ToolProvider``, and ``Scenario``.

Note: ``from __future__ import annotations`` is intentionally NOT used here.
SQLModel/SQLAlchemy relationship resolution requires runtime annotations.
"""

from typing import Optional

import sqlalchemy as sa
from sqlmodel import Field, Relationship, SQLModel

from .utils import utcnow_iso


# ============================================================================
# NEW: Unified Resource model
# ============================================================================

class Resource(SQLModel, table=True):
    __tablename__ = "resources"
    __table_args__ = (
        sa.UniqueConstraint("type", "subtype", "driver", "name", name="uq_resources_type_subtype_driver_name"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    type: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))         # datasource | tool | knowledgebase | scenario
    subtype: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))      # db | file | mcp | http | dify | scenario …
    driver: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False, server_default=""))  # mysql | s3 | ""
    name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    description: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    tags: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    config_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    secrets_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    status: str = Field(default="unknown", sa_column=sa.Column(sa.Text(), nullable=False, server_default="unknown"))
    status_message: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    last_checked_at: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    extra_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    owner_user_id: Optional[str] = Field(
        default=None,
        sa_column=sa.Column(sa.Text(), nullable=True, index=True),
    )
    created_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
    updated_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))

    # Relationships (tools + health logs, referencing resource_id)
    tools: list["DiscoveredTool"] = Relationship(
        back_populates="resource",
        sa_relationship_kwargs={"cascade": "all, delete-orphan", "passive_deletes": True},
    )
    health_check_logs: list["ResourceHealthLog"] = Relationship(
        back_populates="resource",
        sa_relationship_kwargs={"cascade": "all, delete-orphan", "passive_deletes": True},
    )


class DiscoveredTool(SQLModel, table=True):
    """Tools discovered from tool-type resources (MCP / OpenAPI providers)."""
    __tablename__ = "discovered_tools"
    __table_args__ = (
        sa.UniqueConstraint("resource_id", "tool_key", name="uq_discovered_tools_resource_id_tool_key"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    resource_id: int = Field(
        sa_column=sa.Column(
            sa.Integer(),
            sa.ForeignKey("resources.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    tool_key: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    description: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    input_schema_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    extra_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    created_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
    updated_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))

    resource: Optional["Resource"] = Relationship(back_populates="tools")


class ResourceHealthLog(SQLModel, table=True):
    """Health check log entries, generic for any resource type."""
    __tablename__ = "resource_health_logs"

    id: Optional[int] = Field(default=None, primary_key=True)
    resource_id: int = Field(
        sa_column=sa.Column(
            sa.Integer(),
            sa.ForeignKey("resources.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    status: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    message: Optional[str] = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    latency_ms: Optional[int] = Field(default=None, sa_column=sa.Column(sa.Integer(), nullable=True))
    checked_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))

    resource: Optional["Resource"] = Relationship(back_populates="health_check_logs")


class ResourceInstallation(SQLModel, table=True):
    """Which users have installed which resources (scenarios etc.)."""
    __tablename__ = "resource_installations"

    user_id: str = Field(
        sa_column=sa.Column(sa.Text(), primary_key=True, nullable=False, index=True)
    )
    resource_id: int = Field(
        sa_column=sa.Column(
            sa.Integer(),
            sa.ForeignKey("resources.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        )
    )
    created_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))

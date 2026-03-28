from datetime import datetime, timezone

import sqlalchemy as sa
from sqlmodel import Field, Relationship, SQLModel


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ToolProvider(SQLModel, table=True):
    __tablename__ = "tool_providers"
    __table_args__ = (
        sa.UniqueConstraint(
            "provider_type",
            "normalized_url",
            name="uq_tool_providers_provider_type_normalized_url",
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    provider_type: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    name: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    description: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    normalized_url: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    config_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    secrets_json: str = Field(default="{}", sa_column=sa.Column(sa.Text(), nullable=False))
    openapi_spec_cache: str | None = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    health_status: str = Field(default="unknown", sa_column=sa.Column(sa.Text(), nullable=False))
    health_message: str | None = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    last_checked_at: str | None = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    tags: str = Field(default="", sa_column=sa.Column(sa.Text(), nullable=False))
    created_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))
    updated_at: str = Field(
        default_factory=utcnow_iso,
        sa_column=sa.Column(sa.Text(), nullable=False, onupdate=utcnow_iso),
    )

    tools: list["Tool"] = Relationship(
        back_populates="provider",
        sa_relationship_kwargs={"cascade": "all, delete-orphan", "passive_deletes": True},
    )
    health_check_logs: list["HealthCheckLog"] = Relationship(
        back_populates="provider",
        sa_relationship_kwargs={"cascade": "all, delete-orphan", "passive_deletes": True},
    )


class Tool(SQLModel, table=True):
    __tablename__ = "tools"
    __table_args__ = (
        sa.UniqueConstraint("provider_id", "tool_key", name="uq_tools_provider_id_tool_key"),
    )

    id: int | None = Field(default=None, primary_key=True)
    provider_id: int = Field(
        sa_column=sa.Column(
            sa.Integer(),
            sa.ForeignKey("tool_providers.id", ondelete="CASCADE"),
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
    updated_at: str = Field(
        default_factory=utcnow_iso,
        sa_column=sa.Column(sa.Text(), nullable=False, onupdate=utcnow_iso),
    )

    provider: ToolProvider | None = Relationship(back_populates="tools")


class HealthCheckLog(SQLModel, table=True):
    __tablename__ = "health_check_logs"

    id: int | None = Field(default=None, primary_key=True)
    provider_id: int = Field(
        sa_column=sa.Column(
            sa.Integer(),
            sa.ForeignKey("tool_providers.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    status: str = Field(sa_column=sa.Column(sa.Text(), nullable=False))
    message: str | None = Field(default=None, sa_column=sa.Column(sa.Text(), nullable=True))
    latency_ms: int | None = Field(default=None, sa_column=sa.Column(sa.Integer(), nullable=True))
    checked_at: str = Field(default_factory=utcnow_iso, sa_column=sa.Column(sa.Text(), nullable=False))

    provider: ToolProvider | None = Relationship(back_populates="health_check_logs")

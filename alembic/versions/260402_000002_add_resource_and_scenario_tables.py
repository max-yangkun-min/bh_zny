"""add data_sources, knowledge_bases, agents, and scenarios tables

Revision ID: 260402_000002
Revises: 260402_000001
Create Date: 2026-04-02 00:00:01
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "260402_000002"
down_revision = "260402_000001"
branch_labels = None
depends_on = None


def _create_resource_table(name: str, driver_nullable: bool = False) -> None:
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("tags", sa.Text(), nullable=False),
        sa.Column("subtype", sa.Text(), nullable=False),
        sa.Column("driver", sa.Text(), nullable=driver_nullable),
        sa.Column("config_json", sa.Text(), nullable=False),
        sa.Column("secrets_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("subtype", "name", name=f"uq_{name}_subtype_name"),
    )


def upgrade() -> None:
    _create_resource_table("data_sources", driver_nullable=False)
    _create_resource_table("knowledge_bases", driver_nullable=True)
    _create_resource_table("agents", driver_nullable=True)

    op.create_table(
        "scenarios",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("examples_json", sa.Text(), nullable=False),
        sa.Column("skills_json", sa.Text(), nullable=False),
        sa.Column("image", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_scenarios_name"),
    )


def downgrade() -> None:
    op.drop_table("scenarios")
    op.drop_table("agents")
    op.drop_table("knowledge_bases")
    op.drop_table("data_sources")

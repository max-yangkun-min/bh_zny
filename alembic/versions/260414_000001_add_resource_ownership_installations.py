"""Add owner_user_id to resources and create resource_installations.

Revision ID: 260414_000001
Revises: 260403_000002
Create Date: 2026-04-14
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "260414_000001"
down_revision = "260403_000002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("resources") as batch:
        batch.add_column(sa.Column("owner_user_id", sa.Text(), nullable=True))

    op.create_index(
        "idx_resources_owner_user_id", "resources", ["owner_user_id"]
    )

    op.create_table(
        "resource_installations",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("resource_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "resource_id"),
        sa.ForeignKeyConstraint(
            ["resource_id"], ["resources.id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "idx_resource_installations_user",
        "resource_installations",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index("idx_resource_installations_user", table_name="resource_installations")
    op.drop_table("resource_installations")
    op.drop_index("idx_resources_owner_user_id", table_name="resources")
    with op.batch_alter_table("resources") as batch:
        batch.drop_column("owner_user_id")

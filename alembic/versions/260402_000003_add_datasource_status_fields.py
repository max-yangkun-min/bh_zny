"""add status fields to data_sources table

Revision ID: 260402_000003
Revises: 260402_000002
Create Date: 2026-04-02
"""
from alembic import op
import sqlalchemy as sa

revision = "260402_000003"
down_revision = "260402_000002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("data_sources", sa.Column("status", sa.Text(), nullable=False, server_default="unknown"))
    op.add_column("data_sources", sa.Column("status_message", sa.Text(), nullable=True))
    op.add_column("data_sources", sa.Column("last_tested_at", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("data_sources", "last_tested_at")
    op.drop_column("data_sources", "status_message")
    op.drop_column("data_sources", "status")

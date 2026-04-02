"""rename openapi to http and remove n8n/dify providers

Revision ID: 260402_000001
Revises: 260328_000001
Create Date: 2026-04-02 00:00:00
"""

from __future__ import annotations

from alembic import op


# revision identifiers, used by Alembic.
revision = "260402_000001"
down_revision = "260328_000001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE tool_providers SET provider_type = 'http' WHERE provider_type = 'openapi'")
    op.execute("DELETE FROM tool_providers WHERE provider_type IN ('n8n', 'dify')")


def downgrade() -> None:
    op.execute("UPDATE tool_providers SET provider_type = 'openapi' WHERE provider_type = 'http'")

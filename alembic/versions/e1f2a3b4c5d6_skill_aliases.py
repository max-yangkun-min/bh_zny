"""skill_aliases：skill 换过名下之后的旧路径对照

Revision ID: e1f2a3b4c5d6
Revises: d0e1f2a3b4c5
Create Date: 2026-09-30
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e1f2a3b4c5d6'
down_revision: Union[str, None] = 'd0e1f2a3b4c5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'skill_aliases',
        sa.Column('old_org', sa.Text(), nullable=False),
        sa.Column('old_name', sa.Text(), nullable=False),
        sa.Column('new_org', sa.Text(), nullable=False),
        sa.Column('new_name', sa.Text(), nullable=False),
        sa.Column('target_repo_id', sa.BigInteger(), nullable=True),
        sa.Column('created_at', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('old_org', 'old_name'),
    )


def downgrade() -> None:
    op.drop_table('skill_aliases')

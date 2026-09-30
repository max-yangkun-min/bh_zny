"""pool_featured_seeds：渠道精选库已灌过的标记；pool_featured_seed_items：灌到一半的副本

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-09-29
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b8c9d0e1f2a3'
down_revision: Union[str, None] = 'a7b8c9d0e1f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'pool_featured_seeds',
        sa.Column('pool_org', sa.Text(), nullable=False),
        sa.Column('copied', sa.Integer(), nullable=False),
        sa.Column('seeded_at', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('pool_org'),
    )
    op.create_table(
        'pool_featured_seed_items',
        sa.Column('pool_org', sa.Text(), nullable=False),
        sa.Column('repo_name', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('pool_org', 'repo_name'),
    )


def downgrade() -> None:
    op.drop_table('pool_featured_seed_items')
    op.drop_table('pool_featured_seeds')

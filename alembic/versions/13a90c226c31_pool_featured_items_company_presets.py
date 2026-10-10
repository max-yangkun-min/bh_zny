"""pool_featured_items + company_presets：渠道精选的来历、公司预装

Revision ID: 13a90c226c31
Revises: e1f2a3b4c5d6
Create Date: 2026-10-10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '13a90c226c31'
down_revision: Union[str, None] = 'e1f2a3b4c5d6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'pool_featured_items',
        sa.Column('repo_id', sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column('pool_org', sa.Text(), nullable=False),
        sa.Column('skill_name', sa.Text(), nullable=False),
        sa.Column('source_org', sa.Text(), nullable=True),
        sa.Column('source_name', sa.Text(), nullable=True),
        sa.Column('source_repo_id', sa.BigInteger(), nullable=True),
        sa.Column('curated_by', sa.Text(), nullable=False),
        sa.Column('curated_at', sa.Text(), nullable=False),
        sa.Column('recurated_at', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('repo_id'),
    )
    op.create_index('ix_pool_featured_items_pool_org', 'pool_featured_items', ['pool_org'], unique=False)
    op.create_table(
        'company_presets',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('company_org', sa.Text(), nullable=False),
        sa.Column('repo_id', sa.BigInteger(), nullable=False),
        sa.Column('skill_org', sa.Text(), nullable=False),
        sa.Column('skill_name', sa.Text(), nullable=False),
        sa.Column('set_by', sa.Text(), nullable=False),
        sa.Column('created_at', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('company_org', 'repo_id', name='uq_company_presets_repo'),
    )
    op.create_index('ix_company_presets_company_org', 'company_presets', ['company_org'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_company_presets_company_org', table_name='company_presets')
    op.drop_table('company_presets')
    op.drop_index('ix_pool_featured_items_pool_org', table_name='pool_featured_items')
    op.drop_table('pool_featured_items')

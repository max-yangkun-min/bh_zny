"""skill_owners：bh 自己记 skill 的 owner

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-09-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f6a7b8c9d0e1'
down_revision: Union[str, None] = 'e5f6a7b8c9d0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'skill_owners',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('repo_id', sa.BigInteger(), nullable=False),
        sa.Column('skill_org', sa.Text(), nullable=False),
        sa.Column('skill_name', sa.Text(), nullable=False),
        sa.Column('owner_user_id', sa.Text(), nullable=False),
        sa.Column('origin', sa.Text(), nullable=False),
        sa.Column('created_at', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('skill_org', 'skill_name', name='uq_skill_owners_skill'),
    )
    op.create_index('idx_skill_owners_owner', 'skill_owners', ['owner_user_id'], unique=False)
    op.create_index('idx_skill_owners_repo', 'skill_owners', ['repo_id'], unique=False)


def downgrade() -> None:
    op.drop_index('idx_skill_owners_repo', table_name='skill_owners')
    op.drop_index('idx_skill_owners_owner', table_name='skill_owners')
    op.drop_table('skill_owners')

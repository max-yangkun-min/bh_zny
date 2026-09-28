"""skill_scopes：skill 分享到了哪个 Team / 公司

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-09-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a7b8c9d0e1f2'
down_revision: Union[str, None] = 'f6a7b8c9d0e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'skill_scopes',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('repo_id', sa.BigInteger(), nullable=False),
        sa.Column('skill_org', sa.Text(), nullable=False),
        sa.Column('skill_name', sa.Text(), nullable=False),
        sa.Column('scope_type', sa.Text(), nullable=False),
        sa.Column('scope_id', sa.Text(), nullable=False),
        sa.Column('permission', sa.Text(), nullable=False),
        sa.Column('granted_by', sa.Text(), nullable=False),
        sa.Column('created_at', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('repo_id', 'scope_type', 'scope_id', name='uq_skill_scopes_target'),
    )
    op.create_index('idx_skill_scopes_scope', 'skill_scopes', ['scope_type', 'scope_id'], unique=False)


def downgrade() -> None:
    op.drop_index('idx_skill_scopes_scope', table_name='skill_scopes')
    op.drop_table('skill_scopes')

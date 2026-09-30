"""skill_audit：skill 权限相关动作的审计

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-09-29
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c9d0e1f2a3b4'
down_revision: Union[str, None] = 'b8c9d0e1f2a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'skill_audit',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('at', sa.Text(), nullable=False),
        sa.Column('actor_user_id', sa.Text(), nullable=False),
        sa.Column('action', sa.Text(), nullable=False),
        sa.Column('result', sa.Text(), nullable=False),
        sa.Column('on_behalf', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column('repo_id', sa.BigInteger(), nullable=True),
        sa.Column('skill_org', sa.Text(), nullable=False),
        sa.Column('skill_name', sa.Text(), nullable=False),
        sa.Column('detail', sa.Text(), server_default='', nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_skill_audit_org_at', 'skill_audit', ['skill_org', 'at'], unique=False)
    op.create_index('idx_skill_audit_repo', 'skill_audit', ['repo_id'], unique=False)


def downgrade() -> None:
    op.drop_index('idx_skill_audit_repo', table_name='skill_audit')
    op.drop_index('idx_skill_audit_org_at', table_name='skill_audit')
    op.drop_table('skill_audit')

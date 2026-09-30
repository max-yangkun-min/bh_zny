"""skill_audit：(skill_org, id) 索引，对齐审计查询页的筛选和翻页

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
Create Date: 2026-09-30
"""
from typing import Sequence, Union

from alembic import op


revision: str = 'd0e1f2a3b4c5'
down_revision: Union[str, None] = 'c9d0e1f2a3b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index('idx_skill_audit_org_id', 'skill_audit', ['skill_org', 'id'], unique=False)
    op.drop_index('idx_skill_audit_org_at', table_name='skill_audit')  # 没人按时间筛，只按 id 翻页


def downgrade() -> None:
    op.create_index('idx_skill_audit_org_at', 'skill_audit', ['skill_org', 'at'], unique=False)
    op.drop_index('idx_skill_audit_org_id', table_name='skill_audit')

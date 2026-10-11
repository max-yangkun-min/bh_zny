"""skill_archives 补 owner_origin / display_name 快照：同名新建会改写按名字唯一的 owner 登记

Revision ID: 7d9e1f3a5b42
Revises: 6c8d0e2f4a31
Create Date: 2026-10-11
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '7d9e1f3a5b42'
down_revision: Union[str, None] = '6c8d0e2f4a31'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BACKFILL_ORIGIN = (
    "UPDATE skill_archives SET owner_origin = "
    "(SELECT o.origin FROM skill_owners o WHERE o.repo_id = skill_archives.repo_id) "
    "WHERE owner_origin IS NULL"
)


def upgrade() -> None:
    with op.batch_alter_table('skill_archives') as batch:
        batch.add_column(sa.Column('owner_origin', sa.Text(), nullable=True))
        batch.add_column(sa.Column('display_name', sa.Text(), nullable=True))
    # 已经在归档区里的：趁 owner 登记还指着它，把 origin 补进快照（之后同名新建会改写那一行）
    op.execute(BACKFILL_ORIGIN)


def downgrade() -> None:
    with op.batch_alter_table('skill_archives') as batch:
        batch.drop_column('display_name')
        batch.drop_column('owner_origin')

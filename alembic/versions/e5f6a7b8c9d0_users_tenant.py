"""users 加 pool_id / org_id：随每次请求从 bo 令牌同步的租户归属

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-09-21
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e5f6a7b8c9d0'
down_revision: Union[str, None] = 'd4e5f6a7b8c9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('users') as batch:
        batch.add_column(sa.Column('pool_id', sa.Text(), nullable=True))
        batch.add_column(sa.Column('org_id', sa.Text(), nullable=True))
    op.create_index('idx_users_org_id', 'users', ['org_id'])


def downgrade() -> None:
    op.drop_index('idx_users_org_id', table_name='users')
    with op.batch_alter_table('users') as batch:
        batch.drop_column('org_id')
        batch.drop_column('pool_id')

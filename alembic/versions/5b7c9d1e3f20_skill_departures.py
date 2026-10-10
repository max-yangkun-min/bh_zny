"""skill_departures：owner 离开公司时留在公司、待处理的 skill

Revision ID: 5b7c9d1e3f20
Revises: 13a90c226c31
Create Date: 2026-10-10
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '5b7c9d1e3f20'
down_revision: Union[str, None] = '13a90c226c31'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'skill_departures',
        sa.Column('repo_id', sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column('company_org', sa.Text(), nullable=False),
        sa.Column('skill_name', sa.Text(), nullable=False),
        sa.Column('former_owner_user_id', sa.Text(), nullable=False),
        sa.Column('copy_name', sa.Text(), nullable=True),
        sa.Column('copy_temp', sa.Text(), nullable=True),
        sa.Column('copied', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column('created_at', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('repo_id'),
    )
    op.create_index('ix_skill_departures_company_org', 'skill_departures', ['company_org'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_skill_departures_company_org', table_name='skill_departures')
    op.drop_table('skill_departures')

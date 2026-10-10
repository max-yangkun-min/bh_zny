"""skill_archives：删除进归档区；skill_departures.copy_error：副本送不了的原因

Revision ID: 6c8d0e2f4a31
Revises: 5b7c9d1e3f20
Create Date: 2026-10-11
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '6c8d0e2f4a31'
down_revision: Union[str, None] = '5b7c9d1e3f20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'skill_archives',
        sa.Column('repo_id', sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column('org', sa.Text(), nullable=False),
        sa.Column('owner_gitea_id', sa.BigInteger(), nullable=True),
        sa.Column('skill_name', sa.Text(), nullable=False),
        sa.Column('repo_name', sa.Text(), nullable=False),
        sa.Column('state', sa.Text(), nullable=False),
        sa.Column('collaborators', sa.Text(), nullable=False),
        sa.Column('owner_user_id', sa.Text(), nullable=True),
        sa.Column('archived_by', sa.Text(), nullable=False),
        sa.Column('archived_at', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('repo_id'),
    )
    op.create_index('ix_skill_archives_org', 'skill_archives', ['org'], unique=False)
    with op.batch_alter_table('skill_departures') as batch:
        batch.add_column(sa.Column('copy_error', sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('skill_departures') as batch:
        batch.drop_column('copy_error')
    op.drop_index('ix_skill_archives_org', table_name='skill_archives')
    op.drop_table('skill_archives')

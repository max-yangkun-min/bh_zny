"""registry resources (plugins / workflows / hooks)

Revision ID: b7c1d2e3f4a5
Revises: a82f7a6092c8
Create Date: 2026-08-24
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b7c1d2e3f4a5'
down_revision: Union[str, None] = 'a82f7a6092c8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'registry_resources',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('owner', sa.Text(), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('display_name', sa.Text(), nullable=False),
        sa.Column('version', sa.Text(), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('keywords_json', sa.Text(), nullable=False),
        sa.Column('extras_json', sa.Text(), nullable=False),
        sa.Column('digest', sa.Text(), nullable=False),
        sa.Column('created_at', sa.Text(), nullable=False),
        sa.Column('updated_at', sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner', 'kind', 'name', name='uq_registry_owner_kind_name'),
    )
    op.create_index('ix_registry_resources_owner', 'registry_resources', ['owner'])
    op.create_table(
        'registry_installs',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('resource_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(['resource_id'], ['registry_resources.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'resource_id', name='uq_registry_install_user_resource'),
    )
    op.create_index('ix_registry_installs_user_id', 'registry_installs', ['user_id'])


def downgrade() -> None:
    op.drop_index('ix_registry_installs_user_id', table_name='registry_installs')
    op.drop_table('registry_installs')
    op.drop_index('ix_registry_resources_owner', table_name='registry_resources')
    op.drop_table('registry_resources')

"""Company final preset snapshots and install provenance."""
from alembic import op
import sqlalchemy as sa

revision = "8e0a2c4d6f81"
down_revision = "7d9e1f3a5b42"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("company_preset_policies",
                    sa.Column("company_org", sa.String(), primary_key=True),
                    sa.Column("revision", sa.Integer(), nullable=False),
                    sa.Column("updated_by", sa.String(), nullable=False),
                    sa.Column("updated_at", sa.String(), nullable=False))
    op.create_table("skill_install_intents",
                    sa.Column("user_id", sa.Text(), primary_key=True),
                    sa.Column("repo", sa.Text(), primary_key=True),
                    sa.Column("source", sa.Text(), nullable=False),
                    sa.Column("skill_org", sa.Text(), nullable=False),
                    sa.Column("repo_name", sa.Text(), nullable=False))


def downgrade():
    op.drop_table("skill_install_intents")
    op.drop_table("company_preset_policies")

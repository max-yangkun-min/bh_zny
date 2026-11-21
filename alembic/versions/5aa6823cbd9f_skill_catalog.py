"""Skill catalog projection and reconciliation checkpoint."""

from alembic import op
import sqlalchemy as sa

revision = "5aa6823cbd9f"
down_revision = "8e0a2c4d6f81"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "skill_catalog",
        sa.Column("repo_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("owner_login", sa.String(), nullable=False),
        sa.Column("owner_key", sa.String(), nullable=False),
        sa.Column("owner_display_name", sa.String(), nullable=False),
        sa.Column("repo_name", sa.String(), nullable=False),
        sa.Column("repo_key", sa.String(), nullable=False),
        sa.Column("skill_name", sa.String(), nullable=False),
        sa.Column("skill_id", sa.String(), nullable=False),
        sa.Column("display_name", sa.String(), nullable=False),
        sa.Column("blurb", sa.String(), nullable=False),
        sa.Column("category", sa.String()),
        sa.Column("topics", sa.JSON(), nullable=False),
        sa.Column("preinstalled", sa.Boolean(), nullable=False),
        sa.Column("locked", sa.Boolean(), nullable=False),
        sa.Column("private", sa.Boolean(), nullable=False),
        sa.Column("internal", sa.Boolean(), nullable=False),
        sa.Column("archived", sa.Boolean(), nullable=False),
        sa.Column("stars_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String()),
        sa.Column("updated_at", sa.String()),
        sa.Column("synced_at", sa.String(), nullable=False),
    )
    op.create_index("ix_skill_catalog_owner_repo", "skill_catalog", ["owner_key", "repo_key"], unique=True)
    op.create_index("ix_skill_catalog_category", "skill_catalog", ["category"])
    op.create_table(
        "skill_catalog_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("reconciled_at", sa.String()),
    )

    op.create_table(
        "skill_catalog_orgs",
        sa.Column("owner_key", sa.String(), primary_key=True),
        sa.Column("visibility", sa.String(), nullable=False),
    )
    op.create_table(
        "skill_catalog_teams",
        sa.Column("team_key", sa.String(), primary_key=True),
        sa.Column("org_key", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("includes_all", sa.Boolean(), nullable=False),
        sa.Column("admin", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_skill_catalog_teams_org_key", "skill_catalog_teams", ["org_key"])
    op.create_table(
        "skill_catalog_memberships",
        sa.Column("username", sa.String(), primary_key=True),
        sa.Column("kind", sa.String(), primary_key=True),
        sa.Column("scope_key", sa.String(), primary_key=True),
    )
    op.create_table(
        "skill_catalog_team_repos",
        sa.Column("repo_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("team_key", sa.String(), primary_key=True),
    )
    op.create_table(
        "skill_catalog_repo_users",
        sa.Column("repo_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("kind", sa.String(), primary_key=True),
        sa.Column("username", sa.String(), primary_key=True),
        sa.Column("admin", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_skill_catalog_repo_users_login_kind", "skill_catalog_repo_users", ["username", "kind"])


def downgrade():
    op.drop_table("skill_catalog_repo_users")
    op.drop_table("skill_catalog_team_repos")
    op.drop_table("skill_catalog_memberships")
    op.drop_table("skill_catalog_teams")
    op.drop_table("skill_catalog_orgs")
    op.drop_table("skill_catalog_state")
    op.drop_table("skill_catalog")

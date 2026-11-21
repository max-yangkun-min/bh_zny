"""BH's projection of Gitea repository metadata and the reconciliation checkpoint."""

import sqlalchemy as sa
from sqlmodel import Field, SQLModel


class SkillCatalogEntry(SQLModel, table=True):
    __tablename__ = "skill_catalog"
    __table_args__ = (
        sa.Index("ix_skill_catalog_owner_repo", "owner_key", "repo_key", unique=True),
        sa.Index("ix_skill_catalog_category", "category"),
    )

    repo_id: int = Field(sa_column=sa.Column(sa.BigInteger, primary_key=True, autoincrement=False))
    owner_login: str
    owner_key: str
    owner_display_name: str
    repo_name: str
    repo_key: str
    skill_name: str
    skill_id: str
    display_name: str
    blurb: str
    category: str | None = None
    topics: list[str] = Field(sa_column=sa.Column(sa.JSON, nullable=False))
    preinstalled: bool
    locked: bool
    private: bool
    internal: bool
    archived: bool
    stars_count: int
    created_at: str | None = None
    updated_at: str | None = None
    synced_at: str


class SkillCatalogState(SQLModel, table=True):
    __tablename__ = "skill_catalog_state"

    id: int = Field(primary_key=True)
    revision: int
    reconciled_at: str | None = None


class SkillCatalogOrg(SQLModel, table=True):
    __tablename__ = "skill_catalog_orgs"

    owner_key: str = Field(primary_key=True)
    visibility: str


class SkillCatalogTeam(SQLModel, table=True):
    __tablename__ = "skill_catalog_teams"

    team_key: str = Field(primary_key=True)
    org_key: str = Field(index=True)
    name: str
    includes_all: bool
    admin: bool


class SkillCatalogMembership(SQLModel, table=True):
    __tablename__ = "skill_catalog_memberships"

    username: str = Field(primary_key=True)
    kind: str = Field(primary_key=True)  # org or team
    scope_key: str = Field(primary_key=True)


class SkillCatalogTeamRepo(SQLModel, table=True):
    __tablename__ = "skill_catalog_team_repos"

    repo_id: int = Field(sa_column=sa.Column(sa.BigInteger, primary_key=True, autoincrement=False))
    team_key: str = Field(primary_key=True)


class SkillCatalogRepoUser(SQLModel, table=True):
    __tablename__ = "skill_catalog_repo_users"
    __table_args__ = (sa.Index("ix_skill_catalog_repo_users_login_kind", "username", "kind"),)

    repo_id: int = Field(sa_column=sa.Column(sa.BigInteger, primary_key=True, autoincrement=False))
    kind: str = Field(primary_key=True)  # collaborator or star
    username: str = Field(primary_key=True)
    admin: bool = False

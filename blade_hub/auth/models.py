"""Auth 子系统的 ORM 表模型（users / oauth_accounts）。

用**独立的 metadata**（AuthBase，非 resources 的 SQLModel.metadata）：这样 resources
engine 的 create_all 不会误建 auth 表，两个逻辑库互不串味。
- SQLite（默认）：auth 走自己的文件（auth_db_path），create_all 幂等，匹配存量库。
- PG（配了 DATABASE_URL）：auth 与 resources 共用一个库，表由 Alembic 建。

列定义精确对齐原裸 SQL 的 schema（含历史 ALTER 补的 gitea_* / presets_installed_at），
存量 sqlite 库上 create_all(checkfirst) 不冲突、老数据可直接读。
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase


class AuthBase(DeclarativeBase):
    pass


class AuthUser(AuthBase):
    __tablename__ = "users"
    # 索引名与 Alembic 迁移、SQLite 补列逻辑保持同一个 idx_users_org_id，
    # 别用 index=True（会生成 ix_users_org_id，与另一处重复建两个等价索引）。
    __table_args__ = (sa.Index("idx_users_org_id", "org_id"),)

    id = sa.Column(sa.Text(), primary_key=True)
    username = sa.Column(sa.Text(), nullable=False, unique=True)
    password_hash = sa.Column(sa.Text(), nullable=False, server_default="")
    avatar_url = sa.Column(sa.Text(), nullable=True)
    created_at = sa.Column(sa.Text(), nullable=False)
    # 租户归属，来自 bo 令牌的 pool_id（渠道）/ org_id（组织=公司），每次请求同步。
    # NULL = 令牌里没有（老 bo / 关认证 / 本地模式）；空串 = 有令牌但未归属组织（个人用户）。
    pool_id = sa.Column(sa.Text(), nullable=True)
    org_id = sa.Column(sa.Text(), nullable=True)


class OAuthAccount(AuthBase):
    __tablename__ = "oauth_accounts"
    __table_args__ = (
        sa.UniqueConstraint("provider", "provider_user_id", name="uq_oauth_provider_sub"),
        sa.Index("idx_oauth_accounts_user_id", "user_id"),
        sa.Index("idx_oauth_accounts_union_id", "union_id"),
        # 跨进程屏障：一个 gitea_username 只能属于一个 user_id。NULL 不参与唯一性
        # （"未分配"可共存），故用 partial unique index。sqlite/pg 各给一次 where；
        # 达梦不支持部分索引，届时改生成列 + 普通 UNIQUE。
        sa.Index(
            "idx_oauth_accounts_gitea_username",
            "gitea_username",
            unique=True,
            sqlite_where=sa.text("gitea_username IS NOT NULL"),
            postgresql_where=sa.text("gitea_username IS NOT NULL"),
        ),
    )

    # 原裸 SQL 是 INTEGER PRIMARY KEY AUTOINCREMENT；ORM 用自增整型主键（PG=identity）。
    id = sa.Column(sa.Integer(), primary_key=True, autoincrement=True)
    user_id = sa.Column(sa.Text(), nullable=False)
    provider = sa.Column(sa.Text(), nullable=False)
    provider_user_id = sa.Column(sa.Text(), nullable=False)
    union_id = sa.Column(sa.Text(), nullable=True)
    provider_username = sa.Column(sa.Text(), nullable=True)
    avatar_url = sa.Column(sa.Text(), nullable=True)
    created_at = sa.Column(sa.Text(), nullable=False)
    # Gitea 凭证（历史 ALTER 补列）
    gitea_username = sa.Column(sa.Text(), nullable=True)
    gitea_pat_encrypted = sa.Column(sa.Text(), nullable=True)
    gitea_pat_scope_version = sa.Column(sa.Integer(), nullable=True)
    # 旧「每人一次」预装标志。新逻辑按 skill 记（PresetInstall）；此列只在切换时读：
    # 有值且 preset_installs 里还没有哨兵行 = 老用户，把当时的精选登记为已处理、不补装。
    # 切换完成**不清**此列——滚动升级期间旧副本见它为空会把所有预装重 star 一遍。
    presets_installed_at = sa.Column(sa.Text(), nullable=True)


LEGACY_CUTOVER_DONE = "*"  # 不可能与真实 "org/skill--xxx" 撞


class PresetInstall(AuthBase):
    """预装已处理记录：(用户, 精选 repo) 一行。有行 = 这个 skill 已替该用户装过（或
    登记为不再碰）——用户事后卸载不重装；之后新标为预装的 skill 没行，下次登录补装。"""

    __tablename__ = "preset_installs"

    user_id = sa.Column(sa.Text(), primary_key=True)
    # Gitea repo id（字符串）——同名重建的仓是新 id 自然失配，改名/转移 id 不变；
    # LEGACY_CUTOVER_DONE 哨兵 = 老用户切换已完成
    repo = sa.Column(sa.Text(), primary_key=True)
    created_at = sa.Column(sa.Text(), nullable=False)


AUTOMATIC_INSTALL_SOURCES = ("automatic", "company_automatic")
AUTOMATIC_REMOVED_SOURCES = ("automatic_removed", "company_automatic_removed")


class SkillInstallIntent(AuthBase):
    """来源明确的新安装意图；缺记录的旧安装不得当成系统预装收回。"""
    __tablename__ = "skill_install_intents"
    user_id = sa.Column(sa.Text(), primary_key=True)
    repo = sa.Column(sa.Text(), primary_key=True)
    source = sa.Column(sa.Text(), nullable=False)  # automatic / company_automatic, corresponding *_removed / manual / manual_removed / legacy
    skill_org = sa.Column(sa.Text(), nullable=False)
    repo_name = sa.Column(sa.Text(), nullable=False)

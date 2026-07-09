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

    id = sa.Column(sa.Text(), primary_key=True)
    username = sa.Column(sa.Text(), nullable=False, unique=True)
    password_hash = sa.Column(sa.Text(), nullable=False, server_default="")
    avatar_url = sa.Column(sa.Text(), nullable=True)
    created_at = sa.Column(sa.Text(), nullable=False)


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
    presets_installed_at = sa.Column(sa.Text(), nullable=True)

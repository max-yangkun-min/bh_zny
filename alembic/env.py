"""Alembic 环境。

DB URL 运行期从 ``blade_hub.config.settings`` 解析（非 alembic.ini），与应用一致：
默认 sqlite 文件，配了 ``BLADE_HUB_DATABASE_URL`` 则 PG/达梦。

应用用 async 驱动（aiosqlite/asyncpg）；迁移用**同步**驱动（sqlite3/psycopg），
所以这里把 async URL 转成同步版本再连。
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from blade_hub.config import settings
from blade_hub.database import build_database_url

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# side-effect import：把每个表挂到各自 metadata 上，autogenerate 才看得到。
# resources 走 SQLModel.metadata，auth 走独立的 AuthBase.metadata（避免互相 create_all
# 串味）；PG 统一库两套表都由本链建，故 target 传两个 metadata。
from sqlmodel import SQLModel  # noqa: E402
from blade_hub import resource_models  # noqa: E402, F401
from blade_hub import skill_share_models  # noqa: E402, F401
from blade_hub import skill_acl_models  # noqa: E402, F401
from blade_hub import skill_catalog_models  # noqa: E402, F401
from blade_hub import skill_stats_models  # noqa: E402, F401
from blade_hub.registry import models as registry_models  # noqa: E402, F401
from blade_hub.auth.models import AuthBase  # noqa: E402

target_metadata = [SQLModel.metadata, AuthBase.metadata]


def _sync_url() -> str:
    """应用的 async URL → 迁移用的同步 URL。"""
    url = build_database_url(settings.resources_db_url_or_path())
    if url.startswith("sqlite+aiosqlite://"):
        return url.replace("sqlite+aiosqlite://", "sqlite://", 1)
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)
    return url  # dm+dmPython 等本就是同步驱动，原样用


def run_migrations_offline() -> None:
    url = _sync_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=url.startswith("sqlite"),
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = _sync_url()
    section = config.get_section(config.config_ini_section) or {}
    section["sqlalchemy.url"] = url
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=url.startswith("sqlite"),
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()

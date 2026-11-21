"""Async SQLite engine + session factory for the ``resources`` table.

只服务 resource 子系统：用户私有的 datasource / tool / knowledge_base /
agent 等元数据 + 凭据。auth 仍走 ``auth/db.py`` 的裸 sqlite3，互不干扰
（两套接的是不同的 sqlite 文件）。
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path

from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool, StaticPool
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from .config import settings


def build_database_url(db_path: str | Path) -> str:
    raw = str(db_path)
    if raw.startswith("sqlite+aiosqlite://"):
        return raw
    if raw.startswith("sqlite://"):
        return raw.replace("sqlite://", "sqlite+aiosqlite://", 1)
    if raw == ":memory:":
        return "sqlite+aiosqlite:///:memory:"
    # PG：给 async engine 补 asyncpg 驱动（psycopg 仅 Alembic 同步迁移用）。
    if raw.startswith("postgresql+"):
        return raw
    if raw.startswith("postgresql://") or raw.startswith("postgres://"):
        return raw.replace("postgres://", "postgresql://", 1).replace(
            "postgresql://", "postgresql+asyncpg://", 1
        )
    # 其它已带 driver 的 URL（如 dm+dmPython://）原样透传。
    if "://" in raw:
        return raw
    return f"sqlite+aiosqlite:///{raw}"


def _is_memory_sqlite_url(database_url: str) -> bool:
    return ":memory:" in database_url or "mode=memory" in database_url


def _attach_sqlite_pragmas(engine: AsyncEngine, database_url: str) -> None:
    if not database_url.startswith("sqlite"):
        return

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            if not _is_memory_sqlite_url(database_url):
                cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=5000")
        finally:
            cursor.close()


def create_engine_and_session_factory(
    db_path: str | Path | None = None,
) -> tuple[str, AsyncEngine, async_sessionmaker[AsyncSession]]:
    # 默认走统一 URL（database_url 配了就是它，否则老 sqlite 文件）——这样 configure_database()
    # 无参调用（seed 脚本、测试重配）也遵守 BLADE_HUB_DATABASE_URL，不会偷偷落回 sqlite。
    database_url = build_database_url(db_path or settings.resources_db_url_or_path())
    connect_args: dict[str, object] = {}
    engine_kwargs: dict[str, object] = {}

    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        if _is_memory_sqlite_url(database_url):
            engine_kwargs["poolclass"] = StaticPool
    else:
        # 盒子上 PG 连接=进程，摁住连接数：resources engine 最多 pool_size+max_overflow。
        # 与 auth engine（另一套池）合计需 <= PG max_connections（见 deploy/postgres）。
        engine_kwargs["pool_size"] = 5
        engine_kwargs["max_overflow"] = 5
        engine_kwargs["pool_pre_ping"] = True

    engine = create_async_engine(database_url, connect_args=connect_args, **engine_kwargs)
    _attach_sqlite_pragmas(engine, database_url)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    return database_url, engine, session_factory


database_url, engine, async_session_factory = create_engine_and_session_factory()


def configure_database(db_path: str | Path | None = None) -> None:
    """重建 engine 用——测试场景切换到 :memory: 时调用。"""
    global database_url, engine, async_session_factory
    database_url, engine, async_session_factory = create_engine_and_session_factory(db_path)


def _run_alembic_upgrade() -> None:
    """跑 `alembic upgrade head`（同步驱动，env.py 自行从 settings 取 URL）。

    非 sqlite（PG/达梦）的 schema 唯一真源是 Alembic。用绝对 script_location，
    不依赖启动 CWD。

    多 worker/多副本同时首启同一个空 PG 会并发 CREATE TABLE 撞车——PG 下用
    pg_advisory_lock 串行化：先抢到锁的建表，其余阻塞到它 upgrade 完（再跑即 no-op）。
    """
    from alembic import command
    from alembic.config import Config

    root = Path(__file__).resolve().parent.parent  # 仓库根，含 alembic/ 与 alembic.ini
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))

    # 与应用同源的同步 URL（asyncpg→psycopg / aiosqlite→sqlite）判方言。
    sync_url = build_database_url(settings.resources_db_url_or_path())
    if sync_url.startswith("postgresql+asyncpg://"):
        sync_url = sync_url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)

    if not sync_url.startswith("postgresql"):
        command.upgrade(cfg, "head")
        return

    # PG：持一把跨进程 advisory 锁跑 upgrade（锁按固定 key，全库唯一）。
    from sqlalchemy import create_engine, text

    _LOCK_KEY = 728312  # blade-hub schema-migration 专用，任意固定常量
    lock_engine = create_engine(sync_url, poolclass=NullPool)
    try:
        with lock_engine.connect() as conn:
            conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": _LOCK_KEY})
            conn.commit()
            try:
                command.upgrade(cfg, "head")
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": _LOCK_KEY})
                conn.commit()
    finally:
        lock_engine.dispose()


async def init_db() -> None:
    # 导入触发 SQLModel.metadata 注册表；不导入则 create_all 看不到这些表。
    from . import resource_models  # noqa: F401
    from . import skill_share_models  # noqa: F401
    from . import skill_acl_models  # noqa: F401
    from . import skill_catalog_models  # noqa: F401
    from . import skill_stats_models  # noqa: F401
    from .registry import models as registry_models  # noqa: F401

    # 非 sqlite（PG/达梦）：schema 由 Alembic 管，跑 migrations（全新库从空建全量）。
    if not database_url.startswith("sqlite"):
        _run_alembic_upgrade()
        return

    # SQLite：保持原有 create_all + 老库补列逻辑，存量盒子零回归；内存库直接建表。
    if not _is_memory_sqlite_url(database_url):
        db_file = Path(database_url.split("///", 1)[1].split("?", 1)[0])
        db_file.parent.mkdir(parents=True, exist_ok=True)

    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
        # create_all 不会给已存在的表加列。给老 resources.db 补 3 个测试状态列。
        # 先 PRAGMA 查现有列只补缺的——避免「列已存在」的报错污染事务连接。
        # 老 skill_departures 补 copy_error（迁移 6c8d0e2f4a31 管 PG / 达梦）；skill_archives 补快照列（7d9e1f3a5b42）
        for table, col, decl in (
            ("resources", "last_tested_at", "TEXT"),
            ("resources", "last_test_ok", "BOOLEAN"),
            ("resources", "last_test_level", "TEXT"),
            ("resources", "last_test_msg", "TEXT"),
            ("skill_departures", "copy_error", "TEXT"),
            ("skill_archives", "owner_origin", "TEXT"),
            ("skill_archives", "display_name", "TEXT"),
        ):
            rows = await conn.exec_driver_sql(f"PRAGMA table_info({table})")
            if col in {r[1] for r in rows}:
                continue
            try:
                await conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            except OperationalError:
                # 多 worker 同时首启同一旧库：另一个 worker 先 ADD 了这列，这里
                # 撞 "duplicate column name"。SQLite 下失败的 DDL 不污染事务，吞掉即可。
                pass
        # skill_archives 新补的 owner_origin：趁 owner 登记还指着归档的仓库，把 origin 补进快照（同 7d9e1f3a5b42）
        try:
            await conn.exec_driver_sql(
                "UPDATE skill_archives SET owner_origin = "
                "(SELECT o.origin FROM skill_owners o WHERE o.repo_id = skill_archives.repo_id) "
                "WHERE owner_origin IS NULL"
            )
        except OperationalError:
            pass
        # create_all 也不会改已有表的索引。skill_audit 的翻页索引换成 (skill_org, id)
        # （迁移 d0e1f2a3b4c5 管 PG / 达梦，这里管老的 sqlite 库）。IF EXISTS 幂等，多 worker 同启也没事
        for ddl in (
            "CREATE INDEX IF NOT EXISTS idx_skill_audit_org_id ON skill_audit (skill_org, id)",
            "DROP INDEX IF EXISTS idx_skill_audit_org_at",
        ):
            try:
                await conn.exec_driver_sql(ddl)
            except OperationalError:
                pass


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_factory() as session:
        yield session

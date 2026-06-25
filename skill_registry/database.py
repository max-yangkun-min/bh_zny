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
from sqlalchemy.pool import StaticPool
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
    database_url = build_database_url(db_path or settings.resources_db_path)
    connect_args: dict[str, object] = {}
    engine_kwargs: dict[str, object] = {}

    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        if _is_memory_sqlite_url(database_url):
            engine_kwargs["poolclass"] = StaticPool

    engine = create_async_engine(database_url, connect_args=connect_args, **engine_kwargs)
    _attach_sqlite_pragmas(engine, database_url)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    return database_url, engine, session_factory


database_url, engine, async_session_factory = create_engine_and_session_factory()


def configure_database(db_path: str | Path | None = None) -> None:
    """重建 engine 用——测试场景切换到 :memory: 时调用。"""
    global database_url, engine, async_session_factory
    database_url, engine, async_session_factory = create_engine_and_session_factory(db_path)


async def init_db() -> None:
    # 导入触发 SQLModel.metadata 注册表；不导入则 create_all 看不到这些表。
    from . import resource_models  # noqa: F401
    from . import skill_share_models  # noqa: F401
    from . import skill_stats_models  # noqa: F401

    if database_url.startswith("sqlite") and not _is_memory_sqlite_url(database_url):
        db_file = Path(database_url.split("///", 1)[1].split("?", 1)[0])
        db_file.parent.mkdir(parents=True, exist_ok=True)

    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
        # create_all 不会给已存在的表加列。给老 resources.db 补 3 个测试状态列。
        # 先 PRAGMA 查现有列只补缺的——避免「列已存在」的报错污染事务连接。
        rows = await conn.exec_driver_sql("PRAGMA table_info(resources)")
        have = {r[1] for r in rows}
        for col, decl in (
            ("last_tested_at", "TEXT"),
            ("last_test_ok", "BOOLEAN"),
            ("last_test_level", "TEXT"),
            ("last_test_msg", "TEXT"),
        ):
            if col in have:
                continue
            try:
                await conn.exec_driver_sql(f"ALTER TABLE resources ADD COLUMN {col} {decl}")
            except OperationalError:
                # 多 worker 同时首启同一旧库：另一个 worker 先 ADD 了这列，这里
                # 撞 "duplicate column name"。SQLite 下失败的 DDL 不污染事务，吞掉即可。
                pass


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_factory() as session:
        yield session

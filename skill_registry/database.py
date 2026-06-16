"""Async SQLite engine + session factory for the ``resources`` table.

只服务 resource 子系统：用户私有的 datasource / tool / knowledge_base /
agent 等元数据 + 凭据。auth 仍走 ``auth/db.py`` 的裸 sqlite3，互不干扰
（两套接的是不同的 sqlite 文件）。
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from pathlib import Path

from sqlalchemy import event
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

    if database_url.startswith("sqlite") and not _is_memory_sqlite_url(database_url):
        db_file = Path(database_url.split("///", 1)[1].split("?", 1)[0])
        db_file.parent.mkdir(parents=True, exist_ok=True)

    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_factory() as session:
        yield session

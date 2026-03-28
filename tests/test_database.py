from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from skill_registry import database
from skill_registry.tool_models import HealthCheckLog, Tool, ToolProvider


@pytest_asyncio.fixture
async def initialized_db():
    database.configure_database("sqlite:///:memory:")
    await database.init_db()
    try:
        yield
    finally:
        await database.engine.dispose()


@pytest.mark.asyncio
async def test_init_db_creates_tables(initialized_db):
    async with database.engine.begin() as conn:
        result = await conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        tables = {row[0] for row in result.fetchall()}

    assert {"health_check_logs", "tool_providers", "tools"} <= tables


@pytest.mark.asyncio
async def test_tool_provider_tool_and_health_check_log_crud(initialized_db):
    async with database.async_session_factory() as session:
        provider = ToolProvider(
            provider_type="mcp",
            name="Test MCP",
            description="Provider description",
            normalized_url="http://localhost:8001/mcp",
            config_json='{"transport":"streamable_http"}',
            secrets_json="{}",
            tags="core,mcp",
        )
        session.add(provider)
        await session.commit()
        await session.refresh(provider)

        tool = Tool(
            provider_id=provider.id,
            tool_key="echo",
            name="echo",
            description="Echo tool",
            input_schema_json='{"type":"object"}',
            extra_json="{}",
        )
        log = HealthCheckLog(
            provider_id=provider.id,
            status="healthy",
            message="ok",
            latency_ms=25,
        )
        session.add(tool)
        session.add(log)
        await session.commit()

        stored_provider = (
            await session.exec(select(ToolProvider).where(ToolProvider.id == provider.id))
        ).one()
        stored_tool = (await session.exec(select(Tool).where(Tool.provider_id == provider.id))).one()
        stored_log = (
            await session.exec(
                select(HealthCheckLog).where(HealthCheckLog.provider_id == provider.id)
            )
        ).one()

        assert stored_provider.health_status == "unknown"
        assert stored_tool.tool_key == "echo"
        assert stored_log.status == "healthy"

        stored_provider.health_status = "healthy"
        stored_provider.health_message = "reachable"
        await session.commit()
        await session.refresh(stored_provider)

        assert stored_provider.health_status == "healthy"
        assert stored_provider.health_message == "reachable"

        await session.delete(stored_provider)
        await session.commit()

        remaining_tools = (await session.exec(select(Tool))).all()
        remaining_logs = (await session.exec(select(HealthCheckLog))).all()

        assert remaining_tools == []
        assert remaining_logs == []


@pytest.mark.asyncio
async def test_unique_constraints(initialized_db):
    async with database.async_session_factory() as session:
        provider = ToolProvider(
            provider_type="openapi",
            name="Provider A",
            description="",
            normalized_url="https://example.com/api",
            config_json='{"openapi_url":"https://example.com/api/openapi.json"}',
            secrets_json="{}",
            tags="",
        )
        session.add(provider)
        await session.commit()
        await session.refresh(provider)
        provider_id = provider.id

        duplicate_provider = ToolProvider(
            provider_type="openapi",
            name="Provider B",
            description="",
            normalized_url="https://example.com/api",
            config_json="{}",
            secrets_json="{}",
            tags="",
        )
        session.add(duplicate_provider)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

        tool = Tool(
            provider_id=provider_id,
            tool_key="get:/users",
            name="get_users",
            description="",
            input_schema_json="{}",
            extra_json='{"method":"GET","path":"/users"}',
        )
        session.add(tool)
        await session.commit()

        duplicate_tool = Tool(
            provider_id=provider_id,
            tool_key="get:/users",
            name="duplicate",
            description="",
            input_schema_json="{}",
            extra_json="{}",
        )
        session.add(duplicate_tool)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

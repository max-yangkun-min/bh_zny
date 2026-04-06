"""Tests for the unified resource models: Resource, DiscoveredTool, ResourceHealthLog."""

from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from skill_registry import database
from skill_registry.resource_models import DiscoveredTool, Resource, ResourceHealthLog


@pytest_asyncio.fixture
async def initialized_db():
    database.configure_database("sqlite:///:memory:")
    await database.init_db()
    try:
        yield
    finally:
        await database.engine.dispose()


# ---------------------------------------------------------------------------
# Table creation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_init_db_creates_resource_tables(initialized_db):
    async with database.engine.begin() as conn:
        result = await conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )
        tables = {row[0] for row in result.fetchall()}

    assert {"resources", "discovered_tools", "resource_health_logs"} <= tables


# ---------------------------------------------------------------------------
# CRUD on Resource
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_resource_crud(initialized_db):
    async with database.async_session_factory() as session:
        resource = Resource(
            type="datasource",
            subtype="db",
            driver="mysql",
            name="Test MySQL",
            description="Test datasource",
            tags="core,db",
            config_json='{"host":"localhost","port":3306}',
            secrets_json='{"password":"secret"}',
        )
        session.add(resource)
        await session.commit()
        await session.refresh(resource)

        assert resource.id is not None
        assert resource.status == "unknown"
        assert resource.created_at is not None
        assert resource.updated_at is not None

        # Read
        stored = await session.get(Resource, resource.id)
        assert stored is not None
        assert stored.name == "Test MySQL"
        assert stored.type == "datasource"
        assert stored.subtype == "db"
        assert stored.driver == "mysql"

        # Update
        stored.name = "Updated MySQL"
        stored.description = "Updated description"
        await session.commit()
        await session.refresh(stored)
        assert stored.name == "Updated MySQL"

        # Delete
        await session.delete(stored)
        await session.commit()

        deleted = await session.get(Resource, resource.id)
        assert deleted is None


# ---------------------------------------------------------------------------
# DiscoveredTool and ResourceHealthLog CRUD
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_discovered_tool_and_health_log_crud(initialized_db):
    async with database.async_session_factory() as session:
        resource = Resource(
            type="tool",
            subtype="mcp",
            name="Test MCP",
            description="MCP provider",
            config_json='{"url":"http://localhost:8001","transport":"streamable_http"}',
        )
        session.add(resource)
        await session.commit()
        await session.refresh(resource)

        tool = DiscoveredTool(
            resource_id=resource.id,
            tool_key="echo",
            name="echo",
            description="Echo tool",
            input_schema_json='{"type":"object"}',
        )
        log = ResourceHealthLog(
            resource_id=resource.id,
            status="healthy",
            message="ok",
            latency_ms=25,
        )
        session.add(tool)
        session.add(log)
        await session.commit()

        stored_tool = (
            await session.exec(
                select(DiscoveredTool).where(DiscoveredTool.resource_id == resource.id)
            )
        ).one()
        stored_log = (
            await session.exec(
                select(ResourceHealthLog).where(ResourceHealthLog.resource_id == resource.id)
            )
        ).one()

        assert stored_tool.tool_key == "echo"
        assert stored_tool.name == "echo"
        assert stored_log.status == "healthy"
        assert stored_log.latency_ms == 25


# ---------------------------------------------------------------------------
# Cascade delete: resource -> tools + health logs
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_cascade_delete_removes_tools_and_logs(initialized_db):
    async with database.async_session_factory() as session:
        resource = Resource(
            type="tool",
            subtype="mcp",
            name="Cascade Test",
            config_json='{"url":"http://localhost:8001","transport":"streamable_http"}',
        )
        session.add(resource)
        await session.commit()
        await session.refresh(resource)

        session.add(DiscoveredTool(
            resource_id=resource.id,
            tool_key="tool_a",
            name="Tool A",
        ))
        session.add(DiscoveredTool(
            resource_id=resource.id,
            tool_key="tool_b",
            name="Tool B",
        ))
        session.add(ResourceHealthLog(
            resource_id=resource.id,
            status="healthy",
            message="ok",
        ))
        session.add(ResourceHealthLog(
            resource_id=resource.id,
            status="unhealthy",
            message="fail",
        ))
        await session.commit()

        # Verify children exist
        tools_before = (await session.exec(select(DiscoveredTool))).all()
        logs_before = (await session.exec(select(ResourceHealthLog))).all()
        assert len(tools_before) == 2
        assert len(logs_before) == 2

        # Delete the parent resource
        await session.delete(resource)
        await session.commit()

        # All children should be gone
        remaining_tools = (await session.exec(select(DiscoveredTool))).all()
        remaining_logs = (await session.exec(select(ResourceHealthLog))).all()
        assert remaining_tools == []
        assert remaining_logs == []


# ---------------------------------------------------------------------------
# Unique constraint: (type, subtype, name)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_unique_constraint_type_subtype_name(initialized_db):
    async with database.async_session_factory() as session:
        resource_a = Resource(
            type="datasource",
            subtype="db",
            driver="mysql",
            name="My DB",
            config_json="{}",
        )
        session.add(resource_a)
        await session.commit()

        # Same type + subtype + name should violate unique constraint
        resource_b = Resource(
            type="datasource",
            subtype="db",
            driver="mysql",
            name="My DB",
            config_json="{}",
        )
        session.add(resource_b)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()


@pytest.mark.asyncio
async def test_unique_constraint_allows_different_names(initialized_db):
    async with database.async_session_factory() as session:
        resource_a = Resource(
            type="datasource",
            subtype="db",
            driver="mysql",
            name="DB Alpha",
            config_json="{}",
        )
        resource_b = Resource(
            type="datasource",
            subtype="db",
            driver="mysql",
            name="DB Beta",
            config_json="{}",
        )
        session.add(resource_a)
        session.add(resource_b)
        await session.commit()

        all_resources = (await session.exec(select(Resource))).all()
        assert len(all_resources) == 2


# ---------------------------------------------------------------------------
# Unique constraint on DiscoveredTool: (resource_id, tool_key)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_unique_constraint_discovered_tool(initialized_db):
    async with database.async_session_factory() as session:
        resource = Resource(
            type="tool",
            subtype="mcp",
            name="Provider",
            config_json="{}",
        )
        session.add(resource)
        await session.commit()
        await session.refresh(resource)

        tool = DiscoveredTool(
            resource_id=resource.id,
            tool_key="get:/users",
            name="get_users",
        )
        session.add(tool)
        await session.commit()

        duplicate = DiscoveredTool(
            resource_id=resource.id,
            tool_key="get:/users",
            name="duplicate",
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

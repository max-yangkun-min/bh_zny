"""Tests for the background HealthChecker with the new Resource model."""

from __future__ import annotations

import asyncio

import pytest
import pytest_asyncio
from sqlmodel import select

from skill_registry import database
from skill_registry.health_checker import HealthChecker
from skill_registry.resource_models import Resource, ResourceHealthLog


@pytest_asyncio.fixture
async def initialized_db():
    database.configure_database("sqlite:///:memory:")
    await database.init_db()
    try:
        yield
    finally:
        await database.engine.dispose()


async def _create_tool_resource(
    name: str = "Mock MCP",
    subtype: str = "mcp",
) -> int:
    """Create a tool-type resource and return its ID."""
    async with database.async_session_factory() as session:
        resource = Resource(
            type="tool",
            subtype=subtype,
            name=name,
            description="",
            config_json='{"url":"http://example.com/mcp","transport":"streamable_http"}',
            secrets_json="{}",
        )
        session.add(resource)
        await session.commit()
        await session.refresh(resource)
        assert resource.id is not None
        return resource.id


# ---------------------------------------------------------------------------
# check_one: healthy
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_check_one_success_updates_resource_status(
    initialized_db,
    monkeypatch: pytest.MonkeyPatch,
):
    resource_id = await _create_tool_resource()

    # Mock the handler's health_check to return True
    from skill_registry.handlers.tool.mcp import MCPToolHandler

    async def healthy(self, config, secrets, extra):
        return True

    monkeypatch.setattr(MCPToolHandler, "health_check", healthy)

    checker = HealthChecker(interval_seconds=60, timeout_seconds=1, log_retain=10)
    await checker.check_one(resource_id)

    async with database.async_session_factory() as session:
        resource = await session.get(Resource, resource_id)
        logs = (
            await session.exec(
                select(ResourceHealthLog).where(ResourceHealthLog.resource_id == resource_id)
            )
        ).all()

    assert resource is not None
    assert resource.status == "healthy"
    assert resource.status_message == "服务正常"
    assert resource.last_checked_at is not None
    assert len(logs) == 1
    assert logs[0].status == "healthy"
    assert logs[0].message == "服务正常"


# ---------------------------------------------------------------------------
# check_one: failure
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_check_one_failure_updates_status_and_message(
    initialized_db,
    monkeypatch: pytest.MonkeyPatch,
):
    resource_id = await _create_tool_resource()

    from skill_registry.handlers.tool.mcp import MCPToolHandler

    async def unhealthy(self, config, secrets, extra):
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(MCPToolHandler, "health_check", unhealthy)

    checker = HealthChecker(interval_seconds=60, timeout_seconds=1, log_retain=10)
    await checker.check_one(resource_id)

    async with database.async_session_factory() as session:
        resource = await session.get(Resource, resource_id)
        log = (
            await session.exec(
                select(ResourceHealthLog).where(ResourceHealthLog.resource_id == resource_id)
            )
        ).one()

    assert resource is not None
    assert resource.status == "unhealthy"
    assert resource.status_message == "upstream unavailable"
    assert log.status == "unhealthy"
    assert log.message == "upstream unavailable"


# ---------------------------------------------------------------------------
# Latency recording
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_health_check_logs_record_latency(
    initialized_db,
    monkeypatch: pytest.MonkeyPatch,
):
    import skill_registry.health_checker as health_checker_module

    resource_id = await _create_tool_resource()
    perf_counter_values = iter([10.0, 10.25])

    from skill_registry.handlers.tool.mcp import MCPToolHandler

    async def healthy(self, config, secrets, extra):
        return True

    monkeypatch.setattr(MCPToolHandler, "health_check", healthy)
    monkeypatch.setattr(
        health_checker_module.time,
        "perf_counter",
        lambda: next(perf_counter_values),
    )

    checker = HealthChecker(interval_seconds=60, timeout_seconds=1, log_retain=10)
    await checker.check_one(resource_id)

    async with database.async_session_factory() as session:
        log = (
            await session.exec(
                select(ResourceHealthLog).where(ResourceHealthLog.resource_id == resource_id)
            )
        ).one()

    assert log.status == "healthy"
    assert log.message == "服务正常"
    assert log.latency_ms == 250


# ---------------------------------------------------------------------------
# Log pruning
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_health_check_logs_are_pruned_to_retain_limit(
    initialized_db,
    monkeypatch: pytest.MonkeyPatch,
):
    resource_id = await _create_tool_resource()
    failures = iter(["err-1", "err-2", "err-3"])

    from skill_registry.handlers.tool.mcp import MCPToolHandler

    async def unhealthy(self, config, secrets, extra):
        raise RuntimeError(next(failures))

    monkeypatch.setattr(MCPToolHandler, "health_check", unhealthy)

    checker = HealthChecker(interval_seconds=60, timeout_seconds=1, log_retain=2)
    await checker.check_one(resource_id)
    await checker.check_one(resource_id)
    await checker.check_one(resource_id)

    async with database.async_session_factory() as session:
        logs = (
            await session.exec(
                select(ResourceHealthLog)
                .where(ResourceHealthLog.resource_id == resource_id)
                .order_by(ResourceHealthLog.id)
            )
        ).all()

    assert len(logs) == 2
    assert [log.message for log in logs] == ["err-2", "err-3"]


# ---------------------------------------------------------------------------
# Per-resource lock serializes concurrent checks
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_check_one_uses_per_resource_lock_to_serialize_concurrent_checks(
    initialized_db,
    monkeypatch: pytest.MonkeyPatch,
):
    resource_id = await _create_tool_resource()
    entered = asyncio.Event()
    release = asyncio.Event()
    state = {"active": 0, "max_active": 0, "calls": 0}

    from skill_registry.handlers.tool.mcp import MCPToolHandler

    async def serialized(self, config, secrets, extra):
        state["calls"] += 1
        state["active"] += 1
        state["max_active"] = max(state["max_active"], state["active"])
        if state["calls"] == 1:
            entered.set()
            await release.wait()
        state["active"] -= 1
        return True

    monkeypatch.setattr(MCPToolHandler, "health_check", serialized)

    checker = HealthChecker(interval_seconds=60, timeout_seconds=5, log_retain=10)
    first = asyncio.create_task(checker.check_one(resource_id))
    await entered.wait()
    second = asyncio.create_task(checker.check_one(resource_id))
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(first, second)

    async with database.async_session_factory() as session:
        logs = (
            await session.exec(
                select(ResourceHealthLog)
                .where(ResourceHealthLog.resource_id == resource_id)
                .order_by(ResourceHealthLog.id)
            )
        ).all()

    assert state["calls"] == 2
    assert state["max_active"] == 1
    assert len(logs) == 2


# ---------------------------------------------------------------------------
# check_all finds tool resources
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_check_all_checks_tool_resources(
    initialized_db,
    monkeypatch: pytest.MonkeyPatch,
):
    await _create_tool_resource(name="MCP A")
    await _create_tool_resource(name="MCP B")

    # Also create a non-tool resource that should not be checked
    async with database.async_session_factory() as session:
        session.add(Resource(
            type="scenario",
            subtype="scenario",
            name="Some Scenario",
            config_json="{}",
        ))
        await session.commit()

    from skill_registry.handlers.tool.mcp import MCPToolHandler

    call_count = {"n": 0}

    async def healthy(self, config, secrets, extra):
        call_count["n"] += 1
        return True

    monkeypatch.setattr(MCPToolHandler, "health_check", healthy)

    checker = HealthChecker(interval_seconds=60, timeout_seconds=1, log_retain=10)
    resources = await checker.check_all()

    # Should only check the 2 tool resources, not the scenario
    assert call_count["n"] == 2
    assert len(resources) == 2


# ---------------------------------------------------------------------------
# Timeout handling
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_check_one_timeout_marks_unhealthy(
    initialized_db,
    monkeypatch: pytest.MonkeyPatch,
):
    resource_id = await _create_tool_resource()

    from skill_registry.handlers.tool.mcp import MCPToolHandler

    async def slow_check(self, config, secrets, extra):
        await asyncio.sleep(5)
        return True

    monkeypatch.setattr(MCPToolHandler, "health_check", slow_check)

    checker = HealthChecker(interval_seconds=60, timeout_seconds=0.01, log_retain=10)
    await checker.check_one(resource_id)

    async with database.async_session_factory() as session:
        resource = await session.get(Resource, resource_id)

    assert resource is not None
    assert resource.status == "unhealthy"
    assert "超时" in resource.status_message

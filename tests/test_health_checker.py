from __future__ import annotations

import asyncio

import pytest
import pytest_asyncio
from sqlmodel import select

from skill_registry import database
from skill_registry.health_checker import HealthChecker
from skill_registry.tool_models import HealthCheckLog, ToolProvider


class MockProvider:
    def __init__(self, behavior):
        self._behavior = behavior

    async def health_check(self, provider: ToolProvider) -> bool:
        return await self._behavior(provider)


@pytest_asyncio.fixture
async def initialized_db():
    database.configure_database("sqlite:///:memory:")
    await database.init_db()
    try:
        yield
    finally:
        await database.engine.dispose()


async def _create_provider() -> int:
    async with database.async_session_factory() as session:
        provider = ToolProvider(
            provider_type="mcp",
            name="Mock Provider",
            description="",
            normalized_url="http://example.com/provider",
            config_json="{}",
            secrets_json="{}",
            tags="",
        )
        session.add(provider)
        await session.commit()
        await session.refresh(provider)
        assert provider.id is not None
        return provider.id


@pytest.mark.asyncio
async def test_check_one_success_updates_provider_status(
    initialized_db,
    monkeypatch: pytest.MonkeyPatch,
):
    provider_id = await _create_provider()

    async def healthy(_provider: ToolProvider) -> bool:
        return True

    monkeypatch.setattr(
        "skill_registry.health_checker.get_provider",
        lambda _provider_type: MockProvider(healthy),
    )

    checker = HealthChecker(interval_seconds=60, timeout_seconds=1, log_retain=10)
    await checker.check_one(provider_id)

    async with database.async_session_factory() as session:
        provider = await session.get(ToolProvider, provider_id)
        logs = (
            await session.exec(
                select(HealthCheckLog).where(HealthCheckLog.provider_id == provider_id)
            )
        ).all()

    assert provider is not None
    assert provider.health_status == "healthy"
    assert provider.health_message == "服务正常"
    assert provider.last_checked_at is not None
    assert len(logs) == 1
    assert logs[0].status == "healthy"
    assert logs[0].message == "服务正常"


@pytest.mark.asyncio
async def test_check_one_failure_updates_provider_status_and_message(
    initialized_db,
    monkeypatch: pytest.MonkeyPatch,
):
    provider_id = await _create_provider()

    async def unhealthy(_provider: ToolProvider) -> bool:
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(
        "skill_registry.health_checker.get_provider",
        lambda _provider_type: MockProvider(unhealthy),
    )

    checker = HealthChecker(interval_seconds=60, timeout_seconds=1, log_retain=10)
    await checker.check_one(provider_id)

    async with database.async_session_factory() as session:
        provider = await session.get(ToolProvider, provider_id)
        log = (
            await session.exec(
                select(HealthCheckLog).where(HealthCheckLog.provider_id == provider_id)
            )
        ).one()

    assert provider is not None
    assert provider.health_status == "unhealthy"
    assert provider.health_message == "upstream unavailable"
    assert log.status == "unhealthy"
    assert log.message == "upstream unavailable"


@pytest.mark.asyncio
async def test_health_check_logs_record_latency_status_and_message(
    initialized_db,
    monkeypatch: pytest.MonkeyPatch,
):
    import skill_registry.health_checker as health_checker_module

    provider_id = await _create_provider()
    perf_counter_values = iter([10.0, 10.25])

    async def healthy(_provider: ToolProvider) -> bool:
        return True

    monkeypatch.setattr(
        "skill_registry.health_checker.get_provider",
        lambda _provider_type: MockProvider(healthy),
    )
    monkeypatch.setattr(
        health_checker_module.time,
        "perf_counter",
        lambda: next(perf_counter_values),
    )

    checker = HealthChecker(interval_seconds=60, timeout_seconds=1, log_retain=10)
    await checker.check_one(provider_id)

    async with database.async_session_factory() as session:
        log = (
            await session.exec(
                select(HealthCheckLog).where(HealthCheckLog.provider_id == provider_id)
            )
        ).one()

    assert log.status == "healthy"
    assert log.message == "服务正常"
    assert log.latency_ms == 250


@pytest.mark.asyncio
async def test_health_check_logs_are_pruned_to_retain_limit(
    initialized_db,
    monkeypatch: pytest.MonkeyPatch,
):
    provider_id = await _create_provider()
    failures = iter(["err-1", "err-2", "err-3"])

    async def unhealthy(_provider: ToolProvider) -> bool:
        raise RuntimeError(next(failures))

    monkeypatch.setattr(
        "skill_registry.health_checker.get_provider",
        lambda _provider_type: MockProvider(unhealthy),
    )

    checker = HealthChecker(interval_seconds=60, timeout_seconds=1, log_retain=2)
    await checker.check_one(provider_id)
    await checker.check_one(provider_id)
    await checker.check_one(provider_id)

    async with database.async_session_factory() as session:
        logs = (
            await session.exec(
                select(HealthCheckLog)
                .where(HealthCheckLog.provider_id == provider_id)
                .order_by(HealthCheckLog.id)
            )
        ).all()

    assert len(logs) == 2
    assert [log.message for log in logs] == ["err-2", "err-3"]


@pytest.mark.asyncio
async def test_check_one_uses_per_provider_lock_to_serialize_concurrent_checks(
    initialized_db,
    monkeypatch: pytest.MonkeyPatch,
):
    provider_id = await _create_provider()
    entered = asyncio.Event()
    release = asyncio.Event()
    state = {"active": 0, "max_active": 0, "calls": 0}

    async def serialized(_provider: ToolProvider) -> bool:
        state["calls"] += 1
        state["active"] += 1
        state["max_active"] = max(state["max_active"], state["active"])
        if state["calls"] == 1:
            entered.set()
            await release.wait()
        state["active"] -= 1
        return True

    monkeypatch.setattr(
        "skill_registry.health_checker.get_provider",
        lambda _provider_type: MockProvider(serialized),
    )

    checker = HealthChecker(interval_seconds=60, timeout_seconds=1, log_retain=10)
    first = asyncio.create_task(checker.check_one(provider_id))
    await entered.wait()
    second = asyncio.create_task(checker.check_one(provider_id))
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(first, second)

    async with database.async_session_factory() as session:
        logs = (
            await session.exec(
                select(HealthCheckLog)
                .where(HealthCheckLog.provider_id == provider_id)
                .order_by(HealthCheckLog.id)
            )
        ).all()

    assert state["calls"] == 2
    assert state["max_active"] == 1
    assert len(logs) == 2

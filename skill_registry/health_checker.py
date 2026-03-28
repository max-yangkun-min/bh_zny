from __future__ import annotations

import asyncio
import logging
import time

from sqlmodel import select

from .config import settings
from . import database
from .providers import get_provider
from .search.document import tool_to_document
from .search.engine import search_engine
from .tool_models import HealthCheckLog, Tool, ToolProvider, utcnow_iso

logger = logging.getLogger(__name__)


class HealthChecker:
    def __init__(
        self,
        interval_seconds: int | None = None,
        timeout_seconds: int | float | None = None,
        log_retain: int | None = None,
    ) -> None:
        self.interval_seconds = interval_seconds or settings.health_check_interval
        self.timeout_seconds = timeout_seconds or settings.health_check_timeout
        self.log_retain = log_retain or settings.health_check_log_retain
        self._task: asyncio.Task[None] | None = None
        self._provider_locks: dict[int, asyncio.Lock] = {}

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop(), name="tool-provider-health-checker")

    async def stop(self) -> None:
        if self._task is None:
            return

        task = self._task
        self._task = None
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def _loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(self.interval_seconds)
                try:
                    await self.check_all()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception("Background health check iteration failed")
        except asyncio.CancelledError:
            return

    async def check_all(self) -> list[ToolProvider]:
        async with database.async_session_factory() as session:
            provider_ids = list(
                (await session.exec(select(ToolProvider.id).order_by(ToolProvider.id))).all()
            )

        if not provider_ids:
            return []

        results = await asyncio.gather(
            *(self.check_one(provider_id) for provider_id in provider_ids),
            return_exceptions=True,
        )

        providers: list[ToolProvider] = []
        for provider_id, result in zip(provider_ids, results, strict=False):
            if isinstance(result, Exception):
                logger.warning(
                    "Health check failed for provider_id=%s: %s",
                    provider_id,
                    result,
                )
                continue
            providers.append(result)
        return providers

    async def check_provider(self, provider_id: int) -> ToolProvider:
        return await self.check_one(provider_id)

    async def check_one(self, provider_id: int) -> ToolProvider:
        lock = self._provider_locks.setdefault(provider_id, asyncio.Lock())
        async with lock:
            async with database.async_session_factory() as session:
                provider = await session.get(ToolProvider, provider_id)
                if provider is None:
                    raise LookupError(f"Provider not found: {provider_id}")

                provider_impl = get_provider(provider.provider_type)
                start_time = time.perf_counter()
                status = "healthy"
                message = "ok"

                try:
                    is_healthy = await asyncio.wait_for(
                        provider_impl.health_check(provider),
                        timeout=self.timeout_seconds,
                    )
                    if not is_healthy:
                        status = "unhealthy"
                        message = "Health check failed"
                except asyncio.TimeoutError:
                    status = "unhealthy"
                    message = f"Health check timed out after {self.timeout_seconds} seconds"
                except Exception as exc:
                    status = "unhealthy"
                    message = str(exc) or exc.__class__.__name__

                checked_at = utcnow_iso()
                latency_ms = max(0, int((time.perf_counter() - start_time) * 1000))

                provider.health_status = status
                provider.health_message = message
                provider.last_checked_at = checked_at
                provider.updated_at = checked_at

                session.add(
                    HealthCheckLog(
                        provider_id=provider_id,
                        status=status,
                        message=message,
                        latency_ms=latency_ms,
                        checked_at=checked_at,
                    )
                )
                await session.flush()
                await self._prune_logs(provider_id, session)
                await session.commit()
                await session.refresh(provider)
                tools = (
                    await session.exec(select(Tool).where(Tool.provider_id == provider_id).order_by(Tool.tool_key))
                ).all()
                search_engine.update_tools(
                    [tool_to_document(tool, provider) for tool in tools],
                    provider_id=provider_id,
                )
                return provider

    async def _prune_logs(self, provider_id: int, session) -> None:
        stale_log_ids = list(
            (
                await session.exec(
                    select(HealthCheckLog.id)
                    .where(HealthCheckLog.provider_id == provider_id)
                    .order_by(HealthCheckLog.id.desc())
                    .offset(self.log_retain)
                )
            ).all()
        )
        for log_id in stale_log_ids:
            log = await session.get(HealthCheckLog, log_id)
            if log is not None:
                await session.delete(log)

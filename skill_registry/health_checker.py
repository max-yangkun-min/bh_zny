"""Background health checker for resources with health-check capabilities."""

from __future__ import annotations

import asyncio
import logging
import time

from sqlmodel import select

from .config import settings
from . import database
from .handlers import get_handler
from .resource_models import DiscoveredTool, Resource, ResourceHealthLog
from .utils import utcnow_iso, safe_json_loads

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
        self._resource_locks: dict[int, asyncio.Lock] = {}

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop(), name="resource-health-checker")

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

    async def check_all(self) -> list[Resource]:
        """Check all tool-type resources (which have health_check capability)."""
        async with database.async_session_factory() as session:
            # For now, check tool resources. Can be extended to datasources etc.
            resource_ids = list(
                (await session.exec(
                    select(Resource.id).where(Resource.type == "tool").order_by(Resource.id)
                )).all()
            )

        if not resource_ids:
            return []

        results = await asyncio.gather(
            *(self.check_one(rid) for rid in resource_ids),
            return_exceptions=True,
        )

        resources: list[Resource] = []
        for rid, result in zip(resource_ids, results, strict=False):
            if isinstance(result, Exception):
                logger.warning("Health check failed for resource_id=%s: %s", rid, result)
                continue
            resources.append(result)
        return resources

    async def check_one(self, resource_id: int) -> Resource:
        lock = self._resource_locks.setdefault(resource_id, asyncio.Lock())
        async with lock:
            async with database.async_session_factory() as session:
                resource = await session.get(Resource, resource_id)
                if resource is None:
                    raise LookupError(f"Resource not found: {resource_id}")

                # Skip resources marked unavailable due to missing official skill
                if resource.status == "unavailable":
                    return resource

                handler = get_handler(resource.type, resource.subtype, resource.driver)
                config = safe_json_loads(resource.config_json)
                secrets = safe_json_loads(resource.secrets_json)
                extra = safe_json_loads(resource.extra_json)

                start_time = time.perf_counter()
                status = "healthy"
                message = "服务正常"

                try:
                    is_healthy = await asyncio.wait_for(
                        handler.health_check(config, secrets, extra),
                        timeout=self.timeout_seconds,
                    )
                    if not is_healthy:
                        status = "unhealthy"
                        message = "健康检查未通过"
                except asyncio.TimeoutError:
                    status = "unhealthy"
                    message = f"健康检查超时（{self.timeout_seconds} 秒）"
                except Exception as exc:
                    status = "unhealthy"
                    message = str(exc) or exc.__class__.__name__

                checked_at = utcnow_iso()
                latency_ms = max(0, int((time.perf_counter() - start_time) * 1000))

                resource.status = status
                resource.status_message = message
                resource.last_checked_at = checked_at
                resource.updated_at = checked_at

                session.add(ResourceHealthLog(
                    resource_id=resource_id,
                    status=status,
                    message=message,
                    latency_ms=latency_ms,
                    checked_at=checked_at,
                ))
                await session.flush()
                await self._prune_logs(resource_id, session)
                await session.commit()
                await session.refresh(resource)

                # Update search index for tool resources
                if resource.type == "tool":
                    await self._update_search(resource, session)

                return resource

    async def _prune_logs(self, resource_id: int, session) -> None:
        stale_ids = list(
            (await session.exec(
                select(ResourceHealthLog.id)
                .where(ResourceHealthLog.resource_id == resource_id)
                .order_by(ResourceHealthLog.id.desc())
                .offset(self.log_retain)
            )).all()
        )
        for log_id in stale_ids:
            log = await session.get(ResourceHealthLog, log_id)
            if log is not None:
                await session.delete(log)

    async def _update_search(self, resource: Resource, session) -> None:
        """Update search index with resource's tool documents."""
        if resource.id is None:
            return
        try:
            from .search.document import discovered_tool_to_document
            from .search.engine import search_engine
            tools = (await session.exec(
                select(DiscoveredTool)
                .where(DiscoveredTool.resource_id == resource.id)
                .order_by(DiscoveredTool.tool_key)
            )).all()
            docs = [discovered_tool_to_document(t, resource) for t in tools]
            search_engine.update_tools(docs, provider_id=resource.id)
        except Exception:
            logger.debug("Search refresh failed for resource %s", resource.id, exc_info=True)

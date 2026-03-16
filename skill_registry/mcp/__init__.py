from __future__ import annotations

from .call_log import CallLog
from .router import EndpointInfo, McpRouter


class McpRegistry:
    def __init__(self, skill_registry) -> None:
        self.call_log = CallLog()
        self.router = McpRouter(skill_registry, self.call_log)

    async def startup(self) -> None:
        await self.router.startup()

    async def shutdown(self) -> None:
        await self.router.shutdown()

    def mark_dirty(self, skill_id: str) -> None:
        self.router.mark_dirty(skill_id)

    def remove_handler(self, skill_id: str) -> None:
        self.router.remove_handler(skill_id)

    def get_endpoints(self) -> list[EndpointInfo]:
        return self.router.get_endpoints()

    def get_logs(self, skill_id: str | None = None, limit: int = 50) -> list[dict]:
        return [entry.as_dict() for entry in self.call_log.list(skill_id=skill_id, limit=limit)]


__all__ = ["McpRegistry", "EndpointInfo"]

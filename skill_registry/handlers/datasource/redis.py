"""Redis datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class RedisHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "db"
    driver = "redis"
    display_name = "Redis"
    description = "Redis in-memory store"
    official_skill_id = "data_source/redis数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="host", label="Host", field_type="text", placeholder="127.0.0.1", required=True),
            ConfigField(key="port", label="Port", field_type="number", placeholder="6379", required=True, default=6379),
            ConfigField(key="password", label="Password", field_type="password", secret=True),
            ConfigField(key="db", label="DB", field_type="number", default=0),
        ]

    async def test_connection(self, config: dict, secrets: dict) -> ActionResult:
        merged = {**config, **secrets}
        start = time.monotonic()
        try:
            result = await asyncio.to_thread(self._sync_test, merged)
            elapsed = round((time.monotonic() - start) * 1000, 1)
            return ActionResult(success=result["success"], message=result["message"], latency_ms=elapsed)
        except Exception as e:
            elapsed = round((time.monotonic() - start) * 1000, 1)
            return ActionResult(success=False, message=str(e), latency_ms=elapsed)

    @staticmethod
    def _sync_test(config: dict) -> dict:
        import redis

        r = redis.Redis(
            host=config["host"],
            port=int(config.get("port", 6379)),
            password=config.get("password") or None,
            db=int(config.get("db", 0)),
            socket_connect_timeout=10,
        )
        try:
            r.ping()
            return {"success": True, "message": "连接成功"}
        finally:
            r.close()


register_handler(RedisHandler())

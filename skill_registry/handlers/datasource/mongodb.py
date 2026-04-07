"""MongoDB datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class MongoDBHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "db"
    driver = "mongodb"
    display_name = "MongoDB"
    description = "MongoDB NoSQL database"
    official_skill_id = "data_source/mongodb数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="uri", label="URI", field_type="text", placeholder="mongodb://host:27017", required=True, default="mongodb://localhost:27017"),
            ConfigField(key="database", label="Database", field_type="text", placeholder="mydb", required=True),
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
        from pymongo import MongoClient

        client = MongoClient(
            config.get("uri", "mongodb://localhost:27017"),
            serverSelectionTimeoutMS=10000,
        )
        try:
            client.admin.command("ping")
            return {"success": True, "message": "连接成功"}
        finally:
            client.close()


register_handler(MongoDBHandler())

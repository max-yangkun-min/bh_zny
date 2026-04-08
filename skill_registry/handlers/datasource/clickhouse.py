"""ClickHouse datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class ClickHouseHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "db"
    driver = "clickhouse"
    display_name = "ClickHouse"
    description = "ClickHouse column-store database"
    official_skill_id = "data_source/clickhouse数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="host", label="Host", field_type="text", placeholder="127.0.0.1", required=True),
            ConfigField(key="port", label="Port", field_type="number", placeholder="9000", required=True, default=9000),
            ConfigField(key="user", label="User", field_type="text", default="default"),
            ConfigField(key="password", label="Password", field_type="password", secret=True),
            ConfigField(key="secure", label="Secure", field_type="boolean", default=False),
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
        from clickhouse_driver import Client

        client = Client(
            host=config["host"],
            port=int(config.get("port", 9000)),
            user=config.get("user", "default"),
            password=config.get("password", ""),
            secure=config.get("secure", False),
            connect_timeout=10,
        )
        try:
            client.execute("SELECT 1")
            return {"success": True, "message": "连接成功"}
        finally:
            client.disconnect()


register_handler(ClickHouseHandler())

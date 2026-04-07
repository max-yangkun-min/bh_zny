"""Doris datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class DorisHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "db"
    driver = "doris"
    display_name = "Doris"
    description = "Apache Doris OLAP database"
    official_skill_id = "data_source/doris数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="host", label="Host", field_type="text", placeholder="127.0.0.1", required=True),
            ConfigField(key="port", label="Port", field_type="number", placeholder="9030", required=True, default=9030),
            ConfigField(key="user", label="User", field_type="text", placeholder="root", required=True),
            ConfigField(key="password", label="Password", field_type="password", secret=True),
            ConfigField(key="database", label="Database", field_type="text", placeholder="mydb"),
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
        import pymysql

        conn = pymysql.connect(
            host=config["host"],
            port=int(config.get("port", 9030)),
            user=config["user"],
            password=config.get("password", ""),
            database=config.get("database") or None,
            connect_timeout=10,
        )
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
            return {"success": True, "message": "连接成功"}
        finally:
            conn.close()


register_handler(DorisHandler())

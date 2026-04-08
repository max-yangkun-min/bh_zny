"""Hive datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class HiveHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "db"
    driver = "hive"
    display_name = "Hive"
    description = "Apache Hive data warehouse"
    official_skill_id = "data_source/hive数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="host", label="Host", field_type="text", placeholder="hiveserver2.example.com", required=True),
            ConfigField(key="port", label="Port", field_type="number", placeholder="10000", required=True, default=10000),
            ConfigField(key="user", label="User", field_type="text", placeholder="hive"),
            ConfigField(key="password", label="Password", field_type="password", secret=True),
            ConfigField(key="auth_mechanism", label="Auth Mechanism", field_type="select", options=["CUSTOM", "NOSASL", "KERBEROS"], default="CUSTOM"),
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
        from pyhive import hive

        conn = hive.connect(
            host=config["host"],
            port=int(config.get("port", 10000)),
            username=config.get("user") or None,
            password=config.get("password") or None,
            auth=config.get("auth_mechanism", "CUSTOM"),
        )
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT 1")
            cursor.fetchone()
            return {"success": True, "message": "连接成功"}
        finally:
            conn.close()


register_handler(HiveHandler())

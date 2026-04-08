"""PostgreSQL datasource handler (stub)."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class PostgreSQLHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "db"
    driver = "postgresql"
    display_name = "PostgreSQL"
    description = "PostgreSQL 10+ database"
    official_skill_id = "data_source/postgresql数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="host", label="Host", field_type="text", placeholder="pg-master.internal", required=True),
            ConfigField(key="port", label="Port", field_type="number", placeholder="5432", required=True, default=5432),
            ConfigField(key="user", label="User", field_type="text", placeholder="analyst", required=True),
            ConfigField(key="password", label="Password", field_type="password", required=True, secret=True),
            ConfigField(key="database", label="Database", field_type="text", placeholder="analytics", required=True),
            ConfigField(key="schema", label="Schema", field_type="text", default="public"),
            ConfigField(
                key="ssl_mode", label="SSL Mode", field_type="select",
                options=["disable", "require", "verify-ca", "verify-full"], default="require",
            ),
            ConfigField(key="connection_pool_size", label="Connection Pool Size", field_type="number", default=5),
            ConfigField(key="query_timeout", label="Query Timeout (s)", field_type="number", default=30),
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
        import psycopg2
        conn = psycopg2.connect(
            host=config["host"],
            port=int(config.get("port", 5432)),
            user=config["user"],
            password=config.get("password", ""),
            dbname=config.get("database"),
            connect_timeout=10,
        )
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
            return {"success": True, "message": "连接成功"}
        finally:
            conn.close()


register_handler(PostgreSQLHandler())

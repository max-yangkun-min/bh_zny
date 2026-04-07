"""MySQL datasource handler."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin, QueryMixin
from .. import register_handler


class MySQLHandler(ConnectionMixin, QueryMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "db"
    driver = "mysql"
    display_name = "MySQL"
    description = "MySQL 5.7+ database"
    official_skill_id = "data_source/mysql数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="host", label="Host", field_type="text", placeholder="192.168.1.100", required=True),
            ConfigField(key="port", label="Port", field_type="number", placeholder="3306", required=True, default=3306),
            ConfigField(key="user", label="User", field_type="text", placeholder="readonly", required=True),
            ConfigField(key="password", label="Password", field_type="password", required=True, secret=True),
            ConfigField(key="database", label="Database", field_type="text", placeholder="orders_db", required=True),
            ConfigField(key="charset", label="Charset", field_type="text", default="utf8mb4"),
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

    async def query(self, config: dict, secrets: dict, params: dict) -> ActionResult:
        sql = params.get("sql", "")
        if not sql:
            return ActionResult(success=False, message="Missing 'sql' parameter")
        merged = {**config, **secrets}
        try:
            rows = await asyncio.to_thread(self._sync_query, merged, sql)
            return ActionResult(success=True, message=f"Returned {len(rows)} rows", data={"rows": rows})
        except Exception as e:
            return ActionResult(success=False, message=str(e))

    async def get_schema(self, config: dict, secrets: dict) -> ActionResult:
        merged = {**config, **secrets}
        try:
            tables = await asyncio.to_thread(self._sync_get_tables, merged)
            return ActionResult(success=True, message=f"Found {len(tables)} tables", data={"tables": tables})
        except Exception as e:
            return ActionResult(success=False, message=str(e))

    # --- sync helpers (run in thread pool) --------------------------------

    @staticmethod
    def _sync_test(config: dict) -> dict:
        import pymysql
        conn = pymysql.connect(
            host=config["host"],
            port=int(config.get("port", 3306)),
            user=config["user"],
            password=config.get("password", ""),
            database=config.get("database"),
            charset=config.get("charset", "utf8mb4"),
            connect_timeout=10,
        )
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
            return {"success": True, "message": "连接成功"}
        finally:
            conn.close()

    @staticmethod
    def _sync_query(config: dict, sql: str) -> list[dict]:
        import pymysql
        conn = pymysql.connect(
            host=config["host"],
            port=int(config.get("port", 3306)),
            user=config["user"],
            password=config.get("password", ""),
            database=config.get("database"),
            charset=config.get("charset", "utf8mb4"),
            connect_timeout=10,
            cursorclass=pymysql.cursors.DictCursor,
        )
        try:
            with conn.cursor() as cur:
                cur.execute(sql)
                return cur.fetchall()
        finally:
            conn.close()

    @staticmethod
    def _sync_get_tables(config: dict) -> list[str]:
        import pymysql
        conn = pymysql.connect(
            host=config["host"],
            port=int(config.get("port", 3306)),
            user=config["user"],
            password=config.get("password", ""),
            database=config.get("database"),
            charset=config.get("charset", "utf8mb4"),
            connect_timeout=10,
        )
        try:
            with conn.cursor() as cur:
                cur.execute("SHOW TABLES")
                return [row[0] for row in cur.fetchall()]
        finally:
            conn.close()


register_handler(MySQLHandler())

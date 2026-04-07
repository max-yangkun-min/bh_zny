"""POP3 datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class POP3Handler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "email"
    driver = "pop3"
    display_name = "POP3"
    description = "POP3 email protocol"
    official_skill_id = "data_source/pop3数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="host", label="Host", field_type="text", placeholder="pop.example.com", required=True),
            ConfigField(key="port", label="Port", field_type="number", placeholder="995", required=True, default=995),
            ConfigField(key="user", label="User", field_type="text", placeholder="user@example.com", required=True),
            ConfigField(key="password", label="Password", field_type="password", required=True, secret=True),
            ConfigField(key="ssl", label="SSL", field_type="boolean", default=True),
            ConfigField(key="max_fetch_count", label="Max Fetch Count", field_type="number", default=50),
            ConfigField(key="delete_after_fetch", label="Delete After Fetch", field_type="boolean", default=False),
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
        import poplib

        host = config["host"]
        port = int(config.get("port", 995))
        use_ssl = config.get("ssl", True)

        if use_ssl:
            pop = poplib.POP3_SSL(host, port, timeout=10)
        else:
            pop = poplib.POP3(host, port, timeout=10)

        try:
            pop.user(config["user"])
            pop.pass_(config["password"])
            count, _ = pop.stat()
            return {"success": True, "message": f"连接成功 ({count} messages)"}
        finally:
            try:
                pop.quit()
            except Exception:
                pass


register_handler(POP3Handler())

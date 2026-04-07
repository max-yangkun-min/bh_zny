"""IMAP datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class IMAPHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "email"
    driver = "imap"
    display_name = "IMAP"
    description = "IMAP email protocol"
    official_skill_id = "data_source/imap数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="host", label="Host", field_type="text", placeholder="imap.gmail.com", required=True),
            ConfigField(key="port", label="Port", field_type="number", placeholder="993", required=True, default=993),
            ConfigField(key="user", label="User", field_type="text", placeholder="user@example.com", required=True),
            ConfigField(key="password", label="Password", field_type="password", required=True, secret=True),
            ConfigField(key="ssl", label="SSL", field_type="boolean", default=True),
            ConfigField(key="folders", label="Folders", field_type="text", default="INBOX"),
            ConfigField(key="max_fetch_count", label="Max Fetch Count", field_type="number", default=50),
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
        import imaplib

        host = config["host"]
        port = int(config.get("port", 993))
        use_ssl = config.get("ssl", True)

        if use_ssl:
            mail = imaplib.IMAP4_SSL(host, port)
        else:
            mail = imaplib.IMAP4(host, port)

        try:
            mail.login(config["user"], config["password"])
            mail.select("INBOX")
            return {"success": True, "message": "连接成功"}
        finally:
            try:
                mail.logout()
            except Exception:
                pass


register_handler(IMAPHandler())

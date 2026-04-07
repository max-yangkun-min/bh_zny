"""Local filesystem datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class LocalHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "file"
    driver = "local"
    display_name = "本地目录"
    description = "Local filesystem directory"
    official_skill_id = "data_source/local数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="base_path", label="Base Path", field_type="text", placeholder="/mnt/shared/reports/", required=True),
            ConfigField(key="file_patterns", label="File Patterns", field_type="text", default="*.csv, *.xlsx"),
            ConfigField(key="recursive", label="Recursive", field_type="boolean", default=True),
            ConfigField(key="encoding", label="Encoding", field_type="text", default="utf-8"),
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
        import os

        base_path = config["base_path"]
        if not os.path.exists(base_path):
            return {"success": False, "message": f"路径不存在: {base_path}"}
        if not os.path.isdir(base_path):
            return {"success": False, "message": f"路径不是目录: {base_path}"}
        return {"success": True, "message": f"连接成功 (path: {base_path})"}


register_handler(LocalHandler())

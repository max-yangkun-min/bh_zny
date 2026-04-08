"""HDFS datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class HDFSHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "file"
    driver = "hdfs"
    display_name = "HDFS"
    description = "Hadoop Distributed File System"
    official_skill_id = "data_source/hdfs数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="namenode_url", label="NameNode URL", field_type="text", placeholder="http://namenode:9870", required=True),
            ConfigField(key="user", label="User", field_type="text", default="hdfs"),
            ConfigField(key="root_path", label="Root Path", field_type="text", placeholder="/data/", default="/data/"),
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
        from hdfs import InsecureClient

        client = InsecureClient(
            config["namenode_url"],
            user=config.get("user", "hdfs"),
        )
        root_path = config.get("root_path", "/data/")
        client.status(root_path)
        return {"success": True, "message": f"连接成功 (path: {root_path})"}


register_handler(HDFSHandler())

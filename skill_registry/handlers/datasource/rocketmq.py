"""RocketMQ datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class RocketMQHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "mq"
    driver = "rocketmq"
    display_name = "RocketMQ"
    description = "Apache RocketMQ messaging"
    official_skill_id = "data_source/rocketmq数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="namesrv_addr", label="NameServer Address", field_type="text", placeholder="127.0.0.1:9876", required=True),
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
        import subprocess

        namesrv = config["namesrv_addr"]
        result = subprocess.run(
            ["mqadmin", "clusterList", "-n", namesrv],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode == 0:
            return {"success": True, "message": "连接成功"}
        else:
            return {"success": False, "message": f"mqadmin 失败: {result.stderr.strip() or result.stdout.strip()}"}


register_handler(RocketMQHandler())

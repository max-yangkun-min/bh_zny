"""RabbitMQ datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class RabbitMQHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "mq"
    driver = "rabbitmq"
    display_name = "RabbitMQ"
    description = "RabbitMQ message queue"
    official_skill_id = "data_source/rabbitmq数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="host", label="Host", field_type="text", placeholder="127.0.0.1", required=True),
            ConfigField(key="port", label="Port", field_type="number", placeholder="5672", required=True, default=5672),
            ConfigField(key="user", label="User", field_type="text", default="guest"),
            ConfigField(key="password", label="Password", field_type="password", secret=True, default="guest"),
            ConfigField(key="vhost", label="Virtual Host", field_type="text", default="/"),
            ConfigField(key="management_port", label="Management Port", field_type="number", placeholder="15672", default=15672),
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
        import urllib.request
        import urllib.error
        import base64
        import json

        host = config["host"]
        management_port = int(config.get("management_port", 15672))
        user = config.get("user", "guest")
        password = config.get("password", "guest")

        url = f"http://{host}:{management_port}/api/overview"
        credentials = base64.b64encode(f"{user}:{password}".encode()).decode()
        req = urllib.request.Request(url, headers={"Authorization": f"Basic {credentials}"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read())
                version = data.get("rabbitmq_version", "unknown")
                return {"success": True, "message": f"连接成功 (version: {version})"}
        except urllib.error.URLError as e:
            return {"success": False, "message": f"Management API 连接失败: {e}"}


register_handler(RabbitMQHandler())

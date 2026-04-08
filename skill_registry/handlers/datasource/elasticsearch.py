"""Elasticsearch datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class ElasticsearchHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "db"
    driver = "elasticsearch"
    display_name = "Elasticsearch"
    description = "Elasticsearch search engine"
    official_skill_id = "data_source/elasticsearch数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="hosts", label="Hosts", field_type="text", placeholder="http://localhost:9200", required=True),
            ConfigField(key="user", label="User", field_type="text"),
            ConfigField(key="password", label="Password", field_type="password", secret=True),
            ConfigField(key="api_key", label="API Key", field_type="password", secret=True),
            ConfigField(key="ssl_verify", label="SSL Verify", field_type="boolean", default=True),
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
        from elasticsearch import Elasticsearch

        hosts = config["hosts"]
        if isinstance(hosts, str):
            hosts = [h.strip() for h in hosts.split(",")]

        kwargs: dict = {
            "hosts": hosts,
            "verify_certs": config.get("ssl_verify", True),
            "request_timeout": 10,
        }

        api_key = config.get("api_key")
        user = config.get("user")
        password = config.get("password", "")

        if api_key:
            kwargs["api_key"] = api_key
        elif user:
            kwargs["basic_auth"] = (user, password)

        es = Elasticsearch(**kwargs)
        try:
            info = es.info()
            version = info.get("version", {}).get("number", "unknown")
            return {"success": True, "message": f"连接成功 (version: {version})"}
        finally:
            es.close()


register_handler(ElasticsearchHandler())

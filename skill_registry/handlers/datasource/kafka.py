"""Kafka datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin
from .. import register_handler


class KafkaHandler(ConnectionMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "mq"
    driver = "kafka"
    display_name = "Kafka"
    description = "Apache Kafka message broker"
    official_skill_id = "data_source/kafka数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="bootstrap_servers", label="Bootstrap Servers", field_type="text", placeholder="broker1:9092,broker2:9092", required=True),
            ConfigField(key="security_protocol", label="Security Protocol", field_type="select", options=["PLAINTEXT", "SASL_PLAINTEXT", "SASL_SSL", "SSL"], default="PLAINTEXT"),
            ConfigField(key="sasl_mechanism", label="SASL Mechanism", field_type="text", default="PLAIN"),
            ConfigField(key="sasl_username", label="SASL Username", field_type="text"),
            ConfigField(key="sasl_password", label="SASL Password", field_type="password", secret=True),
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
        from kafka import KafkaConsumer

        kwargs: dict = {
            "bootstrap_servers": config["bootstrap_servers"],
            "security_protocol": config.get("security_protocol", "PLAINTEXT"),
            "request_timeout_ms": 10000,
        }

        security = kwargs["security_protocol"]
        if security in ("SASL_PLAINTEXT", "SASL_SSL"):
            kwargs["sasl_mechanism"] = config.get("sasl_mechanism", "PLAIN")
            kwargs["sasl_plain_username"] = config.get("sasl_username", "")
            kwargs["sasl_plain_password"] = config.get("sasl_password", "")

        consumer = KafkaConsumer(**kwargs)
        try:
            topics = consumer.topics()
            return {"success": True, "message": f"连接成功 ({len(topics)} topics)"}
        finally:
            consumer.close()


register_handler(KafkaHandler())

"""S3 file datasource handler."""

from __future__ import annotations

import asyncio
import time

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin, FileMixin
from .. import register_handler


class S3Handler(ConnectionMixin, FileMixin, ResourceHandler):
    type_key = "datasource"
    subtype = "file"
    driver = "s3"
    display_name = "S3"
    description = "AWS S3 / S3-compatible object storage"
    official_skill_id = "data_source/s3数据接入"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="endpoint", label="Endpoint", field_type="text", placeholder="https://s3.amazonaws.com"),
            ConfigField(key="region", label="Region", field_type="text", placeholder="us-east-1", required=True),
            ConfigField(key="access_key_id", label="Access Key ID", field_type="text", required=True),
            ConfigField(key="secret_access_key", label="Secret Access Key", field_type="password", required=True, secret=True),
            ConfigField(key="bucket", label="Bucket", field_type="text", placeholder="data-lake", required=True),
            ConfigField(key="prefix", label="Prefix", field_type="text", placeholder="raw/2026/"),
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
        import boto3
        session = boto3.Session(
            aws_access_key_id=config["access_key_id"],
            aws_secret_access_key=config.get("secret_access_key", ""),
            region_name=config.get("region", "us-east-1"),
        )
        s3 = session.client(
            "s3",
            endpoint_url=config.get("endpoint") or None,
            verify=config.get("ssl_verify", True),
        )
        s3.head_bucket(Bucket=config["bucket"])
        return {"success": True, "message": f"连接成功 (bucket: {config['bucket']})"}


register_handler(S3Handler())

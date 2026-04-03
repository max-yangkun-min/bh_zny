"""Dify knowledge base handler."""

from __future__ import annotations

from ..base import ActionResult, Capability, ConfigField, ResourceHandler
from .. import register_handler


class DifyKBHandler(ResourceHandler):
    type_key = "knowledgebase"
    subtype = "dify"
    driver = None
    display_name = "Dify"
    description = "Dify knowledge base integration"
    capabilities = {Capability.TEST_CONNECTION}

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="baseurl", label="Dify Base URL", field_type="text", required=True, placeholder="https://dify.example.com"),
            ConfigField(key="apikey", label="API Key", field_type="password", required=True, secret=True),
            ConfigField(key="kg_name", label="Knowledge Base Name", field_type="text", required=True, placeholder="product-docs"),
        ]

    async def test_connection(self, config: dict, secrets: dict) -> ActionResult:
        import httpx

        base_url = config.get("baseurl", "").rstrip("/")
        api_key = secrets.get("apikey", "")
        if not base_url or not api_key:
            return ActionResult(success=False, message="Missing baseurl or apikey")

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(15)) as client:
                resp = await client.get(
                    f"{base_url}/v1/datasets",
                    headers={"Authorization": f"Bearer {api_key}"},
                    params={"page": 1, "limit": 1},
                )
                resp.raise_for_status()
            return ActionResult(success=True, message="连接成功")
        except Exception as e:
            return ActionResult(success=False, message=str(e))


register_handler(DifyKBHandler())

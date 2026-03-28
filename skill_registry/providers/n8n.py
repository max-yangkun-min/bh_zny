from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlparse

import httpx

from skill_registry.config import settings
from skill_registry.tool_models import ToolProvider

from .base import USER_AGENT, BaseProvider, DiscoveredTool


class N8nProvider(BaseProvider):
    async def discover_tools(self, provider: ToolProvider) -> list[DiscoveredTool]:
        self._get_webhook_url(provider)
        self._get_http_method(provider)

        if self._has_api_credentials(provider):
            is_active = await self._has_active_workflow(provider)
            if not is_active:
                raise ValueError("No active n8n workflow found for webhook path")

        return [
            DiscoveredTool(
                tool_key="default",
                name=provider.name,
                description=provider.description,
                input_schema={},
                extra={},
            )
        ]

    async def health_check(self, provider: ToolProvider) -> bool:
        try:
            if self._has_api_credentials(provider):
                return await self._has_active_workflow(provider)
            return await self._check_webhook_reachable(self._get_webhook_url(provider))
        except Exception:
            return False

    async def _has_active_workflow(self, provider: ToolProvider) -> bool:
        config = self._load_config(provider)
        secrets = self._load_secrets(provider)
        instance_url = str(config["instance_url"]).rstrip("/")
        api_key = str(secrets["api_key"])
        webhook_path = self._extract_webhook_path(self._get_webhook_url(provider))
        http_method = self._get_http_method(provider)
        workflows = await self._list_workflows(instance_url, api_key)
        return any(self._workflow_matches(workflow, webhook_path, http_method) for workflow in workflows)

    async def _list_workflows(self, instance_url: str, api_key: str) -> list[dict[str, Any]]:
        response = await self._request(
            "GET",
            f"{instance_url}/api/v1/workflows",
            headers={"X-N8N-API-KEY": api_key},
        )
        payload = json.loads(response.text)
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]
        if isinstance(payload, dict):
            for key in ("data", "workflows", "items"):
                value = payload.get(key)
                if isinstance(value, list):
                    return [item for item in value if isinstance(item, dict)]
        raise ValueError("Invalid n8n workflows response")

    async def _check_webhook_reachable(self, webhook_url: str) -> bool:
        response = await self._request("OPTIONS", webhook_url)
        if response.status_code == 405:
            return True
        response.raise_for_status()
        return True

    async def _request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        merged = {"User-Agent": USER_AGENT}
        if headers:
            merged.update(headers)
        timeout = httpx.Timeout(settings.health_check_timeout)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.request(method, url, headers=merged)
            return response

    def _workflow_matches(self, workflow: dict[str, Any], webhook_path: str, http_method: str | None = None) -> bool:
        if workflow.get("active") is not True:
            return False
        return self._has_webhook_node_with_path(workflow, webhook_path, http_method)

    def _has_webhook_node_with_path(self, workflow: dict[str, Any], webhook_path: str, http_method: str | None = None) -> bool:
        """Only check Webhook node 'path' and 'httpMethod' parameters."""
        nodes = workflow.get("nodes")
        if not isinstance(nodes, list):
            return False
        for node in nodes:
            if not isinstance(node, dict):
                continue
            node_type = node.get("type", "")
            if "webhook" not in node_type.lower():
                continue
            params = node.get("parameters", {})
            if not isinstance(params, dict):
                continue
            node_path = params.get("path", "")
            if not (isinstance(node_path, str) and node_path.strip("/") == webhook_path.strip("/")):
                continue
            if http_method is not None:
                node_method = params.get("httpMethod", "")
                if isinstance(node_method, str) and node_method.upper() != http_method.upper():
                    continue
            return True
        return False

    def _extract_webhook_path(self, webhook_url: str) -> str:
        parsed = urlparse(webhook_url)
        if not parsed.path.startswith("/webhook/"):
            raise ValueError("n8n webhook_url must match /webhook/{path}")
        path = parsed.path.removeprefix("/webhook/").strip("/")
        if not path:
            raise ValueError("n8n webhook_url must include a webhook path")
        return path

    def _get_webhook_url(self, provider: ToolProvider) -> str:
        config = self._load_config(provider)
        webhook_url = config.get("webhook_url") or provider.normalized_url
        if not isinstance(webhook_url, str) or not webhook_url:
            raise ValueError("n8n provider config must include webhook_url")
        return webhook_url

    def _get_http_method(self, provider: ToolProvider) -> str:
        config = self._load_config(provider)
        http_method = config.get("http_method")
        if not isinstance(http_method, str) or not http_method:
            raise ValueError("n8n provider config must include http_method")
        return http_method.upper()

    def _has_api_credentials(self, provider: ToolProvider) -> bool:
        config = self._load_config(provider)
        secrets = self._load_secrets(provider)
        instance_url = config.get("instance_url")
        api_key = secrets.get("api_key")
        return isinstance(instance_url, str) and bool(instance_url) and isinstance(api_key, str) and bool(api_key)

    def _load_config(self, provider: ToolProvider) -> dict[str, Any]:
        raw_config = provider.config_json
        if isinstance(raw_config, dict):
            return raw_config
        if not raw_config:
            return {}

        config = json.loads(raw_config)
        if not isinstance(config, dict):
            raise ValueError("n8n provider config must be a JSON object")
        return config

    def _load_secrets(self, provider: ToolProvider) -> dict[str, Any]:
        raw_secrets = getattr(provider, "secrets_json", "{}")
        if isinstance(raw_secrets, dict):
            return raw_secrets
        if not raw_secrets:
            return {}

        secrets = json.loads(raw_secrets)
        if not isinstance(secrets, dict):
            raise ValueError("n8n provider secrets must be a JSON object")
        return secrets

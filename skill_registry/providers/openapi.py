from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any

import httpx
import yaml

from skill_registry.config import settings
from skill_registry.tool_models import ToolProvider

from .base import USER_AGENT, BaseProvider, DiscoveredTool

_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


class OpenAPIProvider(BaseProvider):
    async def discover_tools(self, provider: ToolProvider) -> list[DiscoveredTool]:
        spec = await self._fetch_spec(provider)
        return self._parse_tools(spec)

    async def health_check(self, provider: ToolProvider) -> bool:
        try:
            await self._get(self._resolve_openapi_url(provider))
        except Exception:
            return False
        return True

    async def _fetch_spec(self, provider: ToolProvider) -> dict[str, Any]:
        response = await self._get(self._resolve_openapi_url(provider))
        return self._parse_spec(response.text, response.headers.get("content-type", ""))

    async def _get(self, url: str) -> httpx.Response:
        timeout = httpx.Timeout(settings.health_check_timeout)
        async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
            response = await client.get(url)
            response.raise_for_status()
            return response

    def _resolve_openapi_url(self, provider: ToolProvider) -> str:
        config = self._load_config(provider)
        configured_url = config.get("openapi_url")
        base_url = configured_url or provider.normalized_url
        return self._normalize_openapi_url(base_url)

    def _normalize_openapi_url(self, url: str) -> str:
        from urllib.parse import urlsplit, urlunsplit
        parsed = urlsplit(url.rstrip("/"))
        path_lower = parsed.path.lower()
        if path_lower.endswith(("openapi.json", "openapi.yaml", "openapi.yml")):
            return url.rstrip("/")
        new_path = parsed.path.rstrip("/") + "/openapi.json"
        return urlunsplit((parsed.scheme, parsed.netloc, new_path, parsed.query, ""))

    def _load_config(self, provider: ToolProvider) -> dict[str, Any]:
        raw_config = provider.config_json
        if isinstance(raw_config, dict):
            return raw_config
        if not raw_config:
            return {}

        config = json.loads(raw_config)
        if not isinstance(config, dict):
            raise ValueError("OpenAPI provider config must be a JSON object")
        return config

    def _parse_spec(self, content: str, content_type: str) -> dict[str, Any]:
        parsed: Any
        lowered_content_type = content_type.lower()
        if "json" in lowered_content_type:
            parsed = json.loads(content)
        else:
            try:
                parsed = json.loads(content)
            except json.JSONDecodeError:
                parsed = yaml.safe_load(content)

        if not isinstance(parsed, dict):
            raise ValueError("OpenAPI spec must be a JSON/YAML object")
        return parsed

    def _parse_tools(self, spec: dict[str, Any]) -> list[DiscoveredTool]:
        paths = spec.get("paths")
        if not isinstance(paths, dict):
            return []

        discovered: list[DiscoveredTool] = []
        for path, path_item in paths.items():
            if not isinstance(path, str) or not isinstance(path_item, dict):
                continue

            common_parameters = path_item.get("parameters", [])
            for method, operation in path_item.items():
                method_name = method.lower()
                if method_name not in _HTTP_METHODS or not isinstance(operation, dict):
                    continue

                operation_id = operation.get("operationId")
                discovered.append(
                    DiscoveredTool(
                        tool_key=f"{method_name}:{path}",
                        name=self._build_tool_name(method_name, path, operation_id),
                        description=self._build_description(operation),
                        input_schema=self._build_input_schema(spec, common_parameters, operation),
                        extra=self._build_extra(path, method_name, operation_id),
                    )
                )
        return discovered

    def _build_tool_name(self, method: str, path: str, operation_id: Any) -> str:
        if isinstance(operation_id, str) and operation_id:
            return operation_id

        slug = re.sub(r"[^a-zA-Z0-9]+", "_", path.strip("/")).strip("_").lower()
        if not slug:
            slug = "root"
        return f"{method}_{slug}"

    def _build_description(self, operation: dict[str, Any]) -> str:
        summary = operation.get("summary")
        if isinstance(summary, str) and summary:
            return summary
        description = operation.get("description")
        if isinstance(description, str):
            return description
        return ""

    def _build_extra(self, path: str, method: str, operation_id: Any) -> dict[str, Any]:
        extra: dict[str, Any] = {"method": method.upper(), "path": path}
        if isinstance(operation_id, str) and operation_id:
            extra["operation_id"] = operation_id
        return extra

    def _build_input_schema(
        self,
        spec: dict[str, Any],
        common_parameters: Any,
        operation: dict[str, Any],
    ) -> dict[str, Any]:
        schema: dict[str, Any] = {"type": "object", "properties": {}}
        required: list[str] = []

        parameters = []
        if isinstance(common_parameters, list):
            parameters.extend(common_parameters)
        operation_parameters = operation.get("parameters", [])
        if isinstance(operation_parameters, list):
            parameters.extend(operation_parameters)

        for parameter in parameters:
            if not isinstance(parameter, dict):
                continue

            name = parameter.get("name")
            location = parameter.get("in")
            if not isinstance(name, str) or location not in {"query", "path", "header"}:
                continue

            property_schema = self._resolve_schema(spec, parameter.get("schema"))
            if not property_schema:
                property_schema = {}
            if not isinstance(property_schema, dict):
                property_schema = {}

            description = parameter.get("description")
            if isinstance(description, str) and description:
                property_schema.setdefault("description", description)

            schema["properties"][name] = property_schema
            if parameter.get("required") is True and name not in required:
                required.append(name)

        request_body = operation.get("requestBody")
        if isinstance(request_body, dict):
            body_schema = self._build_request_body_schema(spec, request_body)
            if body_schema is not None:
                schema["properties"]["body"] = body_schema
                if request_body.get("required") is True:
                    required.append("body")

        if required:
            schema["required"] = required
        return schema

    def _build_request_body_schema(
        self,
        spec: dict[str, Any],
        request_body: dict[str, Any],
    ) -> dict[str, Any] | None:
        content = request_body.get("content")
        if not isinstance(content, dict) or not content:
            return None

        media_type = "application/json" if "application/json" in content else next(iter(content))
        media_schema = content.get(media_type)
        if not isinstance(media_schema, dict):
            return None

        resolved_schema = self._resolve_schema(spec, media_schema.get("schema"))
        if resolved_schema is None:
            return None
        return resolved_schema

    def _resolve_schema(self, spec: dict[str, Any], schema: Any) -> dict[str, Any] | None:
        if not isinstance(schema, dict):
            return None
        ref = schema.get("$ref")
        if not isinstance(ref, str):
            return deepcopy(schema)

        prefix = "#/components/schemas/"
        if not ref.startswith(prefix):
            return deepcopy(schema)

        schema_name = ref.removeprefix(prefix)
        components = spec.get("components")
        if not isinstance(components, dict):
            return deepcopy(schema)

        schemas = components.get("schemas")
        if not isinstance(schemas, dict):
            return deepcopy(schema)

        resolved = schemas.get(schema_name)
        if not isinstance(resolved, dict):
            return deepcopy(schema)
        return deepcopy(resolved)

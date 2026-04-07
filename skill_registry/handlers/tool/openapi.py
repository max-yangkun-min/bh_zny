"""HTTP / OpenAPI tool provider handler."""

from __future__ import annotations

import json
import re
import time
from copy import deepcopy
from typing import Any

import httpx
import yaml

from ..base import ActionResult, ConfigField, ResourceHandler
from ..mixins import ConnectionMixin, DiscoveryMixin, EndpointMixin, SpecMixin
from .. import register_handler

USER_AGENT = "BladeHub/1.0"
_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


class OpenAPIToolHandler(ConnectionMixin, DiscoveryMixin, SpecMixin, EndpointMixin, ResourceHandler):
    type_key = "tool"
    subtype = "http"
    driver = None
    display_name = "HTTP / OpenAPI"
    description = "HTTP service with OpenAPI spec"

    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(key="url", label="Service URL", field_type="text", required=True, placeholder="https://api.example.com"),
        ]

    async def test_connection(self, config: dict, secrets: dict) -> ActionResult:
        start = time.monotonic()
        try:
            url = self._resolve_openapi_url(config)
            await self._http_get(url)
            elapsed = round((time.monotonic() - start) * 1000, 1)
            return ActionResult(success=True, message="连接成功", latency_ms=elapsed)
        except Exception as e:
            elapsed = round((time.monotonic() - start) * 1000, 1)
            return ActionResult(success=False, message=str(e), latency_ms=elapsed)

    async def discover(self, config: dict, secrets: dict, extra: dict) -> list[dict]:
        # Try fetching spec from URL first; fall back to cached spec
        try:
            spec = await self._fetch_spec(config)
            extra["openapi_spec_cache"] = json.dumps(spec)
        except Exception:
            # URL fetch failed — use cached spec if available
            cache = extra.get("openapi_spec_cache")
            if not cache:
                raise  # No cache, re-raise the original error
            spec = self._parse_spec_text(cache, "")
        return self._parse_tools(spec)

    async def health_check(self, config: dict, secrets: dict, extra: dict) -> bool:
        try:
            # Try OpenAPI spec URL first
            url = self._resolve_openapi_url(config)
            await self._http_get(url)
            return True
        except Exception:
            pass
        try:
            # Fall back to base URL connectivity check (any response = alive)
            base_url = str(extra.get("normalized_url") or config.get("url", "")).rstrip("/")
            if base_url:
                timeout = httpx.Timeout(10)
                async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
                    await client.get(base_url)  # any response (even 404) means server is up
                return True
        except Exception:
            pass
        return False

    async def on_create(self, config: dict, secrets: dict, extra: dict) -> dict:
        from ..base import normalize_provider_url
        url = config.get("url", "")
        extra["normalized_url"] = normalize_provider_url(url, "http")
        extra["openapi_url"] = self._normalize_openapi_url(url)
        return extra

    async def on_update(self, config: dict, secrets: dict, extra: dict, changed_fields: set[str]) -> dict:
        if "url" in changed_fields or "config" in changed_fields:
            from ..base import normalize_provider_url
            url = config.get("url", "")
            extra["normalized_url"] = normalize_provider_url(url, "http")
            extra["openapi_url"] = self._normalize_openapi_url(url)
        return extra

    # --- Mixin method implementations --------------------------------------

    async def upload_spec(self, config: dict, secrets: dict, extra: dict, params: dict) -> ActionResult:
        content = params.get("content", "")
        if not content:
            return ActionResult(success=False, message="Missing 'content' parameter")
        if len(content) > 10 * 1024 * 1024:
            return ActionResult(success=False, message="Spec too large (max 10MB)")
        try:
            spec, tools = self.parse_spec_from_upload(content)
        except Exception as exc:
            return ActionResult(success=False, message=f"Invalid OpenAPI spec: {exc}")
        extra["openapi_spec_cache"] = content
        # Extract server URL from spec (skip relative URLs like "/v1")
        server_url = self._extract_server_url(spec)
        if server_url and server_url.startswith(("http://", "https://")):
            config["url"] = server_url
            from ..base import normalize_provider_url
            try:
                extra["normalized_url"] = normalize_provider_url(server_url, "http")
                extra["openapi_url"] = self._normalize_openapi_url(server_url)
            except ValueError:
                pass  # Keep existing URL if normalization fails
        return ActionResult(
            success=True,
            message=f"已解析 {len(tools)} 个工具",
            data={"items": tools, "server_url": server_url},
        )

    async def get_spec(self, config: dict, secrets: dict, extra: dict, params: dict) -> ActionResult:
        cache = extra.get("openapi_spec_cache")
        if not cache:
            return ActionResult(success=False, message="No cached OpenAPI spec")
        return ActionResult(success=True, message="OK", data={"spec": cache})

    async def endpoint_test(self, config: dict, extra: dict, params: dict) -> ActionResult:
        """Send a test request to a specific endpoint."""
        import time as _time

        method = str(params.get("method", "GET")).upper()
        path = str(params.get("path", "/"))
        query_params = params.get("query", {})
        body = params.get("body")
        headers = params.get("headers", {})

        # Use normalized_url (without /openapi.json suffix) as base URL
        base_url = str(extra.get("normalized_url") or config.get("url", "")).rstrip("/")
        if not base_url:
            return ActionResult(success=False, message="No base URL configured")

        url = f"{base_url}{path}"
        start = _time.monotonic()

        try:
            timeout = httpx.Timeout(30)
            async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
                resp = await client.request(
                    method=method,
                    url=url,
                    params=query_params if query_params else None,
                    json=body if body and method in ("POST", "PUT", "PATCH") else None,
                    headers=headers if headers else None,
                )
            elapsed = round((_time.monotonic() - start) * 1000, 1)

            # Try to parse response as JSON
            try:
                resp_body = resp.json()
            except Exception:
                resp_body = resp.text[:2000]

            return ActionResult(
                success=resp.status_code < 400,
                message=f"{resp.status_code} {resp.reason_phrase}",
                data={
                    "status_code": resp.status_code,
                    "headers": dict(resp.headers),
                    "body": resp_body,
                },
                latency_ms=elapsed,
            )
        except Exception as exc:
            elapsed = round((_time.monotonic() - start) * 1000, 1)
            return ActionResult(success=False, message=str(exc), latency_ms=elapsed)

    # --- Server URL extraction --------------------------------------------

    @staticmethod
    def _extract_server_url(spec: dict[str, Any]) -> str | None:
        """Extract the best server URL from an OpenAPI spec.

        Prefers LAN/private addresses over public ones.
        """
        servers = spec.get("servers")
        if not isinstance(servers, list) or not servers:
            return None

        urls: list[str] = []
        for s in servers:
            if isinstance(s, dict) and isinstance(s.get("url"), str) and s["url"].strip():
                urls.append(s["url"].strip().rstrip("/"))

        if not urls:
            return None
        if len(urls) == 1:
            return urls[0]

        # Prefer LAN/private addresses
        import re
        lan_patterns = [
            r"//localhost[:/]",
            r"//127\.",
            r"//10\.",
            r"//172\.(1[6-9]|2\d|3[01])\.",
            r"//192\.168\.",
            r"//\[?fe80:",
            r"//\[?fd",
        ]
        for url in urls:
            for pat in lan_patterns:
                if re.search(pat, url):
                    return url

        return urls[0]

    # --- Spec fetching & parsing ------------------------------------------

    async def _fetch_spec(self, config: dict) -> dict[str, Any]:
        url = self._resolve_openapi_url(config)
        response = await self._http_get(url)
        return self._parse_spec_text(response.text, response.headers.get("content-type", ""))

    def _resolve_openapi_url(self, config: dict) -> str:
        url = config.get("url", "")
        return self._normalize_openapi_url(url)

    @staticmethod
    def _normalize_openapi_url(url: str) -> str:
        from urllib.parse import urlsplit, urlunsplit
        parsed = urlsplit(url.rstrip("/"))
        path_lower = parsed.path.lower()
        if path_lower.endswith(("openapi.json", "openapi.yaml", "openapi.yml")):
            return url.rstrip("/")
        new_path = parsed.path.rstrip("/") + "/openapi.json"
        return urlunsplit((parsed.scheme, parsed.netloc, new_path, parsed.query, ""))

    @staticmethod
    async def _http_get(url: str) -> httpx.Response:
        timeout = httpx.Timeout(30)
        async with httpx.AsyncClient(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
            response = await client.get(url)
            response.raise_for_status()
            return response

    @staticmethod
    def _parse_spec_text(content: str, content_type: str) -> dict[str, Any]:
        lowered = content_type.lower()
        if "json" in lowered:
            parsed = json.loads(content)
        else:
            try:
                parsed = json.loads(content)
            except json.JSONDecodeError:
                parsed = yaml.safe_load(content)
        if not isinstance(parsed, dict):
            raise ValueError("OpenAPI spec must be a JSON/YAML object")
        return parsed

    def parse_spec_from_upload(self, content: str) -> tuple[dict[str, Any], list[dict]]:
        """Parse uploaded OpenAPI spec text.  Returns ``(spec, discovered_tools)``."""
        spec = self._parse_spec_text(content, "")
        tools = self._parse_tools(spec)
        return spec, tools

    # --- Tool extraction from OpenAPI spec --------------------------------

    def _parse_tools(self, spec: dict[str, Any]) -> list[dict]:
        paths = spec.get("paths")
        if not isinstance(paths, dict):
            return []

        discovered: list[dict] = []
        for path, path_item in paths.items():
            if not isinstance(path, str) or not isinstance(path_item, dict):
                continue
            common_parameters = path_item.get("parameters", [])
            for method, operation in path_item.items():
                method_name = method.lower()
                if method_name not in _HTTP_METHODS or not isinstance(operation, dict):
                    continue
                operation_id = operation.get("operationId")
                discovered.append({
                    "tool_key": f"{method_name}:{path}",
                    "name": self._build_tool_name(method_name, path, operation_id),
                    "description": self._build_description(operation),
                    "input_schema": self._build_input_schema(spec, common_parameters, operation),
                    "extra": self._build_extra(path, method_name, operation_id),
                })
        return discovered

    @staticmethod
    def _build_tool_name(method: str, path: str, operation_id: Any) -> str:
        if isinstance(operation_id, str) and operation_id:
            return operation_id
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", path.strip("/")).strip("_").lower()
        return f"{method}_{slug or 'root'}"

    @staticmethod
    def _build_description(operation: dict[str, Any]) -> str:
        summary = operation.get("summary")
        if isinstance(summary, str) and summary:
            return summary
        desc = operation.get("description")
        return desc if isinstance(desc, str) else ""

    @staticmethod
    def _build_extra(path: str, method: str, operation_id: Any) -> dict[str, Any]:
        extra: dict[str, Any] = {"method": method.upper(), "path": path}
        if isinstance(operation_id, str) and operation_id:
            extra["operation_id"] = operation_id
        return extra

    def _build_input_schema(self, spec: dict, common_parameters: Any, operation: dict) -> dict:
        schema: dict[str, Any] = {"type": "object", "properties": {}}
        required: list[str] = []

        parameters: list = []
        if isinstance(common_parameters, list):
            parameters.extend(common_parameters)
        op_params = operation.get("parameters", [])
        if isinstance(op_params, list):
            parameters.extend(op_params)

        for param in parameters:
            if not isinstance(param, dict):
                continue
            name = param.get("name")
            location = param.get("in")
            if not isinstance(name, str) or location not in {"query", "path", "header"}:
                continue
            prop_schema = self._resolve_schema(spec, param.get("schema")) or {}
            if not isinstance(prop_schema, dict):
                prop_schema = {}
            desc = param.get("description")
            if isinstance(desc, str) and desc:
                prop_schema.setdefault("description", desc)
            schema["properties"][name] = prop_schema
            if param.get("required") is True and name not in required:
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

    def _build_request_body_schema(self, spec: dict, request_body: dict) -> dict | None:
        content = request_body.get("content")
        if not isinstance(content, dict) or not content:
            return None
        media_type = "application/json" if "application/json" in content else next(iter(content))
        media_schema = content.get(media_type)
        if not isinstance(media_schema, dict):
            return None
        return self._resolve_schema(spec, media_schema.get("schema"))

    @staticmethod
    def _resolve_schema(spec: dict, schema: Any) -> dict | None:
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


register_handler(OpenAPIToolHandler())

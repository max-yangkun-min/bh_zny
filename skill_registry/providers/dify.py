from __future__ import annotations

import json
from typing import Any

import httpx

from skill_registry.config import settings
from skill_registry.tool_models import ToolProvider

from .base import BaseProvider, DiscoveredTool

_STRING_CONTROLS = {
    "paragraph",
    "text-input",
    "text_input",
    "input",
    "select",
}
_NUMBER_CONTROLS = {
    "number",
    "number-input",
    "number_input",
}
_INTEGER_CONTROLS = {
    "slider",
}
_BOOLEAN_CONTROLS = {
    "switch",
    "checkbox",
    "bool",
    "boolean",
}
_ARRAY_CONTROLS = {
    "file",
    "files",
}


class DifyProvider(BaseProvider):
    async def discover_tools(self, provider: ToolProvider) -> list[DiscoveredTool]:
        try:
            info = await self._get_json(provider, "/v1/info")
            self._update_provider_config(provider, info)
            parameters = await self._get_json(provider, "/v1/parameters")
            input_schema = self._build_input_schema(parameters.get("user_input_form"))
            return [
                DiscoveredTool(
                    tool_key="default",
                    name=self._get_string(info.get("name")) or provider.name,
                    description=self._get_string(info.get("description")) or provider.description,
                    input_schema=input_schema,
                    extra={},
                )
            ]
        except Exception:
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
            await self._get_json(provider, "/v1/info")
        except Exception:
            return False
        return True

    async def _get_json(self, provider: ToolProvider, path: str) -> dict[str, Any]:
        response = await self._request("GET", f"{provider.normalized_url.rstrip('/')}{path}", provider)
        payload = json.loads(response.text)
        if not isinstance(payload, dict):
            raise ValueError("Dify API response must be a JSON object")
        return payload

    async def _request(self, method: str, url: str, provider: ToolProvider) -> httpx.Response:
        timeout = httpx.Timeout(settings.health_check_timeout)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.request(
                method,
                url,
                headers={"Authorization": f"Bearer {self._get_app_api_key(provider)}"},
            )
            response.raise_for_status()
            return response

    def _get_app_api_key(self, provider: ToolProvider) -> str:
        secrets = self._load_secrets(provider)
        app_api_key = secrets.get("app_api_key")
        if not isinstance(app_api_key, str) or not app_api_key:
            raise ValueError("Dify provider secrets must include app_api_key")
        return app_api_key

    def _load_config(self, provider: ToolProvider) -> dict[str, Any]:
        raw_config = provider.config_json
        if isinstance(raw_config, dict):
            return raw_config
        if not raw_config:
            return {}

        config = json.loads(raw_config)
        if not isinstance(config, dict):
            raise ValueError("Dify provider config must be a JSON object")
        return config

    def _load_secrets(self, provider: ToolProvider) -> dict[str, Any]:
        raw_secrets = getattr(provider, "secrets_json", "{}")
        if isinstance(raw_secrets, dict):
            return raw_secrets
        if not raw_secrets:
            return {}

        secrets = json.loads(raw_secrets)
        if not isinstance(secrets, dict):
            raise ValueError("Dify provider secrets must be a JSON object")
        return secrets

    def _update_provider_config(self, provider: ToolProvider, info: dict[str, Any]) -> None:
        config = self._load_config(provider)
        name = self._get_string(info.get("name"))
        description = self._get_string(info.get("description"))
        mode = self._get_string(info.get("mode"))
        if name:
            config["app_name"] = name
        if description:
            config["app_description"] = description
        if mode:
            config["app_mode"] = mode
            if mode == "workflow":
                config["response_modes"] = ["blocking", "streaming"]
        provider.config_json = json.dumps(config)

    def _build_input_schema(self, user_input_form: Any) -> dict[str, Any]:
        if not isinstance(user_input_form, list):
            return {}

        properties: dict[str, Any] = {}
        required: list[str] = []

        for item in user_input_form:
            variable, property_schema, is_required = self._build_form_property(item)
            if variable is None or property_schema is None:
                continue
            properties[variable] = property_schema
            if is_required:
                required.append(variable)

        schema: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            schema["required"] = required
        return schema

    def _build_form_property(self, item: Any) -> tuple[str | None, dict[str, Any] | None, bool]:
        if not isinstance(item, dict) or len(item) != 1:
            return None, None, False

        control_type, control_config = next(iter(item.items()))
        if not isinstance(control_type, str) or not isinstance(control_config, dict):
            return None, None, False

        variable = self._get_string(control_config.get("variable"))
        if not variable:
            return None, None, False

        property_schema = self._build_property_schema(control_type, control_config)
        return variable, property_schema, control_config.get("required") is True

    def _build_property_schema(self, control_type: str, control_config: dict[str, Any]) -> dict[str, Any]:
        schema: dict[str, Any] = {"type": self._infer_json_type(control_type, control_config)}

        label = self._get_string(control_config.get("label"))
        if label:
            schema["title"] = label

        description = self._get_string(control_config.get("description"))
        if description:
            schema["description"] = description

        options = control_config.get("options")
        enum_values = self._extract_enum_values(options)
        if enum_values:
            schema["enum"] = enum_values

        default = control_config.get("default")
        if default is not None:
            schema["default"] = default

        max_length = control_config.get("max_length")
        if isinstance(max_length, int) and max_length >= 0 and schema["type"] == "string":
            schema["maxLength"] = max_length

        return schema

    def _infer_json_type(self, control_type: str, control_config: dict[str, Any]) -> str:
        normalized_type = control_type.lower()
        if normalized_type in _NUMBER_CONTROLS:
            return "number"
        if normalized_type in _INTEGER_CONTROLS:
            return "integer"
        if normalized_type in _BOOLEAN_CONTROLS:
            return "boolean"
        if normalized_type in _ARRAY_CONTROLS:
            return "array"

        default = control_config.get("default")
        if isinstance(default, bool):
            return "boolean"
        if isinstance(default, int) and not isinstance(default, bool):
            return "integer"
        if isinstance(default, float):
            return "number"
        if isinstance(default, list):
            return "array"
        if isinstance(default, dict):
            return "object"
        if normalized_type in _STRING_CONTROLS:
            return "string"
        return "string"

    def _extract_enum_values(self, options: Any) -> list[Any]:
        if not isinstance(options, list):
            return []

        enum_values: list[Any] = []
        for option in options:
            if isinstance(option, dict):
                value = option.get("value")
                if value is not None:
                    enum_values.append(value)
                continue
            if isinstance(option, (str, int, float, bool)):
                enum_values.append(option)
        return enum_values

    def _get_string(self, value: Any) -> str | None:
        if isinstance(value, str) and value:
            return value
        return None

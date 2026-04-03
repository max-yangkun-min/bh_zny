from __future__ import annotations

import json
from typing import Any

from sqlmodel import SQLModel

from .resource_schemas import ResourceItemResponse


# Map table name → type label
_TABLE_TYPE_MAP = {
    "data_sources": "datasource",
    "knowledge_bases": "knowledgebase",
    "agents": "agent",
}


def resource_to_response(resource: SQLModel, resource_type: str | None = None) -> ResourceItemResponse:
    """Build a unified response from any resource model."""
    table_name = getattr(resource, "__tablename__", "")
    rtype = resource_type or _TABLE_TYPE_MAP.get(table_name, table_name)

    config = _safe_parse(resource.config_json)  # type: ignore[attr-defined]
    secrets = _safe_parse(resource.secrets_json)  # type: ignore[attr-defined]
    # Merge masked secrets into config
    masked = _mask_secret_value(secrets)
    if isinstance(masked, dict):
        config.update(masked)

    tags_raw = resource.tags  # type: ignore[attr-defined]
    tags = [t.strip() for t in tags_raw.split(",") if t.strip()] if tags_raw else []

    return ResourceItemResponse(
        id=resource.id,  # type: ignore[attr-defined]
        type=rtype,
        name=resource.name,  # type: ignore[attr-defined]
        description=resource.description,  # type: ignore[attr-defined]
        tags=tags,
        subtype=resource.subtype,  # type: ignore[attr-defined]
        driver=getattr(resource, "driver", None),
        config=config,
        created_at=resource.created_at,  # type: ignore[attr-defined]
        updated_at=resource.updated_at,  # type: ignore[attr-defined]
        status=getattr(resource, "status", None),
        status_message=getattr(resource, "status_message", None),
        last_tested_at=getattr(resource, "last_tested_at", None),
    )


def mask_secrets(secrets_json: str) -> str:
    try:
        payload = json.loads(secrets_json or "{}")
    except json.JSONDecodeError:
        return "{}"
    return json.dumps(_mask_secret_value(payload))


def _mask_secret_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _mask_secret_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_mask_secret_value(item) for item in value]
    if isinstance(value, str):
        if not value:
            return value
        if len(value) <= 8:
            return "****"
        return f"{value[:4]}****{value[-4:]}"
    return value


def _safe_parse(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}

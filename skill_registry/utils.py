"""Shared utility functions."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any


# ---------------------------------------------------------------------------
# Shared timestamp helper
# ---------------------------------------------------------------------------

def utcnow_iso() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Secret masking
# ---------------------------------------------------------------------------

def mask_secrets(secrets_json: str) -> str:
    try:
        payload = json.loads(secrets_json or "{}")
    except json.JSONDecodeError:
        return "{}"
    return json.dumps(mask_secret_value(payload))


def mask_secret_value(value: Any) -> Any:
    """Recursively mask secret values for safe display."""
    if isinstance(value, dict):
        return {key: mask_secret_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [mask_secret_value(item) for item in value]
    if isinstance(value, str):
        if not value:
            return value
        if len(value) <= 8:
            return "****"
        return f"{value[:4]}****{value[-4:]}"
    return value


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------

def safe_json_loads(value: str | None) -> dict[str, Any]:
    """Parse a JSON string, returning an empty dict on failure."""
    if not value:
        return {}
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


# ---------------------------------------------------------------------------
# Legacy helpers (kept for old routers that still import from here)
# ---------------------------------------------------------------------------

# Old routers import these names; they'll be removed with the old routers.
_mask_secret_value = mask_secret_value
_safe_parse = safe_json_loads

_TABLE_TYPE_MAP = {
    "data_sources": "datasource",
    "knowledge_bases": "knowledgebase",
}


def resource_to_response(resource, resource_type: str | None = None):
    """Legacy response builder for old routers. Use resource_service.resource_to_response for new code."""
    from sqlmodel import SQLModel

    table_name = getattr(resource, "__tablename__", "")
    rtype = resource_type or _TABLE_TYPE_MAP.get(table_name, table_name)

    config = safe_json_loads(resource.config_json)
    secrets = safe_json_loads(resource.secrets_json)
    masked = mask_secret_value(secrets)
    if isinstance(masked, dict):
        config.update(masked)

    tags_raw = resource.tags
    tags = [t.strip() for t in tags_raw.split(",") if t.strip()] if tags_raw else []

    # Import the old schema for backward compatibility
    return {
        "id": resource.id,
        "type": rtype,
        "name": resource.name,
        "description": resource.description,
        "tags": tags,
        "subtype": resource.subtype,
        "driver": getattr(resource, "driver", None),
        "config": config,
        "created_at": resource.created_at,
        "updated_at": resource.updated_at,
        "status": getattr(resource, "status", None),
        "status_message": getattr(resource, "status_message", None),
        "last_tested_at": getattr(resource, "last_tested_at", None),
    }

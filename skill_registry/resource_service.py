"""Unified resource service – CRUD, action dispatch, tool discovery.

Replaces the old ``resource_registry.py``, ``tool_registry.py``, and
``scenario_registry.py`` with a single service layer that delegates to
the handler registry.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from .handlers import get_handler, list_handlers
from .handlers.base import ActionResult
from .resource_models import DiscoveredTool, Resource, ResourceHealthLog
from .utils import utcnow_iso

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Secret helpers
# ---------------------------------------------------------------------------

def _split_secrets(config: dict[str, Any], secret_keys: set[str]) -> tuple[dict[str, Any], dict[str, str]]:
    """Separate secret fields from config."""
    clean: dict[str, Any] = {}
    secrets: dict[str, str] = {}
    for key, value in config.items():
        if key in secret_keys:
            secrets[key] = str(value) if value is not None else ""
        else:
            clean[key] = value
    return clean, secrets


def _mask_secret_value(value: Any) -> Any:
    """Recursively mask secret values for response."""
    if isinstance(value, dict):
        return {k: _mask_secret_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask_secret_value(v) for v in value]
    if isinstance(value, str):
        if not value:
            return value
        if len(value) <= 8:
            return "****"
        return f"{value[:4]}****{value[-4:]}"
    return value


def _safe_json_loads(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


# ---------------------------------------------------------------------------
# CRUD operations
# ---------------------------------------------------------------------------

async def create_resource(
    request_type: str,
    request_subtype: str,
    request_driver: str | None,
    request_name: str,
    request_description: str,
    request_tags: list[str],
    request_config: dict[str, Any],
    request_extra: dict[str, Any],
    session,
    *,
    owner_user_id: str | None = None,
) -> Resource:
    """Create a new resource."""
    handler = get_handler(request_type, request_subtype, request_driver)
    handler.validate_config(request_config)

    config, secrets = _split_secrets(request_config, handler.secret_keys())
    extra = dict(request_extra)

    # Strip system-managed keys from user-supplied extra; bind official skill
    extra.pop("official_skill_id", None)
    if handler.official_skill_id:
        extra["official_skill_id"] = handler.official_skill_id

    resource = Resource(
        type=request_type,
        subtype=request_subtype,
        driver=request_driver or "",
        name=request_name,
        description=request_description,
        tags=",".join(request_tags),
        config_json=json.dumps(config),
        secrets_json=json.dumps(secrets),
        extra_json=json.dumps(extra),
        owner_user_id=owner_user_id,
    )
    session.add(resource)

    # Run on_create hook before first commit so insert + hook are atomic
    try:
        await session.flush()  # get resource.id without committing
        extra = await handler.on_create(config, secrets, extra)
        # Re-inject official_skill_id in case hook replaced extra dict
        if handler.official_skill_id:
            extra["official_skill_id"] = handler.official_skill_id
        resource.extra_json = json.dumps(extra)
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ValueError(
            f"Resource with type={request_type!r} subtype={request_subtype!r} "
            f"name={request_name!r} already exists"
        ) from exc
    await session.refresh(resource)

    # Auto-discover tools (best-effort, failures don't roll back creation)
    if handler.get_action_def("discover") is not None:
        await _discover_and_sync(resource, handler, session)
        await session.refresh(resource)

    return resource


async def list_resources(
    session,
    *,
    type_filter: str | None = None,
    subtype_filter: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[Resource]:
    """List resources with optional type/subtype filtering and pagination."""
    stmt = select(Resource).order_by(Resource.id)
    if type_filter:
        stmt = stmt.where(Resource.type == type_filter)
    if subtype_filter:
        stmt = stmt.where(Resource.subtype == subtype_filter)
    stmt = stmt.offset(offset).limit(limit)
    results = (await session.exec(stmt)).all()
    return list(results)


async def get_resource(resource_id: int, session) -> Resource:
    """Get a single resource by ID."""
    resource = await session.get(Resource, resource_id)
    if resource is None:
        raise LookupError(f"Resource not found: {resource_id}")
    return resource


async def update_resource(
    resource_id: int,
    *,
    name: str | None = None,
    description: str | None = None,
    tags: list[str] | None = None,
    config: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
    session,
) -> Resource:
    """Update an existing resource."""
    resource = await get_resource(resource_id, session)
    handler = get_handler(resource.type, resource.subtype, resource.driver)
    changed_fields: set[str] = set()

    if name is not None:
        resource.name = name
        changed_fields.add("name")
    if description is not None:
        resource.description = description
        changed_fields.add("description")
    if tags is not None:
        resource.tags = ",".join(tags)
        changed_fields.add("tags")

    if config is not None:
        new_config, new_secrets = _split_secrets(config, handler.secret_keys())
        resource.config_json = json.dumps(new_config)
        # Preserve existing secrets when new value is masked
        existing_secrets = _safe_json_loads(resource.secrets_json)
        for key, value in new_secrets.items():
            if "****" not in value:
                existing_secrets[key] = value
        resource.secrets_json = json.dumps(existing_secrets)
        changed_fields.add("config")

    if extra is not None:
        existing_extra = _safe_json_loads(resource.extra_json)
        # Strip system-managed keys from user-supplied extra
        extra.pop("official_skill_id", None)
        existing_extra.update(extra)
        resource.extra_json = json.dumps(existing_extra)
        changed_fields.add("extra")

    resource.updated_at = utcnow_iso()

    # Lifecycle hook
    current_config = _safe_json_loads(resource.config_json)
    current_secrets = _safe_json_loads(resource.secrets_json)
    current_extra = _safe_json_loads(resource.extra_json)
    updated_extra = await handler.on_update(current_config, current_secrets, current_extra, changed_fields)
    # Re-inject official_skill_id in case hook replaced extra dict
    if handler.official_skill_id and "official_skill_id" not in updated_extra:
        updated_extra["official_skill_id"] = handler.official_skill_id
    resource.extra_json = json.dumps(updated_extra)

    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ValueError("Resource with this type, subtype, and name already exists") from exc
    await session.refresh(resource)

    # Re-discover if config changed and handler supports it
    if "config" in changed_fields and handler.get_action_def("discover") is not None:
        await _discover_and_sync(resource, handler, session)
        await session.refresh(resource)

    return resource


async def delete_resource(resource_id: int, session) -> None:
    """Delete a resource and cascade to tools/logs."""
    resource = await get_resource(resource_id, session)
    handler = get_handler(resource.type, resource.subtype, resource.driver)

    config = _safe_json_loads(resource.config_json)
    secrets = _safe_json_loads(resource.secrets_json)
    extra = _safe_json_loads(resource.extra_json)
    await handler.on_delete(config, secrets, extra)

    # Remove search documents for tools
    if resource.type == "tool" and resource.id is not None:
        tools = (
            await session.exec(select(DiscoveredTool).where(DiscoveredTool.resource_id == resource.id))
        ).all()
        _remove_tool_search_docs(resource.id, [t.tool_key for t in tools])

    await session.delete(resource)
    await session.commit()


# ---------------------------------------------------------------------------
# Action execution
# ---------------------------------------------------------------------------

async def execute_action(
    resource_id: int,
    action: str,
    params: dict[str, Any],
    session,
) -> ActionResult:
    """Execute an action on a resource via its handler.

    Post-processing is driven by ``ActionDef.effects`` (or
    ``ActionResult.effects`` runtime override), not hardcoded action names.
    """
    resource = await get_resource(resource_id, session)
    handler = get_handler(resource.type, resource.subtype, resource.driver)

    action_def = handler.get_action_def(action)
    if action_def is None:
        raise ValueError(f"Unsupported action: {action}")

    config = _safe_json_loads(resource.config_json)
    secrets = _safe_json_loads(resource.secrets_json)
    extra = _safe_json_loads(resource.extra_json)

    result = await handler.execute_action(action, config, secrets, extra, params)

    # Determine effects: runtime override > action definition
    effects = result.effects if result.effects is not None else action_def.effects

    dirty = False

    if effects.get("update_extra"):
        resource.extra_json = json.dumps(extra)
        dirty = True

    if effects.get("update_config"):
        resource.config_json = json.dumps(config)
        dirty = True

    if effects.get("update_status") and resource.status != "unavailable":
        resource.status = "healthy" if result.success else "unhealthy"
        resource.status_message = result.message
        resource.last_checked_at = utcnow_iso()
        resource.updated_at = utcnow_iso()
        await _record_health_log(resource, result, session)
        dirty = True

    if effects.get("sync_tools") and result.success:
        items = result.data.get("items", [])
        await _sync_discovered_tools(resource, items, session)
        # Use the handler-mutated extra dict (not the stale DB value)
        extra["tool_count"] = len(items)
        resource.extra_json = json.dumps(extra)
        dirty = True

    if dirty:
        await session.commit()
        await session.refresh(resource)

    # Refresh search index after tool sync (must be after commit)
    if effects.get("sync_tools") and result.success:
        await _refresh_tool_search_docs(resource, session)

    return result


# ---------------------------------------------------------------------------
# Tool discovery helpers
# ---------------------------------------------------------------------------

async def _discover_and_sync(resource: Resource, handler, session) -> None:
    """Discover tools via handler and sync to DB."""
    config = _safe_json_loads(resource.config_json)
    secrets = _safe_json_loads(resource.secrets_json)
    extra = _safe_json_loads(resource.extra_json)

    try:
        items = await handler.discover(config, secrets, extra)
    except Exception as exc:
        resource.status = "unhealthy"
        resource.status_message = str(exc)
        resource.last_checked_at = utcnow_iso()
        resource.updated_at = utcnow_iso()
        await _record_health_log(
            resource, ActionResult(success=False, message=str(exc)), session,
        )
        await session.commit()
        logger.warning("Discovery failed for resource_id=%s: %s", resource.id, exc)
        return

    # Update extra (handler may have cached spec, etc.)
    resource.extra_json = json.dumps(extra)

    await _sync_discovered_tools(resource, items, session)
    # Store tool count in extra for list endpoint visibility
    extra["tool_count"] = len(items)
    resource.extra_json = json.dumps(extra)
    resource.status = "healthy"
    resource.status_message = f"已发现 {len(items)} 个工具"
    resource.last_checked_at = utcnow_iso()
    resource.updated_at = utcnow_iso()
    await _record_health_log(
        resource, ActionResult(success=True, message=resource.status_message), session,
    )
    await session.commit()

    # Refresh search index with updated tool documents
    await _refresh_tool_search_docs(resource, session)


async def _sync_discovered_tools(
    resource: Resource,
    discovered: list[dict],
    session,
) -> None:
    """Insert/update/delete discovered tools to match *discovered* list."""
    if resource.id is None:
        return

    existing = (
        await session.exec(select(DiscoveredTool).where(DiscoveredTool.resource_id == resource.id))
    ).all()
    existing_by_key = {t.tool_key: t for t in existing}
    discovered_keys: set[str] = set()

    for item in discovered:
        key = item["tool_key"]
        discovered_keys.add(key)
        tool = existing_by_key.get(key)
        if tool is None:
            session.add(DiscoveredTool(
                resource_id=resource.id,
                tool_key=key,
                name=item.get("name", key),
                description=item.get("description", ""),
                input_schema_json=json.dumps(item.get("input_schema", {})),
                extra_json=json.dumps(item.get("extra", {})),
            ))
        else:
            tool.name = item.get("name", key)
            tool.description = item.get("description", "")
            tool.input_schema_json = json.dumps(item.get("input_schema", {}))
            tool.extra_json = json.dumps(item.get("extra", {}))
            tool.updated_at = utcnow_iso()

    for tool in existing:
        if tool.tool_key not in discovered_keys:
            await session.delete(tool)


async def _record_health_log(resource: Resource, result: ActionResult, session) -> None:
    if resource.id is None:
        return
    session.add(ResourceHealthLog(
        resource_id=resource.id,
        status="healthy" if result.success else "unhealthy",
        message=result.message,
        latency_ms=int(result.latency_ms) if result.latency_ms is not None else None,
    ))


# ---------------------------------------------------------------------------
# Search integration
# ---------------------------------------------------------------------------

def _remove_tool_search_docs(resource_id: int, tool_keys: list[str]) -> None:
    """Remove tool search documents."""
    from .search.document import tool_document_id
    from .search.engine import search_engine
    doc_ids = [tool_document_id(resource_id, key) for key in tool_keys]
    search_engine.remove_tools(doc_ids)


async def _refresh_tool_search_docs(resource: Resource, session) -> None:
    """Refresh search index with resource's discovered tools."""
    if resource.id is None:
        return
    from .search.document import discovered_tool_to_document
    from .search.engine import search_engine

    tools = (await session.exec(
        select(DiscoveredTool)
        .where(DiscoveredTool.resource_id == resource.id)
        .order_by(DiscoveredTool.tool_key)
    )).all()
    docs = [discovered_tool_to_document(t, resource) for t in tools]
    search_engine.update_tools(docs, provider_id=resource.id)


# ---------------------------------------------------------------------------
# Response helpers
# ---------------------------------------------------------------------------

async def validate_skill_bindings(session) -> int:
    """Check all resources with official_skill_id bindings.

    If the bound skill doesn't exist in the registry, mark the resource
    as unavailable.  Also backfills official_skill_id for pre-existing
    resources whose handler now declares one.

    Returns count of resources marked unavailable.
    """
    from .registry import registry

    resources = (await session.exec(select(Resource))).all()
    unavailable = 0
    for resource in resources:
        extra = _safe_json_loads(resource.extra_json)
        skill_id = extra.get("official_skill_id")

        # Reconcile: ensure stored value matches handler's current declaration
        try:
            handler = get_handler(resource.type, resource.subtype, resource.driver or None)
        except ValueError:
            continue
        if handler.official_skill_id:
            if skill_id != handler.official_skill_id:
                skill_id = handler.official_skill_id
                extra["official_skill_id"] = skill_id
                resource.extra_json = json.dumps(extra)
        elif skill_id:
            # Handler no longer declares a skill — remove stale binding
            extra.pop("official_skill_id", None)
            resource.extra_json = json.dumps(extra)
            skill_id = None

        if not skill_id:
            continue

        if registry.get(skill_id) is None:
            resource.status = "unavailable"
            resource.status_message = f"官方技能 {skill_id} 未找到"
            resource.updated_at = utcnow_iso()
            unavailable += 1
        elif resource.status == "unavailable":
            # Skill is now available — restore resource
            resource.status = "unknown"
            resource.status_message = None
            resource.updated_at = utcnow_iso()

    await session.commit()
    return unavailable


def resource_to_response(resource: Resource) -> dict[str, Any]:
    """Convert a Resource model to a response dict."""
    handler = get_handler(resource.type, resource.subtype, resource.driver)

    config = _safe_json_loads(resource.config_json)
    secrets = _safe_json_loads(resource.secrets_json)
    # Merge plaintext secrets into config — frontend handles masking display
    config.update(secrets)

    tags_raw = resource.tags
    tags = [t.strip() for t in tags_raw.split(",") if t.strip()] if tags_raw else []

    extra = _safe_json_loads(resource.extra_json)

    return {
        "id": resource.id,
        "type": resource.type,
        "subtype": resource.subtype,
        "driver": resource.driver or None,  # Convert "" back to None for API
        "name": resource.name,
        "description": resource.description,
        "tags": tags,
        "config": config,
        "status": resource.status,
        "status_message": resource.status_message,
        "last_checked_at": resource.last_checked_at,
        "extra": extra,
        "official_skill_id": extra.get("official_skill_id"),
        "capabilities": [a.key for a in handler.list_actions()],
        "actions": [
            {
                "key": a.key,
                "label": a.label,
                "group": a.group,
                "description": a.description,
                "params_schema": a.params_schema,
                "dangerous": a.dangerous,
            }
            for a in handler.list_actions()
        ],
        "created_at": resource.created_at,
        "updated_at": resource.updated_at,
    }


def tool_to_response(tool: DiscoveredTool) -> dict[str, Any]:
    """Convert a DiscoveredTool to a response dict."""
    return {
        "id": tool.id,
        "resource_id": tool.resource_id,
        "tool_key": tool.tool_key,
        "name": tool.name,
        "description": tool.description,
        "input_schema": _safe_json_loads(tool.input_schema_json),
        "extra": _safe_json_loads(tool.extra_json),
        "created_at": tool.created_at,
        "updated_at": tool.updated_at,
    }


def health_log_to_response(log: ResourceHealthLog) -> dict[str, Any]:
    """Convert a ResourceHealthLog to a response dict."""
    return {
        "id": log.id,
        "resource_id": log.resource_id,
        "status": log.status,
        "message": log.message,
        "latency_ms": log.latency_ms,
        "checked_at": log.checked_at,
    }

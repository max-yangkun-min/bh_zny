"""Unified resource router – single entry point for all resource types."""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

logger = logging.getLogger(__name__)

from ..database import get_session
from ..handlers import get_handler, list_handlers
from ..resource_schemas import (
    ActionRequest,
    ActionResultResponse,
    CreateResourceRequest,
    ResourceDetailResponse,
    ResourceListResponse,
    ResourceResponse,
    TemplateResponse,
    UpdateResourceRequest,
)
from ..resource_service import (
    create_resource,
    delete_resource,
    execute_action,
    get_resource,
    health_log_to_response,
    list_resources,
    resource_to_response,
    tool_to_response,
    update_resource,
)
from ..auth.deps import optional_user_id, require_write_access
from ..resource_models import DiscoveredTool, Resource, ResourceHealthLog, ResourceInstallation
from .skills import _require_write_access

from sqlalchemy.exc import IntegrityError
from sqlmodel import select

router = APIRouter(tags=["resources"])


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------

@router.post("/resources", response_model=ResourceResponse)
async def create_resource_endpoint(
    request: CreateResourceRequest,
    session=Depends(get_session),
    user_id: str | None = Depends(require_write_access),
):
    try:
        resource = await create_resource(
            request_type=request.type,
            request_subtype=request.subtype,
            request_driver=request.driver,
            request_name=request.name,
            request_description=request.description,
            request_tags=request.tags,
            request_config=request.config,
            request_extra=request.extra,
            session=session,
            owner_user_id=user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Auto-install for the creator so it surfaces in their personal view immediately.
    if user_id is not None and resource.id is not None:
        session.add(
            ResourceInstallation(user_id=user_id, resource_id=resource.id)
        )
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()

    return resource_to_response(resource)


@router.get("/resources", response_model=ResourceListResponse)
async def list_resources_endpoint(
    type: str | None = None,
    subtype: str | None = None,
    limit: int = 200,
    offset: int = 0,
    session=Depends(get_session),
    user_id: str | None = Depends(optional_user_id),
):
    items = await list_resources(session, type_filter=type, subtype_filter=subtype, limit=limit, offset=offset)

    installed_ids: set[int] = set()
    if user_id is not None and items:
        rows = (
            await session.exec(
                select(ResourceInstallation.resource_id).where(
                    ResourceInstallation.user_id == user_id
                )
            )
        ).all()
        installed_ids = set(rows)

    responses = []
    for r in items:
        try:
            resp = resource_to_response(r)
        except ValueError as exc:
            # Orphan row whose handler module was never registered (e.g. a
            # WIP subtype that didn't ship). Skip with a warning so the rest
            # of the list still loads — historically a single bad row took
            # down the whole endpoint with 500.
            logger.warning(
                "Skipping resource id=%s type=%s subtype=%s driver=%s: %s",
                r.id, r.type, r.subtype, r.driver, exc,
            )
            continue
        if user_id is not None:
            resp["is_owner"] = r.owner_user_id == user_id
            resp["is_installed"] = r.id in installed_ids
        responses.append(resp)
    return ResourceListResponse(items=responses, total=len(responses))


@router.get("/resources/{resource_id}", response_model=ResourceDetailResponse)
async def get_resource_endpoint(
    resource_id: int,
    session=Depends(get_session),
    user_id: str | None = Depends(optional_user_id),
):
    try:
        resource = await get_resource(resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    resp = resource_to_response(resource)

    # Load tools and health logs (empty lists for types that don't have them)
    tools = (
        await session.exec(
            select(DiscoveredTool)
            .where(DiscoveredTool.resource_id == resource_id)
            .order_by(DiscoveredTool.tool_key)
        )
    ).all()
    logs = (
        await session.exec(
            select(ResourceHealthLog)
            .where(ResourceHealthLog.resource_id == resource_id)
            .order_by(ResourceHealthLog.id.desc())
            .limit(20)
        )
    ).all()

    resp["tools"] = [tool_to_response(t) for t in tools]
    resp["health_check_logs"] = [health_log_to_response(log) for log in logs]
    if user_id is not None:
        resp["is_owner"] = resource.owner_user_id == user_id
        installed = await session.get(ResourceInstallation, (user_id, resource_id))
        resp["is_installed"] = installed is not None
    return resp


@router.put("/resources/{resource_id}", response_model=ResourceResponse, dependencies=[Depends(_require_write_access)])
async def update_resource_endpoint(
    resource_id: int,
    request: UpdateResourceRequest,
    session=Depends(get_session),
):
    try:
        resource = await update_resource(
            resource_id,
            name=request.name,
            description=request.description,
            tags=request.tags,
            config=request.config,
            extra=request.extra,
            session=session,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return resource_to_response(resource)


@router.delete("/resources/{resource_id}", status_code=204)
async def delete_resource_endpoint(
    resource_id: int,
    session=Depends(get_session),
    user_id: str | None = Depends(require_write_access),
):
    resource = await session.get(Resource, resource_id)
    if resource is None:
        raise HTTPException(status_code=404, detail=f"Resource not found: {resource_id}")
    if (
        resource.owner_user_id is not None
        and resource.owner_user_id != user_id
    ):
        raise HTTPException(status_code=403, detail="Resource belongs to another user")
    try:
        await delete_resource(resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Actions (unified — handler declares what it supports)
# ---------------------------------------------------------------------------

@router.post("/resources/{resource_id}/actions/{action}", response_model=ActionResultResponse, dependencies=[Depends(_require_write_access)])
async def execute_action_endpoint(
    resource_id: int,
    action: str,
    body: ActionRequest | None = None,
    session=Depends(get_session),
):
    params = body.params if body else {}
    try:
        result = await execute_action(resource_id, action, params, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ActionResultResponse(
        success=result.success,
        message=result.message,
        data=result.data,
        latency_ms=result.latency_ms,
    )


# ---------------------------------------------------------------------------
# Templates
# ---------------------------------------------------------------------------

@router.get("/templates", response_model=dict[str, TemplateResponse])
async def list_templates():
    """List all registered handler templates."""
    result: dict[str, Any] = {}
    for h in list_handlers():
        key = f"{h.type_key}:{h.subtype}"
        if h.driver:
            key += f":{h.driver}"
        result[key] = TemplateResponse(
            type=h.type_key,
            subtype=h.subtype,
            driver=h.driver,
            display_name=h.display_name,
            description=h.description,
            official_skill_id=h.official_skill_id,
            capabilities=[a.key for a in h.list_actions()],
            actions=[{"key": a.key, "label": a.label, "group": a.group, "description": a.description, "params_schema": a.params_schema, "dangerous": a.dangerous} for a in h.list_actions()],
            fields=[asdict(f) for f in h.config_fields()],
            defaults=h.config_defaults(),
        )
    return result


@router.get("/templates/{type_key}/{subtype}")
async def get_template(type_key: str, subtype: str, driver: str | None = None):
    """Get a specific handler template."""
    try:
        h = get_handler(type_key, subtype, driver)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return TemplateResponse(
        type=h.type_key,
        subtype=h.subtype,
        driver=h.driver,
        display_name=h.display_name,
        description=h.description,
        official_skill_id=h.official_skill_id,
        capabilities=[a.key for a in h.list_actions()],
            actions=[{"key": a.key, "label": a.label, "group": a.group, "description": a.description, "params_schema": a.params_schema, "dangerous": a.dangerous} for a in h.list_actions()],
        fields=[asdict(f) for f in h.config_fields()],
        defaults=h.config_defaults(),
    )

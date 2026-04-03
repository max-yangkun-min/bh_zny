"""Unified resource router – single entry point for all resource types."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, UploadFile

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
from ..resource_models import DiscoveredTool, ResourceHealthLog
from .skills import _require_api_key

from sqlmodel import select

router = APIRouter(tags=["resources"])


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------

@router.post("/resources", response_model=ResourceResponse, dependencies=[Depends(_require_api_key)])
async def create_resource_endpoint(request: CreateResourceRequest, session=Depends(get_session)):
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
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return resource_to_response(resource)


@router.get("/resources", response_model=ResourceListResponse)
async def list_resources_endpoint(
    type: str | None = None,
    subtype: str | None = None,
    limit: int = 200,
    offset: int = 0,
    session=Depends(get_session),
):
    items = await list_resources(session, type_filter=type, subtype_filter=subtype, limit=limit, offset=offset)
    responses = [resource_to_response(r) for r in items]
    return ResourceListResponse(items=responses, total=len(responses))


@router.get("/resources/{resource_id}", response_model=ResourceDetailResponse)
async def get_resource_endpoint(resource_id: int, session=Depends(get_session)):
    try:
        resource = await get_resource(resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    resp = resource_to_response(resource)

    # Load tools and health logs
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
    return resp


@router.put("/resources/{resource_id}", response_model=ResourceResponse, dependencies=[Depends(_require_api_key)])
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


@router.delete("/resources/{resource_id}", status_code=204, dependencies=[Depends(_require_api_key)])
async def delete_resource_endpoint(resource_id: int, session=Depends(get_session)):
    try:
        await delete_resource(resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

@router.post("/resources/{resource_id}/actions/{action}", response_model=ActionResultResponse, dependencies=[Depends(_require_api_key)])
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
# Tool-specific sub-resources
# ---------------------------------------------------------------------------

@router.get("/resources/{resource_id}/tools")
async def list_resource_tools(resource_id: int, session=Depends(get_session)):
    try:
        await get_resource(resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    tools = (
        await session.exec(
            select(DiscoveredTool)
            .where(DiscoveredTool.resource_id == resource_id)
            .order_by(DiscoveredTool.tool_key)
        )
    ).all()
    return [tool_to_response(t) for t in tools]


@router.get("/resources/{resource_id}/health-logs")
async def list_health_logs(resource_id: int, session=Depends(get_session)):
    try:
        await get_resource(resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    logs = (
        await session.exec(
            select(ResourceHealthLog)
            .where(ResourceHealthLog.resource_id == resource_id)
            .order_by(ResourceHealthLog.id.desc())
            .limit(50)
        )
    ).all()
    return [health_log_to_response(log) for log in logs]


@router.post(
    "/resources/{resource_id}/upload-openapi",
    dependencies=[Depends(_require_api_key)],
)
async def upload_openapi_spec(resource_id: int, file: UploadFile, session=Depends(get_session)):
    """Upload an OpenAPI spec file for an HTTP tool provider."""
    from ..resource_service import upload_openapi_spec as _upload

    try:
        resource = await get_resource(resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if resource.type != "tool" or resource.subtype != "http":
        raise HTTPException(status_code=400, detail="OpenAPI upload only for http tool providers")

    content = (await file.read()).decode("utf-8")
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large (max 10MB)")

    try:
        resource = await _upload(resource_id, content, session)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return resource_to_response(resource)


@router.get("/resources/{resource_id}/openapi-spec")
async def get_openapi_spec(resource_id: int, session=Depends(get_session)):
    """Serve cached OpenAPI spec for an HTTP tool provider."""
    try:
        resource = await get_resource(resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if resource.type != "tool" or resource.subtype != "http":
        raise HTTPException(status_code=400, detail="OpenAPI spec only for http tool providers")

    import json
    extra = json.loads(resource.extra_json or "{}")
    cache = extra.get("openapi_spec_cache")
    if not cache:
        raise HTTPException(status_code=404, detail="No cached OpenAPI spec")

    from fastapi.responses import Response
    content_type = "application/json" if cache.strip().startswith("{") else "text/yaml"
    return Response(content=cache, media_type=content_type)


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
            capabilities=[c.value for c in h.capabilities],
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
        capabilities=[c.value for c in h.capabilities],
        fields=[asdict(f) for f in h.config_fields()],
        defaults=h.config_defaults(),
    )

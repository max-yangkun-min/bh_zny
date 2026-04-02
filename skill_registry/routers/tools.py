from __future__ import annotations

from collections import Counter
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlmodel import select

from ..database import get_session
from ..resource_schemas import ResourceItemResponse, ResourceListResponse
from ..tool_models import HealthCheckLog, Tool, ToolProvider
from ..tool_registry import (
    delete_provider,
    get_provider_with_tools,
    list_providers,
    refresh_provider,
    register_provider,
    update_openapi_provider_from_spec,
    update_provider,
)
from ..tool_schemas import (
    HealthCheckLogResponse,
    ProviderDetailResponse,
    RegisterProviderRequest,
    ToolResponse,
    UpdateProviderRequest,
)
from ..utils import _mask_secret_value, _safe_parse
from .skills import _require_api_key

router = APIRouter(prefix="/tools", tags=["tools"])


def _provider_to_item(provider: ToolProvider, tool_count: int = 0, base_url: str = "") -> ResourceItemResponse:
    config = _safe_parse(provider.config_json)
    secrets = _safe_parse(provider.secrets_json)
    masked = _mask_secret_value(secrets)
    if isinstance(masked, dict):
        config.update(masked)

    # For http providers, rewrite openapi_url to self-hosted path
    if provider.provider_type == "http" and provider.openapi_spec_cache and provider.id:
        config["openapi_url"] = f"{base_url}/tools/providers/{provider.id}/openapi-spec"

    # Add tool-specific metadata into config
    config["url"] = provider.normalized_url
    config["health_status"] = provider.health_status
    if provider.health_message:
        config["health_message"] = provider.health_message
    config["tool_count"] = tool_count
    if provider.last_checked_at:
        config["last_checked_at"] = provider.last_checked_at

    tags = [t.strip() for t in provider.tags.split(",") if t.strip()] if provider.tags else []

    return ResourceItemResponse(
        id=provider.id,  # type: ignore[arg-type]
        type="tool",
        name=provider.name,
        description=provider.description,
        tags=tags,
        subtype=provider.provider_type,
        driver=None,
        config=config,
        created_at=provider.created_at,
        updated_at=provider.updated_at,
    )


@router.post("/providers", response_model=ResourceItemResponse, dependencies=[Depends(_require_api_key)])
async def register_tool_provider(
    request: RegisterProviderRequest,
    req: Request,
    session=Depends(get_session),
):
    try:
        provider = await register_provider(request, session)
        _, tools = await get_provider_with_tools(provider.id, session)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _provider_to_item(provider, tool_count=len(tools), base_url=str(req.base_url).rstrip("/"))


@router.get("/providers", response_model=ResourceListResponse)
async def list_tool_providers(req: Request, session=Depends(get_session)):
    providers = await list_providers(session)
    tool_counts = Counter(
        (
            await session.exec(select(Tool.provider_id).where(Tool.provider_id.is_not(None)))
        ).all()
    )
    base_url = str(req.base_url).rstrip("/")
    # Filter out unhealthy providers
    items = [
        _provider_to_item(p, tool_count=tool_counts.get(p.id or -1, 0), base_url=base_url)
        for p in providers
        if p.health_status != "unhealthy"
    ]
    return ResourceListResponse(items=items, total=len(items))


@router.get("/providers/{provider_id}", response_model=ProviderDetailResponse)
async def get_tool_provider(provider_id: int, req: Request, session=Depends(get_session)):
    try:
        provider, tools = await get_provider_with_tools(provider_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    logs = (
        await session.exec(
            select(HealthCheckLog)
            .where(HealthCheckLog.provider_id == provider_id)
            .order_by(HealthCheckLog.id.desc())
        )
    ).all()

    base_url = str(req.base_url).rstrip("/")
    item = _provider_to_item(provider, tool_count=len(tools), base_url=base_url)
    return ProviderDetailResponse(
        **item.model_dump(),
        tools=[ToolResponse.model_validate(tool) for tool in tools],
        health_check_logs=[HealthCheckLogResponse.model_validate(log) for log in logs],
    )


@router.put("/providers/{provider_id}", response_model=ResourceItemResponse, dependencies=[Depends(_require_api_key)])
async def update_tool_provider(
    provider_id: int,
    request: UpdateProviderRequest,
    req: Request,
    session=Depends(get_session),
):
    try:
        provider = await update_provider(provider_id, request, session)
        _, tools = await get_provider_with_tools(provider_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _provider_to_item(provider, tool_count=len(tools), base_url=str(req.base_url).rstrip("/"))


@router.delete("/providers/{provider_id}", status_code=204, dependencies=[Depends(_require_api_key)])
async def delete_tool_provider(provider_id: int, session=Depends(get_session)):
    try:
        await delete_provider(provider_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/providers/{provider_id}/refresh",
    response_model=ResourceItemResponse,
    dependencies=[Depends(_require_api_key)],
)
async def refresh_tool_provider(provider_id: int, req: Request, session=Depends(get_session)):
    try:
        provider = await refresh_provider(provider_id, session)
        _, tools = await get_provider_with_tools(provider_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _provider_to_item(provider, tool_count=len(tools), base_url=str(req.base_url).rstrip("/"))


@router.get("/providers/{provider_id}/openapi-spec")
async def get_openapi_spec(provider_id: int, session=Depends(get_session)):
    """Serve the cached OpenAPI spec for an HTTP provider."""
    provider = await session.get(ToolProvider, provider_id)
    if provider is None:
        raise HTTPException(status_code=404, detail="Provider not found")
    if not provider.openapi_spec_cache:
        raise HTTPException(status_code=404, detail="No cached OpenAPI spec")
    content_type = "application/json"
    try:
        json.loads(provider.openapi_spec_cache)
    except (json.JSONDecodeError, ValueError):
        content_type = "text/yaml"
    return Response(content=provider.openapi_spec_cache, media_type=content_type)


@router.post(
    "/providers/{provider_id}/upload-openapi",
    response_model=ProviderDetailResponse,
    dependencies=[Depends(_require_api_key)],
)
async def upload_openapi_spec(
    provider_id: int,
    file: UploadFile,
    req: Request,
    session=Depends(get_session),
):
    max_size = 10 * 1024 * 1024  # 10 MB
    try:
        content_bytes = await file.read(max_size + 1)
        if len(content_bytes) > max_size:
            raise HTTPException(status_code=413, detail=f"OpenAPI file too large (max {max_size // (1024*1024)} MB)")
        content = content_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="OpenAPI file must be UTF-8 encoded") from exc

    try:
        provider = await update_openapi_provider_from_spec(provider_id, content, session)
        _, tools = await get_provider_with_tools(provider_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid OpenAPI file: {exc}") from exc
    except Exception as exc:
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    logs = (
        await session.exec(
            select(HealthCheckLog)
            .where(HealthCheckLog.provider_id == provider_id)
            .order_by(HealthCheckLog.id.desc())
        )
    ).all()

    base_url = str(req.base_url).rstrip("/")
    item = _provider_to_item(provider, tool_count=len(tools), base_url=base_url)
    return ProviderDetailResponse(
        **item.model_dump(),
        tools=[ToolResponse.model_validate(tool) for tool in tools],
        health_check_logs=[HealthCheckLogResponse.model_validate(log) for log in logs],
    )

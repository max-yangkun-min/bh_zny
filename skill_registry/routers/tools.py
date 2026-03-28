from __future__ import annotations

from collections import Counter
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, UploadFile
from sqlmodel import select

from ..database import get_session
from ..tool_models import HealthCheckLog, Tool, ToolProvider
from ..tool_registry import (
    delete_provider,
    get_provider_with_tools,
    list_providers,
    refresh_provider,
    register_provider,
    update_openapi_provider_from_spec,
)
from ..tool_schemas import (
    HealthCheckLogResponse,
    ProviderDetailResponse,
    ProviderListResponse,
    ProviderResponse,
    RegisterProviderRequest,
    ToolResponse,
)
from .skills import _require_api_key

router = APIRouter(prefix="/tools", tags=["tools"])


@router.post("/providers", response_model=ProviderResponse, dependencies=[Depends(_require_api_key)])
async def register_tool_provider(
    request: RegisterProviderRequest,
    session=Depends(get_session),
):
    try:
        provider = await register_provider(request, session)
        _, tools = await get_provider_with_tools(provider.id, session)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _provider_response(provider, tool_count=len(tools))


@router.get("/providers", response_model=ProviderListResponse)
async def list_tool_providers(session=Depends(get_session)):
    providers = await list_providers(session)
    tool_counts = Counter(
        (
            await session.exec(select(Tool.provider_id).where(Tool.provider_id.is_not(None)))
        ).all()
    )
    return ProviderListResponse(
        providers=[
            _provider_response(provider, tool_count=tool_counts.get(provider.id or -1, 0))
            for provider in providers
        ],
        total=len(providers),
    )


@router.get("/providers/{provider_id}", response_model=ProviderDetailResponse)
async def get_tool_provider(provider_id: int, session=Depends(get_session)):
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
    return _provider_detail_response(provider, tools, list(logs))


@router.delete("/providers/{provider_id}", status_code=204, dependencies=[Depends(_require_api_key)])
async def delete_tool_provider(provider_id: int, session=Depends(get_session)):
    try:
        await delete_provider(provider_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post(
    "/providers/{provider_id}/refresh",
    response_model=ProviderResponse,
    dependencies=[Depends(_require_api_key)],
)
async def refresh_tool_provider(provider_id: int, session=Depends(get_session)):
    try:
        provider = await refresh_provider(provider_id, session)
        _, tools = await get_provider_with_tools(provider_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _provider_response(provider, tool_count=len(tools))


@router.post(
    "/providers/{provider_id}/upload-openapi",
    response_model=ProviderDetailResponse,
    dependencies=[Depends(_require_api_key)],
)
async def upload_openapi_spec(
    provider_id: int,
    file: UploadFile,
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
    return _provider_detail_response(provider, tools, list(logs))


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


def _provider_response(provider: ToolProvider, tool_count: int = 0) -> ProviderResponse:
    payload = ProviderResponse.model_validate(provider).model_dump()
    payload["secrets_json"] = mask_secrets(provider.secrets_json)
    payload["tool_count"] = tool_count
    return ProviderResponse.model_validate(payload)


def _provider_detail_response(
    provider: ToolProvider,
    tools,
    logs,
) -> ProviderDetailResponse:
    payload = _provider_response(provider, tool_count=len(tools)).model_dump()
    payload["tools"] = [ToolResponse.model_validate(tool) for tool in tools]
    payload["health_check_logs"] = [HealthCheckLogResponse.model_validate(log) for log in logs]
    return ProviderDetailResponse.model_validate(payload)

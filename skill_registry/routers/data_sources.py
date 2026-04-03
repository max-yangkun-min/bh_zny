from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException

from ..database import get_session
from ..resource_models import DataSource
from ..resource_registry import create_resource, delete_resource, get_resource, list_resources, update_resource
from ..resource_schemas import CreateResourceRequest, ResourceItemResponse, ResourceListResponse, UpdateResourceRequest
from ..resource_templates import get_template
from ..utils import resource_to_response
from .skills import _require_api_key

router = APIRouter(prefix="/data-sources", tags=["data-sources"])


@router.post("", response_model=ResourceItemResponse, dependencies=[Depends(_require_api_key)])
async def create_data_source(request: CreateResourceRequest, session=Depends(get_session)):
    try:
        ds = await create_resource(DataSource, request, session, valid_subtypes=["db", "email", "file", "mq"], validate_driver=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return resource_to_response(ds)


@router.get("", response_model=ResourceListResponse)
async def list_data_sources(session=Depends(get_session)):
    items = await list_resources(DataSource, session)
    responses = [resource_to_response(ds) for ds in items]
    return ResourceListResponse(items=responses, total=len(responses))


@router.get("/templates/{subtype}/{driver}")
async def get_data_source_template(subtype: str, driver: str):
    tpl = get_template(subtype, driver)
    if tpl is None:
        raise HTTPException(status_code=404, detail=f"No template for {subtype}/{driver}")
    return tpl


@router.get("/{resource_id}", response_model=ResourceItemResponse)
async def get_data_source(resource_id: int, session=Depends(get_session)):
    try:
        ds = await get_resource(DataSource, resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return resource_to_response(ds)


@router.put("/{resource_id}", response_model=ResourceItemResponse, dependencies=[Depends(_require_api_key)])
async def update_data_source(resource_id: int, request: UpdateResourceRequest, session=Depends(get_session)):
    try:
        ds = await update_resource(DataSource, resource_id, request, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return resource_to_response(ds)


@router.delete("/{resource_id}", status_code=204, dependencies=[Depends(_require_api_key)])
async def delete_data_source(resource_id: int, session=Depends(get_session)):
    try:
        await delete_resource(DataSource, resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{resource_id}/test", dependencies=[Depends(_require_api_key)])
async def test_data_source_connection(resource_id: int, session=Depends(get_session)):
    """测试数据源连接。"""
    from ..connection_tester import test_connection

    try:
        ds = await get_resource(DataSource, resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    # Merge config and secrets for testing
    config = json.loads(ds.config_json) if ds.config_json else {}
    secrets = json.loads(ds.secrets_json) if ds.secrets_json else {}
    config.update(secrets)

    result = await test_connection(ds.driver, config)

    # Update status in DB
    from ..tool_models import utcnow_iso
    ds.status = "connected" if result["success"] else "failed"
    ds.status_message = result["message"]
    ds.last_tested_at = utcnow_iso()
    ds.updated_at = utcnow_iso()
    session.add(ds)
    await session.commit()
    await session.refresh(ds)

    return result

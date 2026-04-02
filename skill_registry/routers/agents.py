from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..database import get_session
from ..resource_models import Agent
from ..resource_registry import create_resource, delete_resource, get_resource, list_resources, update_resource
from ..resource_schemas import CreateResourceRequest, ResourceItemResponse, ResourceListResponse, UpdateResourceRequest
from ..utils import resource_to_response
from .skills import _require_api_key

router = APIRouter(prefix="/agents", tags=["agents"])


@router.post("", response_model=ResourceItemResponse, dependencies=[Depends(_require_api_key)])
async def create_agent(request: CreateResourceRequest, session=Depends(get_session)):
    try:
        agent = await create_resource(Agent, request, session, valid_subtypes=["mcp", "http"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return resource_to_response(agent)


@router.get("", response_model=ResourceListResponse)
async def list_agents(session=Depends(get_session)):
    items = await list_resources(Agent, session)
    responses = [resource_to_response(a) for a in items]
    return ResourceListResponse(items=responses, total=len(responses))


@router.get("/{resource_id}", response_model=ResourceItemResponse)
async def get_agent(resource_id: int, session=Depends(get_session)):
    try:
        agent = await get_resource(Agent, resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return resource_to_response(agent)


@router.put("/{resource_id}", response_model=ResourceItemResponse, dependencies=[Depends(_require_api_key)])
async def update_agent(resource_id: int, request: UpdateResourceRequest, session=Depends(get_session)):
    try:
        agent = await update_resource(Agent, resource_id, request, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return resource_to_response(agent)


@router.delete("/{resource_id}", status_code=204, dependencies=[Depends(_require_api_key)])
async def delete_agent(resource_id: int, session=Depends(get_session)):
    try:
        await delete_resource(Agent, resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

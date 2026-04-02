from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..database import get_session
from ..resource_models import KnowledgeBase
from ..resource_registry import create_resource, delete_resource, get_resource, list_resources, update_resource
from ..resource_schemas import CreateResourceRequest, ResourceItemResponse, ResourceListResponse, UpdateResourceRequest
from ..utils import resource_to_response
from .skills import _require_api_key

router = APIRouter(prefix="/knowledge-bases", tags=["knowledge-bases"])


@router.post("", response_model=ResourceItemResponse, dependencies=[Depends(_require_api_key)])
async def create_knowledge_base(request: CreateResourceRequest, session=Depends(get_session)):
    try:
        kb = await create_resource(KnowledgeBase, request, session, valid_subtypes=["dify"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return resource_to_response(kb)


@router.get("", response_model=ResourceListResponse)
async def list_knowledge_bases(session=Depends(get_session)):
    items = await list_resources(KnowledgeBase, session)
    responses = [resource_to_response(kb) for kb in items]
    return ResourceListResponse(items=responses, total=len(responses))


@router.get("/{resource_id}", response_model=ResourceItemResponse)
async def get_knowledge_base(resource_id: int, session=Depends(get_session)):
    try:
        kb = await get_resource(KnowledgeBase, resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return resource_to_response(kb)


@router.put("/{resource_id}", response_model=ResourceItemResponse, dependencies=[Depends(_require_api_key)])
async def update_knowledge_base(resource_id: int, request: UpdateResourceRequest, session=Depends(get_session)):
    try:
        kb = await update_resource(KnowledgeBase, resource_id, request, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return resource_to_response(kb)


@router.delete("/{resource_id}", status_code=204, dependencies=[Depends(_require_api_key)])
async def delete_knowledge_base(resource_id: int, session=Depends(get_session)):
    try:
        await delete_resource(KnowledgeBase, resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

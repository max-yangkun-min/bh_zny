from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException

from ..database import get_session
from ..scenario_models import Scenario
from ..scenario_registry import create_scenario, delete_scenario, get_scenario, list_scenarios, update_scenario
from ..scenario_schemas import (
    CreateScenarioRequest,
    ScenarioListResponse,
    ScenarioResponse,
    UpdateScenarioRequest,
)
from .skills import _require_api_key

router = APIRouter(prefix="/scenarios", tags=["scenarios"])


def _to_response(s: Scenario) -> ScenarioResponse:
    return ScenarioResponse(
        id=s.id,  # type: ignore[arg-type]
        name=s.name,
        description=s.description,
        examples=json.loads(s.examples_json),
        skills=json.loads(s.skills_json),
        image=s.image,
        created_at=s.created_at,
        updated_at=s.updated_at,
    )


@router.post("", response_model=ScenarioResponse, dependencies=[Depends(_require_api_key)])
async def create(request: CreateScenarioRequest, session=Depends(get_session)):
    try:
        scenario = await create_scenario(request, session)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _to_response(scenario)


@router.get("", response_model=ScenarioListResponse)
async def list_all(session=Depends(get_session)):
    items = await list_scenarios(session)
    return ScenarioListResponse(items=[_to_response(s) for s in items], total=len(items))


@router.get("/{scenario_id}", response_model=ScenarioResponse)
async def get_one(scenario_id: int, session=Depends(get_session)):
    try:
        scenario = await get_scenario(scenario_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _to_response(scenario)


@router.put("/{scenario_id}", response_model=ScenarioResponse, dependencies=[Depends(_require_api_key)])
async def update(scenario_id: int, request: UpdateScenarioRequest, session=Depends(get_session)):
    try:
        scenario = await update_scenario(scenario_id, request, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _to_response(scenario)


@router.delete("/{scenario_id}", status_code=204, dependencies=[Depends(_require_api_key)])
async def delete(scenario_id: int, session=Depends(get_session)):
    try:
        await delete_scenario(scenario_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

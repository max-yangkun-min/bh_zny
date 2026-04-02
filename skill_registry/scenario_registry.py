from __future__ import annotations

import json
import logging

from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from .scenario_models import Scenario
from .scenario_schemas import CreateScenarioRequest, UpdateScenarioRequest
from .tool_models import utcnow_iso

logger = logging.getLogger(__name__)


async def create_scenario(request: CreateScenarioRequest, session) -> Scenario:
    scenario = Scenario(
        name=request.name,
        description=request.description,
        examples_json=json.dumps(request.examples),
        skills_json=json.dumps(request.skills),
        image=request.image,
    )
    session.add(scenario)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ValueError(f"Scenario with name '{request.name}' already exists") from exc
    await session.refresh(scenario)
    return scenario


async def list_scenarios(session) -> list[Scenario]:
    results = (await session.exec(select(Scenario).order_by(Scenario.id))).all()
    return list(results)


async def get_scenario(scenario_id: int, session) -> Scenario:
    scenario = await session.get(Scenario, scenario_id)
    if scenario is None:
        raise LookupError(f"Scenario not found: {scenario_id}")
    return scenario


async def update_scenario(
    scenario_id: int,
    request: UpdateScenarioRequest,
    session,
) -> Scenario:
    scenario = await get_scenario(scenario_id, session)

    if request.name is not None:
        scenario.name = request.name
    if request.description is not None:
        scenario.description = request.description
    if request.examples is not None:
        scenario.examples_json = json.dumps(request.examples)
    if request.skills is not None:
        scenario.skills_json = json.dumps(request.skills)
    if request.image is not None:
        scenario.image = request.image

    scenario.updated_at = utcnow_iso()
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ValueError(f"Scenario with this name already exists") from exc
    await session.refresh(scenario)
    return scenario


async def delete_scenario(scenario_id: int, session) -> None:
    scenario = await get_scenario(scenario_id, session)
    await session.delete(scenario)
    await session.commit()

from __future__ import annotations

import json
import logging
from typing import Any, TypeVar

from sqlalchemy.exc import IntegrityError
from sqlmodel import SQLModel, select

from .resource_schemas import CreateResourceRequest, UpdateResourceRequest
from .resource_templates import SECRET_KEYS, VALID_DRIVERS
from .tool_models import utcnow_iso

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=SQLModel)


def _split_secrets(config: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    clean: dict[str, Any] = {}
    secrets: dict[str, str] = {}
    for key, value in config.items():
        if key in SECRET_KEYS:
            secrets[key] = str(value) if value is not None else ""
        else:
            clean[key] = value
    return clean, secrets


async def create_resource(
    model_cls: type[T],
    request: CreateResourceRequest,
    session,
    *,
    valid_subtypes: list[str] | None = None,
    validate_driver: bool = False,
) -> T:
    if valid_subtypes and request.subtype not in valid_subtypes:
        raise ValueError(f"Invalid subtype '{request.subtype}'. Valid: {valid_subtypes}")

    if validate_driver:
        valid = VALID_DRIVERS.get(request.subtype)
        if valid is None:
            raise ValueError(f"Unknown subtype: {request.subtype}")
        if request.driver not in valid:
            raise ValueError(f"Invalid driver '{request.driver}' for subtype '{request.subtype}'. Valid: {valid}")

    config, secrets = _split_secrets(request.config)
    resource = model_cls(
        name=request.name,
        description=request.description,
        tags=",".join(request.tags),
        subtype=request.subtype,
        driver=request.driver,
        config_json=json.dumps(config),
        secrets_json=json.dumps(secrets),
    )
    session.add(resource)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ValueError(f"Resource with subtype '{request.subtype}' and name '{request.name}' already exists") from exc
    await session.refresh(resource)
    return resource


async def list_resources(model_cls: type[T], session) -> list[T]:
    results = (await session.exec(select(model_cls).order_by(model_cls.id))).all()  # type: ignore[attr-defined]
    return list(results)


async def get_resource(model_cls: type[T], resource_id: int, session) -> T:
    resource = await session.get(model_cls, resource_id)
    if resource is None:
        raise LookupError(f"{model_cls.__name__} not found: {resource_id}")
    return resource


async def update_resource(
    model_cls: type[T],
    resource_id: int,
    request: UpdateResourceRequest,
    session,
) -> T:
    resource = await get_resource(model_cls, resource_id, session)

    if request.name is not None:
        resource.name = request.name  # type: ignore[attr-defined]
    if request.description is not None:
        resource.description = request.description  # type: ignore[attr-defined]
    if request.tags is not None:
        resource.tags = ",".join(request.tags)  # type: ignore[attr-defined]
    if request.config is not None:
        config, new_secrets = _split_secrets(request.config)
        resource.config_json = json.dumps(config)  # type: ignore[attr-defined]
        # Preserve existing secrets: only overwrite if the new value is not masked
        existing_secrets = json.loads(resource.secrets_json or "{}")  # type: ignore[attr-defined]
        for key, value in new_secrets.items():
            if "****" not in value:
                existing_secrets[key] = value
        resource.secrets_json = json.dumps(existing_secrets)  # type: ignore[attr-defined]

    resource.updated_at = utcnow_iso()  # type: ignore[attr-defined]
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ValueError(f"Resource with this subtype and name already exists") from exc
    await session.refresh(resource)
    return resource


async def delete_resource(model_cls: type[T], resource_id: int, session) -> None:
    resource = await get_resource(model_cls, resource_id, session)
    await session.delete(resource)
    await session.commit()

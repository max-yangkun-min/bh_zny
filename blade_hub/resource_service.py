"""Resource service – plain CRUD over the unified ``resources`` table."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import select

from .resource_a2a import prepare_config as prepare_a2a_config
from .resource_models import Resource
from .secret_keys import merge_secrets, split_secrets
from .tool_endpoints import prepare_tool_config

logger = logging.getLogger(__name__)


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


_PLACEHOLDER_RE = re.compile(r"^\*{3,}$")


def _looks_like_mask_placeholder(value: str) -> bool:
    """识别 mask 占位——value **整体**是 3+ 连续星号（且仅此）。

    用于 update：客户端把 GET 响应里的占位值（如 `***` / `****`）原样
    回灌时，server 把它当成"用户未改这个 secret"沿用旧值，而不是把 `***`
    当新明文存进去。

    用 fullmatch 而不是 search——之前是 contains 3+ 星号，会把合法的
    password 比如 `abc***def` 误判为占位，导致用户没法保存含星号的真
    secret（codex P2）。现在严格要求"全是星号"才算占位。
    """
    return bool(_PLACEHOLDER_RE.fullmatch(value))


def _safe_json_loads(value: str | None) -> dict[str, Any]:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        return {}


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------

async def create_resource(
    request_type: str,
    request_subtype: str,
    request_driver: str | None,
    request_name: str,
    request_description: str,
    request_tags: list[str],
    request_config: dict[str, Any],
    session,
    *,
    owner_user_id: str | None = None,
) -> Resource:
    if request_type == "tool":
        # 接口集/流式工具：表单编译成派生字段（openapi_spec / agent_usage），失败抛 ValueError
        request_config = prepare_tool_config(
            request_subtype, request_config, name=request_name, description=request_description
        )
    elif (request_type, request_subtype) == ("agent", "a2a"):
        request_config = prepare_a2a_config(request_config)
    config, secrets = split_secrets(request_config)

    resource = Resource(
        type=request_type,
        subtype=request_subtype,
        driver=request_driver or "",
        name=request_name,
        description=request_description,
        tags=",".join(request_tags),
        config_json=json.dumps(config),
        secrets_json=json.dumps(secrets),
        owner_user_id=owner_user_id,
    )
    session.add(resource)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ValueError(
            f"Resource with type={request_type!r} subtype={request_subtype!r} "
            f"name={request_name!r} already exists"
        ) from exc
    await session.refresh(resource)
    return resource


def _apply_resource_filters(stmt, type_filter, subtype_filter, owner_user_id, include_public):
    """Shared WHERE clause for list / count."""
    from sqlalchemy import or_

    if type_filter:
        stmt = stmt.where(Resource.type == type_filter)
    if subtype_filter:
        stmt = stmt.where(Resource.subtype == subtype_filter)
    if owner_user_id is not None and include_public:
        stmt = stmt.where(
            or_(Resource.owner_user_id == owner_user_id, Resource.owner_user_id.is_(None))
        )
    elif owner_user_id is not None:
        stmt = stmt.where(Resource.owner_user_id == owner_user_id)
    elif include_public:
        stmt = stmt.where(Resource.owner_user_id.is_(None))
    return stmt


async def list_resources(
    session,
    *,
    type_filter: str | None = None,
    subtype_filter: str | None = None,
    owner_user_id: str | None = None,
    include_public: bool = False,
    limit: int = 200,
    offset: int = 0,
) -> list[Resource]:
    """List resources with ownership-scoped filtering.

    - owner_user_id 非 None + include_public=True → owner == user OR owner IS NULL
    - owner_user_id 非 None + include_public=False → owner == user only
    - owner_user_id 为 None + include_public=True → 只看 public（owner IS NULL）
    - 都为 None/False → 不加 owner 过滤（admin/internal 用）
    """
    stmt = _apply_resource_filters(
        select(Resource).order_by(Resource.id),
        type_filter, subtype_filter, owner_user_id, include_public,
    )
    stmt = stmt.offset(offset).limit(limit)
    results = (await session.exec(stmt)).all()
    return list(results)


async def count_resources(
    session,
    *,
    type_filter: str | None = None,
    subtype_filter: str | None = None,
    owner_user_id: str | None = None,
    include_public: bool = False,
) -> int:
    """匹配总数（不应用 limit / offset）——给分页 UI 用。"""
    from sqlalchemy import func

    stmt = _apply_resource_filters(
        select(func.count(Resource.id)),
        type_filter, subtype_filter, owner_user_id, include_public,
    )
    result = await session.exec(stmt)
    return int(result.one())


async def get_resource(resource_id: int, session) -> Resource:
    resource = await session.get(Resource, resource_id)
    if resource is None:
        raise LookupError(f"Resource not found: {resource_id}")
    return resource


async def update_resource(
    resource_id: int,
    *,
    name: str | None = None,
    description: str | None = None,
    tags: list[str] | None = None,
    config: dict[str, Any] | None = None,
    session,
) -> Resource:
    resource = await get_resource(resource_id, session)

    if name is not None:
        resource.name = name
    if description is not None:
        resource.description = description
    if tags is not None:
        resource.tags = ",".join(tags)

    if config is None and resource.type == "tool" and (name is not None or description is not None):
        # 只改名/描述也要刷新派生字段（openapi_spec 标题 / agent_usage 标题）。
        # 用解密后的完整 config 重新生成再拆分，避免 headers 里的 secret 键丢失。
        config = merge_secrets(
            _safe_json_loads(resource.config_json), _safe_json_loads(resource.secrets_json)
        )

    if config is not None:
        is_a2a = (resource.type, resource.subtype) == ("agent", "a2a")
        if resource.type == "tool":
            config = prepare_tool_config(
                resource.subtype, config, name=resource.name, description=resource.description
            )
        elif is_a2a:
            config = prepare_a2a_config(config)
        new_config, new_secrets = split_secrets(config)
        # PUT 语义：submitted config 是新的完整副本，新 secrets 整体替换旧的。
        # 但前端「masked 显示」惯例需保留：value 含 **** 表示用户没改这字段，
        # 沿用旧值；value 是新明文则覆盖；旧 secret key 不在新 secrets 里则删除
        # （这样用户可以主动清掉一个 secret 字段）。
        existing_secrets = _safe_json_loads(resource.secrets_json)
        rebuilt_secrets: dict[str, str] = {}
        for key, value in new_secrets.items():
            if _looks_like_mask_placeholder(value):
                if key in existing_secrets:
                    rebuilt_secrets[key] = existing_secrets[key]
                # else: 占位符但无旧值 = 用户清空，跳过（不存任何值）
            else:
                rebuilt_secrets[key] = value
        if is_a2a and (new_config != _safe_json_loads(resource.config_json) or rebuilt_secrets != existing_secrets):
            for field in ("last_tested_at", "last_test_ok", "last_test_level", "last_test_msg"):
                setattr(resource, field, None)
                flag_modified(resource, field)
        resource.config_json = json.dumps(new_config)
        resource.secrets_json = json.dumps(rebuilt_secrets)

    resource.updated_at = _utcnow_iso()

    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ValueError("Resource with this owner, type, subtype, and name already exists") from exc
    await session.refresh(resource)
    return resource


async def delete_resource(resource_id: int, session) -> None:
    resource = await get_resource(resource_id, session)
    await session.delete(resource)
    await session.commit()


# ---------------------------------------------------------------------------
# Response shaping
# ---------------------------------------------------------------------------

SECRET_PLACEHOLDER = "***"


def resource_to_response(
    resource: Resource,
    *,
    include_secrets: bool = False,
) -> dict[str, Any]:
    """Convert a Resource model to a response dict.

    ``include_secrets`` 只能给 owner（或匿名模式下 null-owner 公共资源）开。
    当 False 时，secret 字段以 ``"***"`` 占位返回——只暴露"存在性"不暴露值，
    让前端 / CLI 默认 text 输出能显示 "password = ***" 而非误以为字段不存在；
    JSON/JQ 消费方应用启发式 (`isSecretKey` 之类) 自行剥占位。
    """
    config = merge_secrets(
        _safe_json_loads(resource.config_json),
        _safe_json_loads(resource.secrets_json),
        placeholder=None if include_secrets else SECRET_PLACEHOLDER,
    )

    tags_raw = resource.tags
    tags = [t.strip() for t in tags_raw.split(",") if t.strip()] if tags_raw else []

    return {
        "id": resource.id,
        "type": resource.type,
        "subtype": resource.subtype,
        "driver": resource.driver or None,
        "name": resource.name,
        "description": resource.description,
        "tags": tags,
        "config": config,
        "created_at": resource.created_at,
        "updated_at": resource.updated_at,
        "last_tested_at": resource.last_tested_at,
        "last_test_ok": resource.last_test_ok,
        "last_test_level": resource.last_test_level,
        "last_test_msg": resource.last_test_msg,
    }

"""Resource router – metadata-only CRUD.

简化版（去掉了 legacy 的 SkillBinding 相关逻辑）：
- 没有 ``GET /resources/{id}/usages``
- ``DELETE`` 不再做 "resource_in_use" 预检
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from sqlalchemy.exc import IntegrityError

from ..auth.deps import (
    optional_user_id_strict_token,
    require_write_access,
)
from ..config import settings
from ..database import get_session
from ..resource_models import Resource
from ..resource_schemas import (
    CreateResourceRequest,
    ResourceDetailResponse,
    ResourceListResponse,
    ResourceResponse,
    UpdateResourceRequest,
)
from ..resource_service import (
    count_resources,
    create_resource,
    delete_resource,
    get_resource,
    list_resources,
    resource_to_response,
    update_resource,
)

router = APIRouter(tags=["resources"])


@router.post("/resources", response_model=ResourceResponse)
async def create_resource_endpoint(
    request: CreateResourceRequest,
    session=Depends(get_session),
    user_id: str | None = Depends(require_write_access),
):
    try:
        resource = await create_resource(
            request_type=request.type,
            request_subtype=request.subtype,
            request_driver=request.driver,
            request_name=request.name,
            request_description=request.description,
            request_tags=request.tags,
            request_config=request.config,
            session=session,
            owner_user_id=user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Creator is owner — safe to include secrets in the immediate response.
    return resource_to_response(resource, include_secrets=True)


@router.get("/resources", response_model=ResourceListResponse)
async def list_resources_endpoint(
    type: str | None = None,
    subtype: str | None = None,
    owner: str | None = None,
    reveal: bool = Query(False, description="返回 secret 明文（仅 owner 自己的 resource 生效）"),
    limit: int = 200,
    offset: int = 0,
    session=Depends(get_session),
    user_id: str | None = Depends(optional_user_id_strict_token),
):
    """List resources.

    默认视图（不传 owner）：自己拥有的 + 公共资源（owner IS NULL）。
    `owner=me` 仅返回自己 owner_user_id 匹配的。
    匿名调用者（user_id is None）只能看公共资源。
    """
    owner_filter: str | None = None
    include_public = False
    if owner == "me":
        if user_id is None:
            raise HTTPException(status_code=401, detail="auth required for owner=me")
        owner_filter = user_id
    elif owner is not None:
        raise HTTPException(status_code=400, detail=f"unsupported owner filter: {owner!r}")
    else:
        # 默认：mine + public（匿名 = public-only）。
        owner_filter = user_id
        include_public = True

    filter_kwargs = dict(
        type_filter=type,
        subtype_filter=subtype,
        owner_user_id=owner_filter,
        include_public=include_public,
    )
    items = await list_resources(
        session,
        **filter_kwargs,
        limit=limit,
        offset=offset,
    )
    total = await count_resources(session, **filter_kwargs)

    # auth 关掉时（local dev / anon）允许 null owner reveal——否则就要求严格
    # 的"已认证且匹配 owner_user_id"，避免任意 caller 在生产环境
    # 拿走 legacy null-owner 资源的 secret。
    anon_mode = not settings.auth_enabled()

    responses = []
    for r in items:
        is_real_owner = user_id is not None and r.owner_user_id == user_id
        # is_owner 反映"能否编辑 / reveal"，跟 update / reveal 的 ownership
        # 谓词保持一致——auth 模式下 null-owner 公共资源对登录 caller
        # 是 False，避免前端基于 is_owner 显示永远会被服务器拒的 UI 操作。
        is_owner = is_real_owner or (anon_mode and r.owner_user_id is None)
        # 列表默认遮显——即使是 owner，secret 也不进 response，除非显式
        # ?reveal=true。这样 list 落地的浏览器 state / 日志 / devtools 都见不到。
        resp = resource_to_response(r, include_secrets=is_owner and reveal)
        resp["is_owner"] = is_owner
        responses.append(resp)
    return ResourceListResponse(items=responses, total=total)


@router.get("/resources/{resource_id}", response_model=ResourceDetailResponse)
async def get_resource_endpoint(
    resource_id: int,
    reveal: bool = Query(False, description="返回 secret 明文（仅 owner 自己的 resource 生效）"),
    session=Depends(get_session),
    user_id: str | None = Depends(optional_user_id_strict_token),
):
    try:
        resource = await get_resource(resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    # 读视图：跟 list 默认 "mine + public" 对齐。匿名 caller 也能读
    # null-owner 资源（仅限非密字段）。
    is_visible = resource.owner_user_id is None or (
        user_id is not None and resource.owner_user_id == user_id
    )
    if not is_visible:
        raise HTTPException(status_code=404, detail=f"Resource not found: {resource_id}")

    # is_owner / reveal：严格 owner——authenticated 且 owner_user_id 匹配，
    # 或 anon 模式下 null-owner（local dev / 旧数据兜底）。auth 模式下
    # 登录用户访问别人/匿名创建的 public 资源时 is_owner=False，跟 PUT/
    # DELETE 的实际权限保持一致，UI 据此可避免显示永远会被拒的操作。
    anon_mode = not settings.auth_enabled()
    is_real_owner = user_id is not None and resource.owner_user_id == user_id
    is_owner = is_real_owner or (anon_mode and resource.owner_user_id is None)

    # 默认遮显——前端进入详情页 / agent 探查时不带 secret；用户点"显示密文"
    # 才单独发一次 `?reveal=true` 拿明文。
    resp = resource_to_response(resource, include_secrets=is_owner and reveal)
    resp["is_owner"] = is_owner
    return resp


@router.put("/resources/{resource_id}", response_model=ResourceResponse)
async def update_resource_endpoint(
    resource_id: int,
    request: UpdateResourceRequest,
    session=Depends(get_session),
    user_id: str | None = Depends(require_write_access),
):
    existing = await session.get(Resource, resource_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"Resource not found: {resource_id}")
    # 跟 reveal 对齐：登录用户只能编辑自己的；null-owner 资源只在 anon 模式
    # 下可编辑。否则 auth 模式里任何登录用户都能"修改"公共资源——而
    # update_resource 的 PUT 语义会把没传的 secret key 当 omit 删掉，
    # legacy/公共资源的 credentials 会被悄悄抹掉。
    anon_mode = not settings.auth_enabled()
    is_real_owner = user_id is not None and existing.owner_user_id == user_id
    allow_edit = is_real_owner or (anon_mode and existing.owner_user_id is None)
    if not allow_edit:
        raise HTTPException(status_code=403, detail="Resource belongs to another user")
    try:
        resource = await update_resource(
            resource_id,
            name=request.name,
            description=request.description,
            tags=request.tags,
            config=request.config,
            session=session,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return resource_to_response(resource, include_secrets=True)


@router.delete("/resources/{resource_id}", status_code=204)
async def delete_resource_endpoint(
    resource_id: int,
    session=Depends(get_session),
    user_id: str | None = Depends(require_write_access),
):
    resource = await session.get(Resource, resource_id)
    if resource is None:
        raise HTTPException(status_code=404, detail=f"Resource not found: {resource_id}")
    # 跟 update 同样的 owner 收紧——auth 模式下不允许登录用户删别人的
    # null-owner 资源；仅 anon 模式或真 owner 可删。
    anon_mode = not settings.auth_enabled()
    is_real_owner = user_id is not None and resource.owner_user_id == user_id
    allow_edit = is_real_owner or (anon_mode and resource.owner_user_id is None)
    if not allow_edit:
        raise HTTPException(status_code=403, detail="Resource belongs to another user")
    try:
        await delete_resource(resource_id, session)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="delete conflict")

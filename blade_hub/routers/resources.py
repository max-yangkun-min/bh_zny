"""Resource router – metadata-only CRUD.

简化版（去掉了 legacy 的 SkillBinding 相关逻辑）：
- 没有 ``GET /resources/{id}/usages``
- ``DELETE`` 不再做 "resource_in_use" 预检
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Query

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from ..auth.deps import (
    optional_user_id_strict_token,
    require_write_access,
)
from ..config import settings
from ..database import get_session
from ..resource_models import Resource
from ..resource_schemas import (
    A2AMessageRequest,
    CreateResourceRequest,
    ResourceDetailResponse,
    ResourceListResponse,
    ResourceResponse,
    TestResourceRequest,
    TestResourceResult,
    UpdateResourceRequest,
)
from ..resource_service import (
    _safe_json_loads,
    _utcnow_iso,
    count_resources,
    create_resource,
    delete_resource,
    get_resource,
    list_resources,
    resource_to_response,
    update_resource,
)
from ..resource_test import probe
from ..secret_keys import merge_secrets
from .. import resource_a2a, resource_tools

router = APIRouter(tags=["resources"])


def _require_visible(resource: Resource, user_id: str | None) -> None:
    """测试/探查类（test/discover/invoke，会用资源自身的连接信息外连）的 gate：
    **可见即可**——自己的 + 公共（owner=null）。

    比 update/delete 松（那俩改/删数据，必须真 owner）。本产品是自托管单组织盒子：
    owner=null 是共享/种子资源（不是「别人的私有数据」），组织成员理应能测它的连通性；
    而别人的私有资源对你不可见（404），所以可见性 gate 不会让你借到他人私有 secret。
    端点已要求 require_write_access（须登录），匿名外连入口不存在。"""
    visible = resource.owner_user_id is None or (
        user_id is not None and resource.owner_user_id == user_id
    )
    if not visible:
        # 同 GET：不可见报 404，不泄漏存在性。
        raise HTTPException(status_code=404, detail=f"Resource not found: {resource.id}")


def _explain(exc: BaseException) -> str:
    """把 MCP/anyio 的 ExceptionGroup（"unhandled errors in a TaskGroup"）摊平到叶子
    异常，让 discover/invoke 的 502 能显示真实原因（如 SSE content-type 不对、404、
    连不上），而不是无用的 TaskGroup 包装。"""
    if isinstance(exc, BaseExceptionGroup):
        return "; ".join(_explain(e) for e in exc.exceptions)
    msg = str(exc).strip()
    return f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__


def _decrypted_config(resource: Resource) -> dict:
    return merge_secrets(
        _safe_json_loads(resource.config_json),
        _safe_json_loads(resource.secrets_json),
    )


def _require_a2a_owner(resource: Resource, user_id: str | None) -> None:
    if settings.auth_enabled() and (user_id is None or resource.owner_user_id != user_id):
        raise HTTPException(status_code=403, detail="只有资源所有者可以向 A2A 智能体发送消息")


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


@router.post("/resources/test", response_model=TestResourceResult, response_model_exclude_unset=True)
async def test_resource_endpoint(
    request: TestResourceRequest,
    session=Depends(get_session),
    user_id: str | None = Depends(require_write_access),
):
    """测试已保存的资源，结果写回 last_test_*。A2A 会发送一条测试消息。

    定义在 ``/resources/{resource_id}`` 之前，避免 "test" 被 int 路由吃掉。
    需登录（require_write_access）——探活会用资源里的 secret 向外发起连接，匿名
    可调会变成 SSRF/端口探测器（adversarial-review high）。
    """
    resource = await session.get(Resource, request.id)
    if resource is None:
        raise HTTPException(status_code=404, detail=f"Resource not found: {request.id}")
    # 可见即可测（自己的 + 公共种子资源）；别人的私有资源不可见→404。须登录
    # （require_write_access），匿名 SSRF 入口不存在。
    _require_visible(resource, user_id)

    is_a2a = (resource.type, resource.subtype) == ("agent", "a2a")
    if is_a2a:
        _require_a2a_owner(resource, user_id)
    if request.test_message is not None and not is_a2a:
        raise HTTPException(status_code=400, detail="仅 A2A 智能体支持测试消息")
    config = _decrypted_config(resource)
    result = (
        await resource_a2a.probe(config, request.test_message) if is_a2a else await probe(config, resource.driver)
    )
    values = {
        "last_tested_at": _utcnow_iso(),
        "last_test_ok": result["ok"],
        "last_test_level": result.get("level"),
        "last_test_msg": result["message"][:500],
    }
    if is_a2a:
        # A2A 可能等待异步任务。连接配置在此期间变更时，旧结果不能覆盖新配置的状态。
        saved = await session.execute(
            update(Resource).where(
                Resource.id == resource.id,
                Resource.config_json == resource.config_json,
                Resource.secrets_json == resource.secrets_json,
            ).values(**values)
        )
        if not saved.rowcount:
            raise HTTPException(status_code=409, detail="智能体配置已变更，请刷新后重新测试")
    else:
        for key, value in values.items():
            setattr(resource, key, value)
    await session.commit()
    # 回服务端落库后的值（截断 message + 服务端时间），前端据此更新徽章。
    return {
        "ok": values["last_test_ok"],
        "level": values["last_test_level"],
        "message": values["last_test_msg"],
        "latency_ms": result["latency_ms"],
        "tested_at": values["last_tested_at"],
        **({"reply": result["reply"]} if is_a2a and result["reply"] else {}),
    }


@router.post("/resources/{resource_id}/a2a/message")
async def send_a2a_message_endpoint(
    resource_id: int,
    request: A2AMessageRequest,
    session=Depends(get_session),
    user_id: str | None = Depends(require_write_access),
):
    """用已保存的凭证发送业务消息，不写入连接测试状态。"""
    resource = await session.get(Resource, resource_id)
    if resource is None:
        raise HTTPException(status_code=404, detail=f"Resource not found: {resource_id}")
    _require_visible(resource, user_id)
    if (resource.type, resource.subtype) != ("agent", "a2a"):
        raise HTTPException(status_code=400, detail="该资源不是 A2A 智能体")
    _require_a2a_owner(resource, user_id)
    config = _decrypted_config(resource)
    await session.rollback()  # 释放数据库连接后再等待远端任务。
    return await resource_a2a.invoke(config, request.message)


async def _load_tool_resource(resource_id: int, user_id: str | None, session) -> Resource:
    """discover/invoke 共用：取资源 + 可见性 gate + 限定 tool/http|mcp。"""
    resource = await session.get(Resource, resource_id)
    if resource is None:
        raise HTTPException(status_code=404, detail=f"Resource not found: {resource_id}")
    _require_visible(resource, user_id)
    if not resource_tools.supports_tools(resource.type, resource.subtype):
        raise HTTPException(
            status_code=400,
            detail=f"深度交互仅支持 tool/http 和 tool/mcp，当前是 {resource.type}/{resource.subtype}",
        )
    return resource


@router.post("/resources/{resource_id}/discover")
async def discover_resource_endpoint(
    resource_id: int,
    session=Depends(get_session),
    user_id: str | None = Depends(require_write_access),
):
    """列出 http 工具的端点 / mcp 工具的 tools。需登录 + owner（会用 secret 外连）。"""
    resource = await _load_tool_resource(resource_id, user_id, session)
    try:
        return await resource_tools.discover(resource.subtype, _decrypted_config(resource))
    except ValueError as exc:  # 配置/请求错误（如缺 url）
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — 上游/网络失败回 502
        raise HTTPException(status_code=502, detail=f"discover 失败: {_explain(exc)}") from exc


@router.post("/resources/{resource_id}/invoke")
async def invoke_resource_endpoint(
    resource_id: int,
    call: dict = Body(default_factory=dict),
    session=Depends(get_session),
    user_id: str | None = Depends(require_write_access),
):
    """试调用 http 端点 / mcp 工具。call 体：http={method,path,query,body,headers}，
    mcp={name,args}。需登录 + owner。"""
    resource = await _load_tool_resource(resource_id, user_id, session)
    try:
        return await resource_tools.invoke(resource.subtype, _decrypted_config(resource), call)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"invoke 失败: {_explain(exc)}") from exc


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

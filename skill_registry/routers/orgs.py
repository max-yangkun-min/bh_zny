"""Org 管理路由——对接 Gitea。

create/delete org 直接转调 Gitea API；权限由 Gitea 真实判定，应用不再维护
本地 dynamic_orgs 表。
"""

from __future__ import annotations

import logging
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth.db import get_user_db
from ..auth.deps import GiteaSession, require_gitea_session
from ..gitea import service as gitea_service
from ..gitea.errors import GiteaError, GiteaNotFound

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/orgs", tags=["orgs"])

# Gitea org 命名规则：字母数字 / _ / - / .，首字符不能是 - 或 .
_ORG_NAME_RE = re.compile(r"^[A-Za-z0-9_][\w.-]*$")
# bh 用户名（接口收发的对外身份，非 Gitea 内部 slug）。允许中文/任意 Unicode
# 字母数字 + 常见分隔；具体 Gitea ASCII slug 由 provisioning 内部映射。
_USERNAME_RE = re.compile(r"^\w[\w.\-]*$", re.UNICODE)


def _validate_username(name: str) -> str:
    name = (name or "").strip()
    if not name or len(name) > 40 or not _USERNAME_RE.match(name):
        raise HTTPException(status_code=400, detail="用户名非法")
    return name


class CreateOrgRequest(BaseModel):
    # 推荐：用户输中文/任意展示名，后端 pinyin 转 slug；与 createSkill 同范式。
    display_name: str = ""
    # 老 / 显式入口：直接给 ascii slug；display_name 缺时回退用它。
    name: str = ""
    description: str = ""
    visibility: str = "public"  # public / limited / private


class OrgResponse(BaseModel):
    name: str


def _validate_org_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="org name is required")
    if not _ORG_NAME_RE.match(name):
        raise HTTPException(
            status_code=400,
            detail="org name 必须以字母数字/下划线开头，只能包含 [A-Za-z0-9_.-]",
        )
    return name


@router.post("", response_model=OrgResponse, status_code=201)
async def create_org(
    body: CreateOrgRequest,
    session: GiteaSession = Depends(require_gitea_session),
):
    """新建 org。输入中文/任意展示名时，后端 pinyin 自动转 ascii slug 当 Gitea org
    name，中文进 full_name 展示。也兼容直接给 ascii name。"""
    display = (body.display_name or "").strip()
    raw_name = (body.name or "").strip()
    if not display and not raw_name:
        raise HTTPException(status_code=400, detail="必须提供 display_name 或 name")

    if display:
        slug = gitea_service.pinyin_slug(display)
        full_name = display
    else:
        slug = raw_name
        full_name = ""
    slug = _validate_org_name(slug)

    try:
        org = await session.client.create_org(
            slug,
            token=session.token,
            description=body.description,
            visibility=body.visibility,
            full_name=full_name,
        )
    except GiteaError as exc:
        if exc.status_code == 409 or exc.status_code == 422:
            raise HTTPException(status_code=409, detail=f"org 已存在或名字非法: {slug}")
        logger.exception("create_org 失败 user=%s slug=%s", session.user.id, slug)
        raise HTTPException(status_code=500, detail="后端调用失败") from exc
    logger.info(
        "User %s created org %r (display=%r)", session.user.id, org.username, full_name
    )
    return OrgResponse(name=org.username)


@router.delete("/{name}", status_code=204)
async def delete_org(
    name: str,
    session: GiteaSession = Depends(require_gitea_session),
):
    name = _validate_org_name(name)
    try:
        await session.client.delete_org(name, token=session.token)
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"org not found: {name}")
    except GiteaError as exc:
        if exc.status_code == 403:
            raise HTTPException(
                status_code=403, detail="无权删除该 org（需为该组织的 owner）"
            )
        if exc.status_code == 409 or exc.status_code == 422:
            raise HTTPException(
                status_code=409,
                detail="org 下还有内容；先删完里面的 repo 再删 org",
            )
        logger.exception("delete_org 失败 user=%s name=%s", session.user.id, name)
        raise HTTPException(status_code=500, detail="后端调用失败") from exc
    logger.info("User %s deleted org %r", session.user.id, name)


# ---------------------------------------------------------------------------
# Org 维护者（write team）成员管理 —— Phase 4 授权
# ---------------------------------------------------------------------------


class MemberInfo(BaseModel):
    username: str  # bh 用户名（对外只暴露 bh 身份，不暴露 Gitea 用户名）
    full_name: str = ""


class MemberListResponse(BaseModel):
    members: list[MemberInfo]


class AddMemberRequest(BaseModel):
    username: str  # 同事的 bh 用户名


async def _resolve_org_or_404(session: GiteaSession, slug: str):
    """拉一次 org 对象——区分"真不存在"和"非 owner 无权"，并拿到中文展示名。"""
    try:
        org = await session.client.get_org(slug, token=session.token)
    except GiteaError as exc:
        # 私有/limited org 当事人不可见时也会 404，这里把消息中性化
        if exc.status_code in (403, 404):
            org = None
        else:
            raise
    if org is None:
        raise HTTPException(status_code=404, detail=f"组织不存在: {slug}")
    return org


def _org_label(org) -> str:
    """有 full_name 优先用 full_name（中文展示名），否则回退 slug。"""
    return (org.full_name or org.username) if org else ""


def _map_team_admin_error(
    exc: GiteaError, *, display: str, org_confirmed: bool = False
) -> HTTPException:
    """team 写操作的 Gitea 错误 → 友好 HTTP。Gitea 对非 owner 会用 404 藏权限错误，
    org_confirmed=True 时把 404 也视作权限问题，避免误报"组织不存在"。"""
    if exc.status_code == 403 or (org_confirmed and exc.status_code == 404):
        return HTTPException(
            status_code=403, detail="无权管理该组织成员（需是组织 owner）"
        )
    if exc.status_code == 404:
        return HTTPException(status_code=404, detail=f"组织不存在: {display}")
    logger.exception("org 成员操作失败 org=%s", display)
    return HTTPException(status_code=500, detail="后端调用失败")


def _bh_username_to_gitea(bh_username: str) -> str:
    """bh 用户名 → 其已配发的 Gitea 用户名。用户只认 bh 身份，不碰 Gitea；
    Gitea 用户名是 email 派生 + 可能加后缀，不能让 owner 直接填。"""
    udb = get_user_db()
    uid = udb.find_user_id_by_username(bh_username)
    if uid is None:
        raise HTTPException(status_code=404, detail=f"用户不存在: {bh_username}")
    gitea_username = udb.get_gitea_username(uid)
    if gitea_username is None:
        raise HTTPException(
            status_code=409,
            detail=f"用户 {bh_username} 尚未登录过本系统，无法授权（需对方先登录一次）",
        )
    return gitea_username


def _gitea_username_to_bh(gitea_username: str) -> str:
    """Gitea 用户名 → bh 用户名（展示用）。查不到 bh 归属则原样回退。"""
    udb = get_user_db()
    uid = udb.find_gitea_username_owner(gitea_username)
    if uid is None:
        return gitea_username
    user = udb.get_by_id(uid)
    return user.username if user else gitea_username


@router.get("/{name}/members", response_model=MemberListResponse)
async def list_org_members(
    name: str,
    session: GiteaSession = Depends(require_gitea_session),
):
    """列出 org 维护者（maintainers write team）成员（以 bh 身份展示）。team 还没建
    则返回空。"""
    name = _validate_org_name(name)
    org = await _resolve_org_or_404(session, name)
    display = _org_label(org)
    try:
        teams = await session.client.list_org_teams(name, token=session.token)
    except GiteaError as exc:
        raise _map_team_admin_error(exc, display=display, org_confirmed=True)
    team_id = gitea_service.find_team(teams, gitea_service.MAINTAINERS_TEAM_NAME)
    if team_id is None:
        return MemberListResponse(members=[])
    try:
        members = await session.client.list_team_members(team_id, token=session.token)
    except GiteaError as exc:
        raise _map_team_admin_error(exc, display=display, org_confirmed=True)
    return MemberListResponse(
        members=[
            MemberInfo(username=_gitea_username_to_bh(m.login), full_name=m.full_name or "")
            for m in members
        ]
    )


@router.post("/{name}/members", status_code=204)
async def add_org_member(
    name: str,
    body: AddMemberRequest,
    session: GiteaSession = Depends(require_gitea_session),
):
    """把同事加进 org 维护者 team（= 给该 org 下所有 skill 的写权限）。owner-only
    （Gitea 判权）。按 bh 用户名指定；对方须已登录过本系统。"""
    name = _validate_org_name(name)
    bh_username = _validate_username(body.username)
    gitea_username = _bh_username_to_gitea(bh_username)
    org = await _resolve_org_or_404(session, name)
    display = _org_label(org)
    try:
        team_id = await gitea_service.ensure_maintainers_team(
            session.client, name, token=session.token
        )
        await session.client.add_team_member(
            team_id, gitea_username, token=session.token
        )
    except GiteaError as exc:
        raise _map_team_admin_error(exc, display=display, org_confirmed=True)
    logger.info(
        "User %s added %s to org %r maintainers", session.user.id, bh_username, name
    )


@router.delete("/{name}/members/{username}", status_code=204)
async def remove_org_member(
    name: str,
    username: str,
    session: GiteaSession = Depends(require_gitea_session),
):
    """从 org 维护者 team 移除同事（按 bh 用户名）。owner-only（Gitea 判权）。"""
    name = _validate_org_name(name)
    bh_username = _validate_username(username)
    gitea_username = _bh_username_to_gitea(bh_username)
    org = await _resolve_org_or_404(session, name)
    display = _org_label(org)
    try:
        teams = await session.client.list_org_teams(name, token=session.token)
    except GiteaError as exc:
        raise _map_team_admin_error(exc, display=display, org_confirmed=True)
    team_id = gitea_service.find_team(teams, gitea_service.MAINTAINERS_TEAM_NAME)
    if team_id is None:
        return  # 没 team = 没成员，幂等
    # 先列成员确认目标是否真在 team 里：Gitea 对非 owner 的 team 写入会回 404
    # （而非 403）藏权限错误，原来代码把这 404 当"不在 team 里"幂等放行，导致
    # 非 owner 自删时后端报成功、Gitea 实际没动 → 用户看到"闪一下没反应"。
    try:
        members = await session.client.list_team_members(team_id, token=session.token)
    except GiteaError as exc:
        raise _map_team_admin_error(exc, display=display, org_confirmed=True)
    if not any(m.login == gitea_username for m in members):
        return  # 真不在 team 里 = 幂等成功
    try:
        await session.client.remove_team_member(
            team_id, gitea_username, token=session.token
        )
    except GiteaError as exc:
        # 已确认目标在 team 里 + org 存在 → 403/404 都按"非 owner 无权"处理
        raise _map_team_admin_error(exc, display=display, org_confirmed=True)
    logger.info(
        "User %s removed %s from org %r maintainers", session.user.id, bh_username, name
    )

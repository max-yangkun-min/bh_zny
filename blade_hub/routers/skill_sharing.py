"""skill 分享到 Team / 公司的接口（设计稿 §6）。

谁能分享：skill 的 owner，且此刻仍是仓库所在公司的在职成员。能分享到哪：自己所在的
Team、自己的公司——和飞书云文档一样，只能发到自己在的群里。Team 从 bo 目录取，所以
拿到的一定是真实、未解散、属于本公司的。撤回不受这条限制：owner 退出了某个 Team，
也得能把以前发到那里的收回来。

"此刻"以 bo 为准，不以令牌为准（见 skill_authz）。改动类接口每次强制问 bo，问不到就
503，不拿旧答案放行；只读的列表在 bo 答不上来时照常显示（Team 名字取不到而已）。

分享、撤回和被拒的尝试都写审计（skill_audit）。
"""

from __future__ import annotations

import contextlib
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field
from sqlmodel.ext.asyncio.session import AsyncSession

from .. import skill_audit, skill_authz, skill_scopes
from ..auth.bo_directory import Memberships
from ..config import settings
from ..database import get_session
from ..gitea import service as gitea_service
from ..gitea.access import SkillsAccess, require_skills_write
from ..gitea.errors import GiteaError, GiteaNotFound
from ..gitea.models import GiteaRepo
from ..skill_scopes import ScopeError
from .skills import _validate_path_component

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/skills", tags=["skills"])


class ShareTarget(BaseModel):
    scope_type: str  # team | org
    scope_id: str
    name: str | None  # 已不在的 Team 取不到名字


class ShareTargetsResponse(BaseModel):
    targets: list[ShareTarget]


class ScopeInfo(ShareTarget):
    permission: str


class ScopeListResponse(BaseModel):
    scopes: list[ScopeInfo]


class ScopeRequest(BaseModel):
    scope_type: Literal["team", "org"]
    scope_id: str = Field(min_length=1, max_length=64)
    permission: Literal["read", "write"] = "read"


def _admin_token() -> str:
    if not settings.gitea_admin_token:
        raise HTTPException(status_code=503, detail="分享功能未启用")
    return settings.gitea_admin_token


def _teams_of(m: Memberships | None) -> dict[str, str]:
    return {t.id.lower(): t.name for t in m.teams if t.kind == "team"} if m else {}


async def _company_name(access: SkillsAccess) -> str | None:
    slug = gitea_service.company_org_slug(access.tenant.org_id or "")
    try:
        org = await access.client.get_org(slug, token=access.token)
    except GiteaError:
        return None
    return (org.full_name or None) if org else None


async def _require_owner(
    access: SkillsAccess, session: AsyncSession, org: str, skill_name: str, *, fresh: bool, action: str
) -> tuple[GiteaRepo, Memberships | None]:
    """确认调用者是这个 skill 的 owner 且仍在仓库所在的公司，返回仓库和他在 bo 里的归属。"""
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    try:
        repo = await access.client.get_repo(org, gitea_service.to_gitea_repo(skill_name), token=access.token)
    except GiteaError:
        logger.exception("拉 repo 失败 %s/%s", org, skill_name)
        raise HTTPException(status_code=500, detail="后端调用失败")
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    if not gitea_service.is_company_org(repo.owner_login):
        raise HTTPException(status_code=400, detail="只有公司名下的 skill 才能分享")
    grant = await skill_authz.require_company_owner(
        access, session, repo, fresh=fresh, to="管理分享", action=action
    )
    return repo, grant.member


async def _fail(session: AsyncSession, exc: Exception, what: str, org: str, skill_name: str):
    with contextlib.suppress(Exception):  # 回滚自己出错不能盖掉真正的原因
        await session.rollback()
    if isinstance(exc, HTTPException):
        raise exc
    if isinstance(exc, ScopeError):
        raise HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, GiteaNotFound):
        raise HTTPException(status_code=404, detail="这个 skill 或 Team 已经不存在了")
    logger.error("%s失败 %s/%s", what, org, skill_name, exc_info=exc)
    if isinstance(exc, GiteaError) and exc.status_code in (401, 403):
        raise HTTPException(status_code=503, detail="分享功能暂不可用")  # admin token 失效 / 权限不够
    raise HTTPException(status_code=500, detail="后端调用失败")


@router.get("/share-targets", response_model=ShareTargetsResponse)
async def share_targets(access: SkillsAccess = Depends(require_skills_write)):
    """我能把 skill 分享到哪：我的公司 + 我所在的 Team。个人用户为空。"""
    if not access.tenant.org_id:
        return ShareTargetsResponse(targets=[])
    m = await skill_authz.member(access, fresh=False)
    if m is not None and m.org_id.lower() != access.tenant.org_id.lower():
        return ShareTargetsResponse(targets=[])  # 令牌和 bo 对不上（刚换公司）：宁可不给
    targets = [ShareTarget(scope_type="org", scope_id=access.tenant.org_id.lower(), name=await _company_name(access))]
    targets += [
        ShareTarget(scope_type="team", scope_id=tid, name=name)
        for tid, name in sorted(_teams_of(m).items(), key=lambda kv: kv[1])
    ]
    return ShareTargetsResponse(targets=targets)


@router.get("/{org}/{skill_name}/scopes", response_model=ScopeListResponse)
async def list_scopes(
    org: str,
    skill_name: str,
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """这个 skill 分享到了哪。仅 owner 可看。"""
    repo, m = await _require_owner(access, session, org, skill_name, fresh=False, action="scope.list")
    rows = await skill_scopes.list_for(session, repo.id)
    teams = _teams_of(m)
    company = await _company_name(access) if any(r.scope_type == "org" for r in rows) else None
    return ScopeListResponse(scopes=[
        ScopeInfo(
            scope_type=r.scope_type, scope_id=r.scope_id, permission=r.permission,
            name=company if r.scope_type == "org" else teams.get(r.scope_id),
        )
        for r in rows
    ])


@router.put("/{org}/{skill_name}/scopes", status_code=204)
async def grant_scope(
    org: str,
    skill_name: str,
    body: ScopeRequest,
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """分享到一个 Team 或公司。幂等。"""
    repo, m = await _require_owner(access, session, org, skill_name, fresh=True, action="scope.grant")
    assert access.user is not None
    target = {"scope_type": body.scope_type, "scope_id": body.scope_id.strip().lower(), "permission": body.permission}
    if body.scope_type == "team":
        if m is None:
            raise HTTPException(status_code=503, detail=skill_authz.UNAVAILABLE)
        if body.scope_id.strip().lower() not in _teams_of(m):
            await skill_audit.record(
                "skill.scope.grant", session=session, actor=access.user.id, repo=repo, result=skill_audit.DENIED,
                reason="not_in_team", **target,
            )
            raise HTTPException(status_code=403, detail="只能分享到你所在的 Team")
    try:
        token = _admin_token()  # 没配也算一次失败的尝试，要留痕
        await skill_scopes.grant(
            session, access.client, token, repo,
            scope_type=body.scope_type, scope_id=body.scope_id,
            permission=body.permission, granted_by=access.user.id,
        )
    except Exception as exc:  # noqa: BLE001
        with contextlib.suppress(Exception):  # 事务可能已经坏了：先回滚，审计才写得进去
            await session.rollback()
        await skill_audit.record(
            "skill.scope.grant", session=session, actor=access.user.id, repo=repo, result=skill_audit.FAILED,
            error=str(exc)[:200], **target,
        )
        await _fail(session, exc, "分享", org, skill_name)
    await skill_audit.record("skill.scope.grant", session=session, actor=access.user.id, repo=repo, **target)


@router.delete("/{org}/{skill_name}/scopes/{scope_type}/{scope_id}", status_code=204)
async def revoke_scope(
    org: str,
    skill_name: str,
    scope_type: Literal["team", "org"],
    scope_id: str = Path(min_length=1, max_length=64),
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """撤回。幂等。不要求 owner 还在那个 Team 里。"""
    repo, _ = await _require_owner(access, session, org, skill_name, fresh=True, action="scope.revoke")
    assert access.user is not None
    target = {"scope_type": scope_type, "scope_id": scope_id.strip().lower()}
    try:
        token = _admin_token()
        await skill_scopes.revoke(session, access.client, token, repo, scope_type=scope_type, scope_id=scope_id)
    except Exception as exc:  # noqa: BLE001
        with contextlib.suppress(Exception):  # 事务可能已经坏了：先回滚，审计才写得进去
            await session.rollback()
        await skill_audit.record(
            "skill.scope.revoke", session=session, actor=access.user.id, repo=repo, result=skill_audit.FAILED,
            error=str(exc)[:200], **target,
        )
        await _fail(session, exc, "撤回分享", org, skill_name)
    await skill_audit.record("skill.scope.revoke", session=session, actor=access.user.id, repo=repo, **target)

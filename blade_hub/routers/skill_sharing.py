"""skill 分享到 Team / 公司的接口（设计稿 §6）。

谁能分享：skill 的 owner，且此刻仍是仓库所在公司的在职成员。能分享到哪：自己所在的
Team、自己的公司——和飞书云文档一样，只能发到自己在的群里。Team 从 bo 目录取，所以
拿到的一定是真实、未解散、属于本公司的。撤回不受这条限制：owner 退出了某个 Team，
也得能把以前发到那里的收回来。

"此刻"以 bo 为准，不以令牌为准：令牌在有效期内不会变，人可能已经调走或被停用。
改动类接口每次强制问 bo，问不到就 503，不拿旧答案放行。

审计：目前只记日志。审计表随"转让 / 管理员代行"那个 PR 一起上。
"""

from __future__ import annotations

import contextlib
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field
from sqlmodel.ext.asyncio.session import AsyncSession

from .. import skill_owners, skill_scopes
from ..auth import bo_directory
from ..auth.bo_directory import DirectoryUnavailable, Memberships
from ..auth.db import get_user_db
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


async def _member(access: SkillsAccess, *, fresh: bool) -> Memberships | None:
    """bo 里此刻的我。目录未启用返回 None（调用方退回只信令牌）。

    fresh=True 用于改动：强制问 bo，问不到抛 503。fresh=False 用于只读展示，可用缓存。
    """
    if not bo_directory.directory_enabled():
        return None
    assert access.user is not None
    sub = get_user_db().get_provider_sub(access.user.id)
    if not sub:
        raise HTTPException(status_code=403, detail="无法确认你的身份")
    if not fresh:
        m = await bo_directory.get_memberships(sub)
    else:
        try:
            m = await bo_directory.get_memberships_fresh(sub)
        except DirectoryUnavailable:
            raise HTTPException(status_code=503, detail="暂时无法确认你的组织信息，请稍后再试")
    if m is None or m.status != "active":
        raise HTTPException(status_code=403, detail="你的账号当前不可用")
    return m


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
    access: SkillsAccess, session: AsyncSession, org: str, skill_name: str, *, fresh: bool
) -> tuple[GiteaRepo, Memberships | None]:
    """确认调用者是这个 skill 的 owner 且仍在仓库所在的公司，返回仓库和他在 bo 里的归属。"""
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    assert access.user is not None  # require_skills_write 已保证
    try:
        repo = await access.client.get_repo(org, gitea_service.to_gitea_repo(skill_name), token=access.token)
    except GiteaError:
        logger.exception("拉 repo 失败 %s/%s", org, skill_name)
        raise HTTPException(status_code=500, detail="后端调用失败")
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    if not gitea_service.is_company_org(repo.owner_login):
        raise HTTPException(status_code=400, detail="只有公司名下的 skill 才能分享")

    def _in_company(org_id: str | None) -> bool:
        return bool(org_id) and gitea_service.company_org_slug(org_id).casefold() == repo.owner_login.casefold()

    m = await _member(access, fresh=fresh)
    # 令牌和 bo 都得说他在这家公司：令牌过期前人可能已经调走，bo 才是现在时
    if not _in_company(access.tenant.org_id) or (m is not None and not _in_company(m.org_id)):
        raise HTTPException(status_code=403, detail="你不在这个 skill 所属的公司")
    owner = await skill_owners.owner_of(session, repo.id)
    if owner is None:
        # 没登记的（表上线前建的）：退回 admin 协作者位。公司 org 里拿得到这个位的，
        # 除了创建者只有 org 的 Owners（bo 的管理员账号）。
        is_owner = bool(repo.permissions and repo.permissions.admin)
    else:
        is_owner = owner == access.user.id
    if not is_owner:
        logger.info("skill.scope.denied %s/%s by %s（不是 owner）", org, skill_name, access.user.id)
        raise HTTPException(status_code=403, detail="只有 owner 可以管理分享")
    return repo, m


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
    m = await _member(access, fresh=False)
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
    repo, m = await _require_owner(access, session, org, skill_name, fresh=False)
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
    repo, m = await _require_owner(access, session, org, skill_name, fresh=True)
    token = _admin_token()
    assert access.user is not None
    if body.scope_type == "team":
        if m is None:
            raise HTTPException(status_code=503, detail="暂时无法确认 Team 信息，请稍后再试")
        if body.scope_id.strip().lower() not in _teams_of(m):
            logger.info("skill.scope.denied %s/%s by %s（不在目标 Team）", org, skill_name, access.user.id)
            raise HTTPException(status_code=403, detail="只能分享到你所在的 Team")
    try:
        await skill_scopes.grant(
            session, access.client, token, repo,
            scope_type=body.scope_type, scope_id=body.scope_id,
            permission=body.permission, granted_by=access.user.id,
        )
    except Exception as exc:  # noqa: BLE001
        await _fail(session, exc, "分享", org, skill_name)
    logger.info("skill.scope.grant %s/%s → %s:%s by %s", org, skill_name, body.scope_type, body.scope_id, access.user.id)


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
    repo, _ = await _require_owner(access, session, org, skill_name, fresh=True)
    token = _admin_token()
    assert access.user is not None
    try:
        await skill_scopes.revoke(session, access.client, token, repo, scope_type=scope_type, scope_id=scope_id)
    except Exception as exc:  # noqa: BLE001
        await _fail(session, exc, "撤回分享", org, skill_name)
    logger.info("skill.scope.revoke %s/%s → %s:%s by %s", org, skill_name, scope_type, scope_id, access.user.id)

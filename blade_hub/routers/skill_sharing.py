"""skill 分享到 Team / 公司的接口（设计稿 §6）。

谁能分享：skill 的 owner，且此刻仍是仓库所在公司的在职成员。能分享到哪：自己所在的
Team、自己的公司——和飞书云文档一样，只能发到自己在的群里。Team 从 bo 目录取，所以
拿到的一定是真实、未解散、属于本公司的。撤回不受这条限制：owner 退出了某个 Team，
也得能把以前发到那里的收回来。

"此刻"以 bo 为准，不以令牌为准（见 skill_authz）。改动类接口每次强制问 bo，问不到就
503，不拿旧答案放行；只读的列表在 bo 答不上来时照常显示（Team 名字取不到而已）。

转让：owner 把 skill 交给同公司的另一个人；本公司的组织管理员可以代行（设计稿 §5）。

分享、撤回、转让和被拒的尝试都写审计（skill_audit）。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
import sqlalchemy as sa
from pydantic import BaseModel, Field
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from .. import pool_featured, skill_archive, skill_audit, skill_authz, skill_lifecycle, skill_migrate, skill_owners, skill_scopes
from ..auth import bo_authz, bo_directory
from ..auth.bo_directory import DirectoryUnavailable, Memberships
from ..auth.db import get_user_db
from ..config import settings
from ..database import get_session
from ..gitea import service as gitea_service
from ..gitea.access import SkillsAccess, get_skills_access, require_login, require_skills_write
from ..gitea.errors import GiteaError, GiteaNotFound
from ..gitea.models import GiteaRepo
from ..skill_acl_models import SkillAudit, SkillDeparture, SkillOwner, SkillScope
from ..skill_share_models import SkillShare
from ..skill_scopes import ScopeError
from .skills import _validate_path_component

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/skills", tags=["skills"])


class ShareTarget(BaseModel):
    scope_type: str  # team | org
    scope_id: str
    name: str | None  # 已不在的 Team 取不到名字
    # 能不能给「可写」：bo 投影了这个范围的写团队才行（老 bo 没有）。列表 / 范围行上的值
    # 只给前端决定亮不亮「可写」，接口授权时会再查一次
    writable: bool = False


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


async def _writable(access: SkillsAccess, scope_type: str, scope_id: str) -> bool:
    """bo 有没有为这个范围投影写团队。查不了（没配 admin token / Gitea 出错）按没有算。"""
    token = settings.gitea_admin_token
    if not token:
        return False
    org = gitea_service.company_org_slug(access.tenant.org_id or "")
    team = gitea_service.COMPANY_ALL_TEAM if scope_type == "org" else gitea_service.team_slug(scope_id)
    try:
        return await access.client.find_team_id(org, skill_scopes.write_team(team), token=token) is not None
    except GiteaError:
        logger.warning("查写团队失败 %s/%s", org, team, exc_info=True)
        return False


async def _company_name(access: SkillsAccess) -> str | None:
    slug = gitea_service.company_org_slug(access.tenant.org_id or "")
    try:
        org = await access.client.get_org(slug, token=access.token)
    except GiteaError:
        return None
    return (org.full_name or None) if org else None


async def _load_repo(access: SkillsAccess, org: str, skill_name: str) -> GiteaRepo:
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    try:
        repo = await access.client.get_repo(org, gitea_service.to_gitea_repo(skill_name), token=access.token)
    except GiteaError:
        logger.exception("拉 repo 失败 %s/%s", org, skill_name)
        raise HTTPException(status_code=500, detail="后端调用失败")
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    return repo


async def _require_owner(
    access: SkillsAccess, session: AsyncSession, org: str, skill_name: str, *, fresh: bool, action: str
) -> tuple[GiteaRepo, skill_authz.Grant]:
    """确认调用者是这个 skill 的 owner 且仍在仓库所在的公司，返回仓库和判定依据。"""
    repo = await _load_repo(access, org, skill_name)
    if not gitea_service.is_company_org(repo.owner_login):
        raise HTTPException(status_code=400, detail="只有公司名下的 skill 才能分享")
    grant = await skill_authz.require_company_owner(
        access, session, repo, fresh=fresh, to="管理分享", action=action
    )
    return repo, grant


def _outcome(exc: Exception) -> str:
    """审计里记 denied 还是 failed：锁里复核被拒（403 / 409 / 400）是被拒，不是后端故障。"""
    if isinstance(exc, HTTPException) and exc.status_code < 500:
        return skill_audit.DENIED
    return skill_audit.FAILED


async def _recovered_org(session: AsyncSession, access: SkillsAccess, org: str, skill_name: str) -> str:
    """上次迁入没收尾完的先补完（用 admin token，在用创建者 PAT 读仓库之前），返回该按哪个 org 找。"""
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    if not settings.gitea_admin_token:
        return org
    moved = await skill_migrate.recover_pending(session, access, settings.gitea_admin_token, org, skill_name)
    return moved.owner_login if moved is not None else org


async def _migrate_first(
    session: AsyncSession, access: SkillsAccess, repo: GiteaRepo, body: ScopeRequest
) -> GiteaRepo:
    """组织用户第一次分享自己名下的 skill：先把该校验的校验完，再迁进公司（设计稿 §8）。
    仓库一旦搬了就不搬回去，所以「还在这家公司」「分享目标合法」都得在搬之前判。"""
    assert access.user is not None
    m = await skill_authz.member(access, fresh=True)
    my_org = (access.tenant.org_id or "").lower()
    if m is not None and (m.org_id or "").lower() != my_org:
        raise HTTPException(status_code=403, detail="你已不在令牌里的这家公司，请重新登录")
    sid = body.scope_id.strip().lower()
    if body.permission == "write" and not await _writable(access, body.scope_type, sid):
        # 搬过去就不搬回来：可写做不成要在搬之前说
        raise HTTPException(status_code=400, detail=skill_scopes.NO_WRITE_TEAM)
    if body.scope_type == "org" and sid != my_org:
        raise HTTPException(status_code=400, detail="不能分享到别的公司")
    if body.scope_type == "team":
        if m is None:
            raise HTTPException(status_code=503, detail=skill_authz.UNAVAILABLE)
        if sid not in _teams_of(m):
            raise HTTPException(status_code=403, detail="只能分享到你所在的 Team")
    return await skill_migrate.into_company(session, access, _admin_token(), repo)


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


class AuditEntry(BaseModel):
    id: int
    at: str
    actor: str  # bh 用户名；用户已注销时是 user_id
    action: str
    result: str
    on_behalf: bool
    skill_name: str
    detail: dict


class AuditListResponse(BaseModel):
    entries: list[AuditEntry]
    next_before: int | None  # 还有更早的：下一页传这个


@router.get("/audit", response_model=AuditListResponse)
async def list_audit(
    skill_name: str | None = Query(default=None, max_length=100),
    before: int | None = Query(default=None, ge=1),
    limit: int = Query(default=50, ge=1, le=200),
    access: SkillsAccess = Depends(require_login),
    session: AsyncSession = Depends(get_session),
):
    """本公司 skill 的审计记录，新的在前。只有本公司的组织管理员能看（设计稿 §5）。

    只读、不碰 Gitea：要求登录但不要求 PAT（require_login）。bo 答不上来时按令牌放行。按 id 往前翻页，不用偏移量——翻页期间新写进来的行不会让后面的页错位。
    """
    company = await skill_authz.require_org_admin(access, fresh=False)
    stmt = select(SkillAudit).where(SkillAudit.skill_org == company.lower())
    if skill_name:
        stmt = stmt.where(SkillAudit.skill_name == skill_name.strip().lower())
    if before is not None:
        stmt = stmt.where(SkillAudit.id < before)
    rows = list((await session.exec(stmt.order_by(SkillAudit.id.desc()).limit(limit + 1))).all())
    more = len(rows) > limit
    rows = rows[:limit]
    names = get_user_db().usernames_by_ids([r.actor_user_id for r in rows])  # 一次查完，不逐行回捞
    details = [json.loads(r.detail) if r.detail else {} for r in rows]
    # 分享到 Team 的记录补上 Team 名（bo 目录取不到就只有 id，前端退回显示 id 前缀）
    team_ids = [str(d.get("scope_id", "")) for d in details if d.get("scope_type") == "team"]
    if team_ids:
        teams = await bo_directory.team_names(team_ids)
        for d in details:
            if d.get("scope_type") == "team" and (tn := teams.get(str(d.get("scope_id", "")).lower())):
                d["scope_name"] = tn
    return AuditListResponse(
        entries=[
            AuditEntry(
                id=r.id, at=r.at, actor=names.get(r.actor_user_id, r.actor_user_id), action=r.action, result=r.result,
                on_behalf=r.on_behalf, skill_name=r.skill_name, detail=d,
            )
            for r, d in zip(rows, details)
        ],
        next_before=rows[-1].id if more else None,
    )


class PendingEntry(BaseModel):
    skill_id: str  # 公司 org/对外名，详情页路径
    skill_name: str
    former_owner: str  # bh 用户名；用户已注销时是 user_id
    since: str  # 什么时候转成待处理的
    copied: bool  # 他的副本送到了没有
    copy_error: str | None = None  # 送不了的原因（no_gitea_account）；仍算没送到


class PendingListResponse(BaseModel):
    entries: list[PendingEntry]


async def _live_pending(session: AsyncSession, company: str) -> list[SkillDeparture]:
    """还没人接手的待处理：登记仍是 departed:<原 owner>，且不在归档区（删进归档区的详情页打不开，恢复后自然回来）。"""
    deps = (await session.exec(
        select(SkillDeparture).where(SkillDeparture.company_org == company.lower()).order_by(SkillDeparture.created_at.desc())
    )).all()
    owners = dict((await session.exec(
        select(SkillOwner.repo_id, SkillOwner.owner_user_id).where(SkillOwner.repo_id.in_([d.repo_id for d in deps] or [-1]))
    )).all())
    archived = await skill_archive.archived_repo_ids(session, [d.repo_id for d in deps])
    return [d for d in deps if owners.get(d.repo_id) == skill_lifecycle.departed(d.former_owner_user_id)
            and d.repo_id not in archived]


class AdminRolesResponse(BaseModel):
    platform_admin: bool
    org_admin: bool  # 本公司组织管理员：「Skill 管理 → 本公司」
    pool_curator: bool  # 渠道管理员 / 平台管理员：「Skill 管理 → 本渠道」
    pending: int  # 本公司待处理条数，侧栏红点用；不是组织管理员时为 0


@router.get("/admin-roles", response_model=AdminRolesResponse)
async def admin_roles(
    access: SkillsAccess = Depends(get_skills_access),
    session: AsyncSession = Depends(get_session),
):
    """侧栏要不要亮「Skill 管理」、亮哪几块。各管理接口会再检查一次权限。

    用带 PAT 的身份（不是 require_login）：渠道管理员的判定要 can_write，和精选管理接口同一套。"""
    platform_admin = await bo_authz.is_platform_admin(access, fresh=False)
    org_admin, pending = False, 0
    if not access.is_authenticated:
        return AdminRolesResponse(platform_admin=platform_admin, org_admin=False, pool_curator=False, pending=0)
    if access.tenant.org_id:
        try:
            company = await skill_authz.require_org_admin(access, fresh=False)
        except HTTPException:
            pass
        else:
            org_admin = True
            pending = len(await _live_pending(session, company))
    try:
        curator = await pool_featured.is_curator(access, fresh=False)
    except HTTPException:
        curator = False
    return AdminRolesResponse(
        platform_admin=platform_admin, org_admin=org_admin,
        pool_curator=curator or await pool_featured.is_platform_curator(access), pending=pending,
    )


class CompanySkillScope(BaseModel):
    scope_type: str  # team | org
    name: str | None  # Team 名取不到时为 None，前端显示「小组」
    permission: str  # read | write


class CompanySkillEntry(BaseModel):
    skill_id: str  # 公司 org/对外名，详情页路径
    display_name: str
    owner: str | None  # bh 用户名；没登记的老 skill 为 None
    owner_left: bool  # 原 owner 已离开公司（待处理）
    scopes: list[CompanySkillScope]
    install_count: int
    updated_at: str | None


class CompanySkillsResponse(BaseModel):
    entries: list[CompanySkillEntry]


@router.get("/company-overview", response_model=CompanySkillsResponse)
async def company_overview(
    access: SkillsAccess = Depends(require_login),
    session: AsyncSession = Depends(get_session),
):
    """本公司全部 skill（含没分享给管理员的）：所有者、分享范围、安装数。只有本公司组织管理员能看。

    只读：用 admin token 列公司 org，转让 / 删除仍在详情页走原来的判定。
    """
    company = await skill_authz.require_org_admin(access, fresh=False)
    # 要动用 admin token 列全公司：和详情页代读同一道关，只认 bo 的有效答复（不信令牌、不沿用 bo 故障期的旧答复）
    admin_token = await skill_authz.admin_read_token(access, company)
    if not admin_token:
        raise HTTPException(status_code=403, detail="暂时无法确认你是本公司的组织管理员，请稍后再试")
    # 不用 paginate：它遇到 Gitea 出错会吞掉、返回已拿到的部分，这里会把残缺清单当成全公司
    repos: list[GiteaRepo] = []
    try:
        for page in range(1, 1000):
            batch = await access.client.list_repos_in_org(company, token=admin_token, page=page, limit=50)
            repos += batch
            if len(batch) < 50:
                break
    except GiteaNotFound:
        repos = []  # 公司 org 还没投影出来：确实一个都没有
    except GiteaError:
        logger.warning("组织管理员列公司 org %s 失败", company, exc_info=True)
        raise HTTPException(status_code=503, detail="暂时无法读取本公司 skill，请稍后再试")
    repos = [r for r in repos if gitea_service.is_skill_repo(r.name)]
    ids = [r.id for r in repos] or [-1]
    owners = dict((await session.exec(
        select(SkillOwner.repo_id, SkillOwner.owner_user_id).where(SkillOwner.repo_id.in_(ids))
    )).all())
    scope_rows = (await session.exec(select(SkillScope).where(SkillScope.repo_id.in_(ids)))).all()
    team_names = await bo_directory.team_names([s.scope_id for s in scope_rows if s.scope_type == "team"])
    by_repo: dict[int, list[CompanySkillScope]] = {}
    for s in scope_rows:
        by_repo.setdefault(s.repo_id, []).append(CompanySkillScope(
            scope_type=s.scope_type, permission=s.permission,
            name=None if s.scope_type == "org" else team_names.get(s.scope_id.lower()),
        ))
    uids = {skill_lifecycle.former_owner(o) or o for o in owners.values()}
    names = get_user_db().usernames_by_ids(list(uids))
    entries = []
    for r in sorted(repos, key=lambda r: r.updated_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True):
        raw = owners.get(r.id)
        left = skill_lifecycle.former_owner(raw)
        uid = left or raw
        name = gitea_service.public_skill_name(r.name)
        entries.append(CompanySkillEntry(
            skill_id=f"{company}/{name}",
            display_name=gitea_service.split_repo_description(r.description, fallback=name)[0],
            owner=names.get(uid, uid) if uid else None,
            owner_left=left is not None,
            scopes=sorted(by_repo.get(r.id, []), key=lambda s: s.scope_type != "org"),  # 全公司排前
            install_count=r.stars_count,
            updated_at=r.updated_at.isoformat() if r.updated_at else None,
        ))
    return CompanySkillsResponse(entries=entries)


@router.get("/pending", response_model=PendingListResponse)
async def list_pending(
    access: SkillsAccess = Depends(require_login),
    session: AsyncSession = Depends(get_session),
):
    """本公司「待处理」的 skill：owner 离开公司时分享过、原件留在公司的（设计稿 §9.2）。

    组织管理员在详情页代行转让或删除；转让后登记换成接手的人，这里就不再列。只读、不碰 Gitea。
    """
    company = await skill_authz.require_org_admin(access, fresh=False)
    live = await _live_pending(session, company)
    names = get_user_db().usernames_by_ids([d.former_owner_user_id for d in live])
    return PendingListResponse(entries=[
        PendingEntry(
            skill_id=f"{company}/{d.skill_name}", skill_name=d.skill_name,
            former_owner=names.get(d.former_owner_user_id, d.former_owner_user_id), since=d.created_at, copied=d.copied,
            copy_error=d.copy_error,
        )
        for d in live
    ])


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
    flags = await asyncio.gather(*(_writable(access, t.scope_type, t.scope_id) for t in targets))
    return ShareTargetsResponse(
        targets=[t.model_copy(update={"writable": w}) for t, w in zip(targets, flags, strict=True)]
    )


@router.get("/{org}/{skill_name}/scopes", response_model=ScopeListResponse)
async def list_scopes(
    org: str,
    skill_name: str,
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """这个 skill 分享到了哪。仅 owner 可看。组织用户自己名下的（还没迁进公司）：空的。"""
    org = await _recovered_org(session, access, org, skill_name)
    if skill_migrate.is_my_personal_skill(access, await _load_repo(access, org, skill_name)):
        return ScopeListResponse(scopes=[])
    repo, grant = await _require_owner(access, session, org, skill_name, fresh=False, action="scope.list")
    m = grant.member
    rows = await skill_scopes.list_for(session, repo.id)
    teams = _teams_of(m)
    company = await _company_name(access) if any(r.scope_type == "org" for r in rows) else None
    flags = await asyncio.gather(*(_writable(access, r.scope_type, r.scope_id) for r in rows))
    return ScopeListResponse(scopes=[
        ScopeInfo(
            scope_type=r.scope_type, scope_id=r.scope_id, permission=r.permission,
            name=company if r.scope_type == "org" else teams.get(r.scope_id), writable=w,
        )
        for r, w in zip(rows, flags, strict=True)
    ])


@router.put("/{org}/{skill_name}/scopes", status_code=204)
async def grant_scope(
    org: str,
    skill_name: str,
    body: ScopeRequest,
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """分享到一个 Team 或公司，或改已分享范围的档位（可读 / 可写）。幂等。"""
    org = await _recovered_org(session, access, org, skill_name)
    repo = await _load_repo(access, org, skill_name)
    if skill_migrate.is_my_personal_skill(access, repo):
        repo = await _migrate_first(session, access, repo, body)
        org = repo.owner_login  # 后面按新路径找
    repo, grant = await _require_owner(access, session, org, skill_name, fresh=True, action="scope.grant")
    m = grant.member
    assert access.user is not None
    if settings.gitea_admin_token:  # 没配的话下面 _admin_token() 会带审计地 503
        await skill_migrate.resettle_if_pending(session, access, settings.gitea_admin_token, repo)  # 上次迁入没收尾完的先补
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
    before: str | None = None
    try:
        token = _admin_token()  # 没配也算一次失败的尝试，要留痕
        before = await skill_scopes.grant(
            session, access.client, token, repo,
            scope_type=body.scope_type, scope_id=body.scope_id,
            permission=body.permission, granted_by=access.user.id,
            still_allowed=lambda: skill_authz.still_allowed(
                session, access, grant, repo, team=target["scope_id"] if body.scope_type == "team" else None
            ),
        )
    except Exception as exc:  # noqa: BLE001
        with contextlib.suppress(Exception):  # 事务可能已经坏了：先回滚，审计才写得进去
            await session.rollback()
        await skill_audit.record(
            "skill.scope.grant", session=session, actor=access.user.id, repo=repo, result=_outcome(exc),
            error=str(exc)[:200], **target,
        )
        await _fail(session, exc, "分享", org, skill_name)
    if before is not None and before != body.permission:
        # 改档位（可读 ↔ 可写）单独一类，审计页一眼能看出是谁把谁升成了可写
        await skill_audit.record(
            "skill.scope.permission", session=session, actor=access.user.id, repo=repo,
            previous_permission=before, **target,
        )
    else:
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
    repo, grant = await _require_owner(access, session, org, skill_name, fresh=True, action="scope.revoke")
    assert access.user is not None
    target = {"scope_type": scope_type, "scope_id": scope_id.strip().lower()}
    try:
        token = _admin_token()
        await skill_scopes.revoke(
            session, access.client, token, repo, scope_type=scope_type, scope_id=scope_id,
            still_allowed=lambda: skill_authz.still_allowed(session, access, grant, repo),
        )
    except Exception as exc:  # noqa: BLE001
        with contextlib.suppress(Exception):  # 事务可能已经坏了：先回滚，审计才写得进去
            await session.rollback()
        await skill_audit.record(
            "skill.scope.revoke", session=session, actor=access.user.id, repo=repo, result=_outcome(exc),
            error=str(exc)[:200], **target,
        )
        await _fail(session, exc, "撤回分享", org, skill_name)
    await skill_audit.record("skill.scope.revoke", session=session, actor=access.user.id, repo=repo, **target)


class TransferRequest(BaseModel):
    username: str = Field(min_length=1, max_length=40)  # 接手人的 bh 用户名


_CHANGED = "这个 skill 刚刚发生了变化，请刷新后重试"


async def _in_company_now(sub: str | None, repo: GiteaRepo) -> bool:
    """bo 说这个人此刻是仓库所在公司的在职成员。bo 答不上来时抛 DirectoryUnavailable。"""
    if not sub:
        return False
    m = await bo_directory.get_memberships_checked(sub, force=True)
    return bool(
        m is not None and m.status == "active" and m.org_id
        and gitea_service.company_org_slug(m.org_id).casefold() == repo.owner_login.casefold()
    )


async def _colleague(repo: GiteaRepo, username: str) -> tuple[str, str, str]:
    """接手人 → (bh user_id, Gitea 用户名, bo sub)。必须此刻是仓库所在公司的在职成员，bo 说了算。"""
    udb = get_user_db()
    uid = udb.find_user_id_by_username(username.strip())
    if uid is None:
        raise HTTPException(status_code=404, detail=f"用户不存在: {username}")
    gitea_name, sub = udb.get_gitea_username(uid), udb.get_provider_sub(uid)
    if not gitea_name or not sub:
        raise HTTPException(status_code=409, detail=f"用户 {username} 尚未登录过本系统，无法接手")
    if not bo_directory.directory_enabled():
        # ponytail: 没有目录就没法确认对方是哪家公司的，不猜
        raise HTTPException(status_code=503, detail="转让功能未启用")
    try:
        same = await _in_company_now(sub, repo)
    except DirectoryUnavailable:
        raise HTTPException(status_code=503, detail=skill_authz.UNAVAILABLE)
    if not same:
        raise HTTPException(status_code=400, detail="只能转让给本公司的同事")  # 留痕由调用方统一做
    return uid, gitea_name, sub


async def _step_down(access: SkillsAccess, token: str, repo: GiteaRepo, old_uid: str) -> str | None:
    """原 owner 交出 admin 位：还在这家公司就留作可写，已经不在了就整个拿掉。
    返回 "write" / "removed" / "skipped"（他没有 Gitea 账号）；做不成返回 None。

    做不成不算转让失败：登记已经改了，他的 admin 位不再算数。
    """
    udb = get_user_db()
    old_gitea = udb.get_gitea_username(old_uid)
    if not old_gitea:
        return "skipped"
    try:
        if await _in_company_now(udb.get_provider_sub(old_uid), repo):
            await access.client.add_collaborator(
                repo.owner_login, repo.name, old_gitea, permission="write", token=token
            )
            return "write"
        await access.client.remove_collaborator(repo.owner_login, repo.name, old_gitea, token=token)
        return "removed"
    except Exception:  # noqa: BLE001
        # bo 答不上来也落在这里：宁可先不动，不给一个可能已经离职的人续上权限
        logger.warning("转让后处理原 owner 的权限失败 %s/%s", repo.owner_login, repo.name, exc_info=True)
        return None


async def _drop_legacy_share(session: AsyncSession, repo: GiteaRepo, skill_name: str, uid: str) -> None:
    """接手人身上这个 skill 的老点对点分享记录不留：留着的话，日后撤那条分享会把
    他的协作者位（现在是 owner 的 admin 位）整个删掉。"""
    rows = (await session.exec(select(SkillShare).where(
        sa.func.lower(SkillShare.skill_org) == repo.owner_login.lower(),
        sa.func.lower(SkillShare.skill_name) == skill_name.lower(),
        SkillShare.recipient_user_id == uid,
    ))).all()
    for r in rows:
        await session.delete(r)
    if rows:
        await session.commit()


# 转让登记的 origin：``transfer:<原 owner>``，后面可跟 ``;pending:<uid>,<uid>``——降权没做成的前任们。
# 每次转让 / 修复都再试一遍，成了才从名单里去掉；不然 B→C 之后 A 那个没降下来的 admin 位就没人记得了。
def _former_owner(row: SkillOwner | None) -> str | None:
    if row is None or not row.origin.startswith("transfer:"):
        return None
    return row.origin.split(";", 1)[0].split(":", 1)[1] or None


def _pending_demotions(row: SkillOwner | None) -> list[str]:
    if row is None or ";pending:" not in row.origin:
        return []
    return [u for u in row.origin.split(";pending:", 1)[1].split(";", 1)[0].split(",") if u]


LEGACY_DONE = "transfer"  # 老 skill 的代行转让全部收尾完：没有前任、没有待降的——和 ``transfer:``（中断）区分开


def _write_grants(row: SkillOwner | None) -> list[str]:
    """bh 自己降成可写的前任们（转让之后留在公司的）。补偿要恢复直接授权时，这些人是 write。"""
    if row is None or ";write:" not in row.origin:
        return []
    return [u for u in row.origin.split(";write:", 1)[1].split(";", 1)[0].split(",") if u]


def _transfer_origin(former: str | None, pending: list[str], writers: list[str] = ()) -> str:
    if not former and not pending and not writers:
        return LEGACY_DONE
    out = f"transfer:{former or ''}"
    if pending:
        out += f";pending:{','.join(pending)}"
    if writers:
        out += f";write:{','.join(dict.fromkeys(writers))}"
    return out


async def _legacy_admins(access: SkillsAccess, token: str, repo: GiteaRepo, keep: str) -> tuple[list[str], list[str]]:
    """没登记 owner 的老 skill：创建者只是一个 admin 协作者，谁都不知道是谁。把仓库上除接手人之外
    所有 admin 协作者找出来——能对上 bh 用户的按 user_id 走正常降权（进待降名单），对不上的直接降成可写。

    permission 接口给的是有效权限（含团队）。公司 org 的团队都是 bo 投影的可读 / 可写团队（all、t-<id>
    及其 -rw），没有 admin 档的团队（Owners 只有 bo 的管理员账号），所以「直接协作者且有效 admin」在
    这里就是直接 admin。ponytail: 将来要是有 admin 档团队，这里得改成查团队成员。"""
    udb = get_user_db()
    uids: list[str] = []
    unmapped: list[str] = []
    for u in await access.client.list_collaborators(repo.owner_login, repo.name, token=token):
        if u.login.casefold() == keep.casefold():
            continue
        if await access.client.collaborator_permission(repo.owner_login, repo.name, u.login, token=token) != "admin":
            continue
        uid = udb.find_gitea_username_owner(u.login)
        (uids if uid else unmapped).append(uid or GITEA_PREFIX + u.login)
    return uids, unmapped


GITEA_PREFIX = "gitea:"  # 待降名单里对不上 bh 用户的老 admin 协作者（运维手加的），按 Gitea 用户名记


async def _demote_all(
    access: SkillsAccess, token: str, repo: GiteaRepo, users: list[str]
) -> tuple[list[str], list[str], list[str]]:
    """把这些前任逐个降下来，返回 (没做成的, 降成了可写的, 移除了的)。``gitea:<login>`` 的没法问 bo，直接降成可写。

    """
    left: list[str] = []
    wrote: list[str] = []
    removed: list[str] = []
    # 待处理的 skill（前任已离开公司）登记的是 departed:<他>：按他本人降——他已不在公司，会被移除
    for u in dict.fromkeys(skill_lifecycle.former_owner(x) or x for x in users):
        if u.startswith(GITEA_PREFIX):
            try:
                await access.client.add_collaborator(
                    repo.owner_login, repo.name, u[len(GITEA_PREFIX):], permission="write", token=token
                )
            except GiteaError:
                logger.warning("降老 admin 协作者失败 %s/%s → %s", repo.owner_login, repo.name, u, exc_info=True)
                left.append(u)
            continue
        outcome = await _step_down(access, token, repo, u)
        if outcome is None:
            left.append(u)
        elif outcome == "write":
            wrote.append(u)
        elif outcome == "removed":
            removed.append(u)
    return left, wrote, removed


async def _reconcile_writers(access: SkillsAccess, token: str, repo: GiteaRepo, writers: list[str]) -> list[str]:
    """以前降成可写的前任们：离职了就把 bh 给的 write 收回（没有别的地方会清它），返回收回了的。
    还在公司的不碰——他后来可能合法拿到了更高的权限，不能每次转让都把他压回 write。"""
    removed: list[str] = []
    udb = get_user_db()
    for u in dict.fromkeys(writers):
        gitea_name = udb.get_gitea_username(u)
        if not gitea_name:
            continue
        try:
            if not await _in_company_now(udb.get_provider_sub(u), repo):
                await access.client.remove_collaborator(repo.owner_login, repo.name, gitea_name, token=token)
                removed.append(u)
        except Exception:  # noqa: BLE001
            logger.warning("清理离职前任的 write 失败 %s/%s → %s", repo.owner_login, repo.name, u, exc_info=True)
    return removed


class _Done(Exception):
    """锁里提前做完了（修复路径），跳到最后的成功审计。"""


class _Persisted(Exception):
    """登记提交时报错但其实已生效：不补偿，接着收尾。"""


def _transfer_failed(exc: Exception, org: str, skill_name: str) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, DirectoryUnavailable):  # 锁里再问 bo 时它挂了：和锁外一样，是可重试的 503
        return HTTPException(status_code=503, detail=skill_authz.UNAVAILABLE)
    logger.error("转让失败 %s/%s", org, skill_name, exc_info=exc)
    if isinstance(exc, GiteaNotFound):
        return HTTPException(status_code=404, detail="这个 skill 或接手人已经不存在了")
    if isinstance(exc, GiteaError) and exc.status_code in (401, 403):
        return HTTPException(status_code=503, detail="转让功能暂不可用")  # admin token 失效 / 权限不够
    if isinstance(exc, GiteaError) and exc.status_code == 422:
        return HTTPException(status_code=400, detail="无法转让给这个用户")
    return HTTPException(status_code=500, detail="后端调用失败")


@router.put("/{org}/{skill_name}/owner", status_code=204)
async def transfer_owner(
    org: str,
    skill_name: str,
    body: TransferRequest,
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """把 skill 转让给同公司的另一个人。原 owner 还在公司就留作可写协作者；分享范围不变。"""
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    repo_name = gitea_service.to_gitea_repo(skill_name)
    try:
        repo = await access.client.get_repo(org, repo_name, token=access.token)
        if repo is None and (admin_token := await skill_authz.admin_read_token(access, org, fresh=True)):
            repo = await access.client.get_repo(org, repo_name, token=admin_token)  # 组织管理员代行没分享给他的
    except GiteaError:
        logger.exception("拉 repo 失败 %s/%s", org, skill_name)
        raise HTTPException(status_code=500, detail="后端调用失败")
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    # 只认登记的 owner：转让会用 admin token 写下一条登记，admin 协作者位不足以证明"这是我的"。
    # 没登记的老 skill 由组织管理员代行转让。
    assert access.user is not None
    try:
        grant = await skill_authz.require_company_owner(
            access, session, repo, fresh=True, to="转让", action="transfer",
            org_admin_too=True, recorded_only=True,
        )
    except HTTPException as exc:
        if exc.status_code == 503:  # bo 挂了：被拒的情况它自己记了，问不到的这里记
            await skill_audit.record(
                "skill.transfer", session=session, actor=access.user.id, repo=repo, result=skill_audit.FAILED,
                error=str(exc.detail)[:200], to=body.username.strip(),
            )
        raise
    name = gitea_service.from_gitea_repo(repo.name) or skill_name
    detail: dict = {"from": grant.owner, "to": body.username.strip()}
    try:
        # 接手人校验、取 admin token 都在留痕的范围里：查无此人、没登录过、目录不可用也记
        token = _admin_token()
        new_uid, new_gitea, new_sub = await _colleague(repo, body.username)
        detail["to_id"] = new_uid  # 审计页显示的是 to（用户名），id 另记一份
        async with skill_scopes.name_lock(repo.owner_login, repo.name):
            # 锁里重读：排队期间可能已经被转让、被删、被同名替换
            now = await access.client.get_repo(repo.owner_login, repo.name, token=token)
            # 发起人也在锁里再确认一次：排队期间 owner 可能已离职、代行的管理员可能已被撤了授权
            if now is None or now.id != repo.id or not await skill_authz.still_allowed(session, access, grant, repo):
                raise HTTPException(status_code=409, detail=_CHANGED)
            # 接手人同样：可能已离职或被停用（问不到 bo 就不做）
            if not await _in_company_now(new_sub, repo):
                raise HTTPException(status_code=400, detail="只能转让给本公司的同事")
            before = (await session.exec(select(SkillOwner).where(SkillOwner.repo_id == repo.id))).first()
            # 先读出来：record() 是原地改同一行，之后再看 before 就是新值了
            former_before, pending_before = _former_owner(before), _pending_demotions(before)
            writers_before = _write_grants(before)
            if grant.owner == new_uid:
                # 已经是登记的 owner：上一次转让在登记之后中断了（进程重启 / 请求取消），Gitea 那边
                # 可能没给上 admin 位、原 owner 可能没降。再来一次就是修复：登记里记着原 owner 是谁
                await access.client.add_collaborator(
                    repo.owner_login, repo.name, new_gitea, permission="admin", token=token
                )
                former = former_before
                detail.update(repair=True, **{"from": former})
                to_demote = [u for u in ([former] if former else []) + pending_before if u != new_uid]
                # 只有登记确实是「没登记 owner 的老 skill 被代行转让」（origin 是 transfer: 但没记前任）
                # 才重新找老 admin 协作者；正常建的（origin=org / migrate）转给自己就是一次空操作，
                # 不能把别的 admin 协作者当成待降的前任
                if before is not None and before.origin.startswith("transfer:") and not former and not pending_before and not writers_before:
                    uids, unmapped = await _legacy_admins(access, token, repo, new_gitea)
                    to_demote += [u for u in uids + unmapped if u != new_uid]
                pending, wrote, removed = await _demote_all(access, token, repo, to_demote)
                removed += await _reconcile_writers(access, token, repo, [u for u in writers_before if u != new_uid])
                demoted = not pending
                # 和正常转让一样：降成了就不再记前任，只留降失败的；降成可写的记下来（离职被移除的划掉）；
                # 登记有变化才重写
                new_origin = _transfer_origin(
                    former if former in pending else None, pending,
                    [u for u in [*writers_before, *wrote] if u != new_uid and u not in removed],
                )
                if before is None or new_origin != before.origin:
                    await skill_owners.record(session, repo.id, repo.owner_login, name, new_uid, new_origin)
                raise _Done
            # 先动 Gitea 再记账：中断在两者之间时，接手人多一个没登记的 admin 位，原 owner 仍是 owner，
            # 再转一次就接上了（给 admin 位幂等）；反过来（先记账）中断了原 owner 就再也过不了权限判定
            # 接手人之前是哪一档**直接**协作者（不是则 none）：给 admin 位失败又不确定有没有生效时，按这个
            # 原样恢复。Gitea 的 permission 接口给的是有效权限（含经团队拿到的），没有接口能读到直接授权
            # 是哪一档，所以按 bh 自己的账推：公司 org 里的直接授权只有 bh 会加——转让降下来的前任是
            # write，点对点分享出去的是 read；其余（运维手加的）按 read 恢复，宁可低不可高
            prior = "none"
            if await access.client.is_collaborator(repo.owner_login, repo.name, new_gitea, token=token):
                prior = "write" if new_uid in {former_before, *pending_before, *writers_before} else "read"
            # 没登记 owner 的老 skill（管理员代行）：创建者的 admin 位得找出来降掉，不然他还是管理员。
            # 在提交登记之前找、并写进待降名单——之后断在哪都还记得他们
            legacy: list[str] = []
            if grant.owner is None:
                uids, unmapped = await _legacy_admins(access, token, repo, new_gitea)
                legacy = uids + unmapped  # 两种都进待降名单，之后断在哪都记得
            try:
                try:
                    await access.client.add_collaborator(
                        repo.owner_login, repo.name, new_gitea, permission="admin", token=token
                    )
                    # 登记里带上原 owner：修复路径要靠它把原 owner 降下来
                    await skill_owners.record(
                        session, repo.id, repo.owner_login, name, new_uid,
                        # 前任们没降完的名单带着走；上一次记着的前任、老 skill 的 admin 协作者也先算进去，
                        # 降成了再从名单里去掉——否则这次提交和降权之间一中断，他们就没人记得了
                        _transfer_origin(
                            grant.owner,
                            [u for u in [former_before, *pending_before, *legacy] if u and u != new_uid],
                            [u for u in writers_before if u != new_uid],
                        ),
                    )
                except Exception:
                    with contextlib.suppress(Exception):
                        await session.rollback()
                    # 提交本身也可能"成了但响应丢了"（PG 断在 COMMIT 之后）：先看登记里现在是谁。
                    # 已经是接手人 → 转让其实成立了，不能把他的 admin 位收回去，照常收尾
                    persisted = False
                    try:
                        persisted = await skill_owners.owner_of(session, repo.id) == new_uid
                    except Exception:  # noqa: BLE001
                        with contextlib.suppress(Exception):
                            await session.rollback()
                        # 连是不是记上了都问不到：什么都不动（多一个 admin 位比误收回更好补），让用户稍后再试
                        raise HTTPException(status_code=503, detail=skill_authz.UNAVAILABLE)
                    if persisted:
                        logger.warning("转让的登记提交时报错但已生效 %s/%s → %s，照常收尾", org, skill_name, new_uid)
                        raise _Persisted
                    # 给 admin 位超时 / 断线（Gitea 可能已经给了）或账没记上：把 admin 位收回——之前不是
                    # 协作者的直接移除；之前是的恢复成原来那一档
                    try:
                        if prior in ("read", "write", "admin"):  # 恢复成原来那一档
                            await access.client.add_collaborator(
                                repo.owner_login, repo.name, new_gitea, permission=prior, token=token
                            )
                        else:
                            await access.client.remove_collaborator(repo.owner_login, repo.name, new_gitea, token=token)
                    except Exception:  # noqa: BLE001
                        logger.error("转让失败且无法确认接手人在 Gitea 的权限 %s/%s → %s", org, skill_name, new_gitea, exc_info=True)
                        detail["gitea_permission_unknown"] = True
                    raise
            except _Persisted:
                pass  # 登记已经是接手人：接着收尾
            # 登记和 admin 位都已经给了，转让已经成立：后面的收尾做不成不算失败（原 owner 已经
            # 不能重试了），记在审计里。留下的老分享行也伤不到新 owner：撤销那边会核对他是不是 owner
            try:
                await _drop_legacy_share(session, repo, name, new_uid)
            except Exception:  # noqa: BLE001
                logger.warning("转让后清理接手人的老分享记录失败 %s/%s", org, skill_name, exc_info=True)
                with contextlib.suppress(Exception):
                    await session.rollback()
                detail["legacy_share_kept"] = True
            # 降原 owner，顺带再试一遍以前没降成的前任；还没成的记回登记里
            # 降权名单：原 owner、上一次转让记着的前任（A→B 在降 A 之前中断，B→C 时才有机会补）、
            # 以前没降成的。接手人自己不在名单里：B→A 时 A 在名单上，刚给的 admin 位不能又降回去
            candidates = [grant.owner, former_before, *pending_before, *legacy]
            pending, wrote, removed = await _demote_all(access, token, repo, [u for u in candidates if u and u != new_uid])
            # 以前降成可写的前任：离职了就收回 write；还在公司的不碰
            removed += await _reconcile_writers(access, token, repo, [u for u in writers_before if u != new_uid])
            demoted = not pending
            if pending:
                detail["pending_demotions"] = pending
            # bh 降成可写的人记着（接手人自己不算，离职被移除的划掉）：将来转回给他、记账又失败时，
            # 补偿才知道该恢复 write
            writers = [u for u in [*writers_before, *wrote] if u != new_uid and u not in removed]
            # 原 owner 降成了就不再记他：不然下次转让又把他当没做完的前任降一遍（他后来合法拿到的
            # admin 位会被降掉）。没降成的都在 pending 里。这一笔写不上就不能报成功——留着旧标记，
            # 下次修复会把刚降完的人再降一遍；多试几次，还不行就让用户稍后再来一次（走修复路径）
            final_origin = _transfer_origin(grant.owner if grant.owner in pending else None, pending, writers)
            for attempt in (1, 2, 3):
                try:
                    await skill_owners.record(session, repo.id, repo.owner_login, name, new_uid, final_origin)
                    break
                except Exception:  # noqa: BLE001
                    logger.warning("转让后重写待降名单失败（第 %d 次）%s/%s", attempt, org, skill_name, exc_info=True)
                    with contextlib.suppress(Exception):
                        await session.rollback()
            else:
                detail["marker_stale"] = True
                raise HTTPException(status_code=503, detail="转让已完成，但状态没有记全，请稍后再操作一次")
    except _Done:
        pass
    except Exception as exc:  # noqa: BLE001
        with contextlib.suppress(Exception):
            await session.rollback()
        failed = _transfer_failed(exc, org, skill_name)
        await skill_audit.record(
            "skill.transfer", session=session, actor=access.user.id, repo=repo, on_behalf=grant.on_behalf,
            result=skill_audit.DENIED if failed.status_code < 500 else skill_audit.FAILED,
            error=str(getattr(exc, "detail", exc))[:200], **detail,
        )
        raise failed
    await skill_audit.record(
        "skill.transfer", session=session, actor=access.user.id, repo=repo, on_behalf=grant.on_behalf, demoted=demoted, **detail,
    )

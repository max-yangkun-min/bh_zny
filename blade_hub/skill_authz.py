"""公司名下 skill 的"谁说了算"：owner 判定 + 此刻是否仍是这家公司的在职成员。

分享、删除共用这一处。"此刻"以 bo 为准，不以令牌为准：令牌在有效期内不会变，
人可能已经调走或被停用。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from fastapi import HTTPException
from sqlmodel.ext.asyncio.session import AsyncSession

from . import skill_audit, skill_owners
from .auth import bo_authz, bo_directory
from .auth.bo_directory import DirectoryUnavailable, Memberships
from .auth.db import get_user_db
from .config import settings
from .gitea import service as gitea_service
from .gitea.access import SkillsAccess
from .gitea.models import GiteaRepo

logger = logging.getLogger(__name__)

UNAVAILABLE = "暂时无法确认你的组织信息，请稍后再试"


@dataclass(frozen=True, slots=True)
class Grant:
    """放行的依据。on_behalf = 他不是 owner，是以本公司组织管理员的身份代行。"""

    member: Memberships | None
    on_behalf: bool = False
    owner: str | None = None  # 判定那一刻登记的 owner；动手前在锁里再对一次（转让会改它）


async def admin_read_token(access: SkillsAccess, org: str, *, fresh: bool = False) -> str | None:
    """本公司的组织管理员读本公司 skill 用的 token。没分享给他的仓库他自己的 PAT 看不见，
    而代行转让 / 删除的入口就在那个详情页上。只读查不到授权时不提权，改动入口返回 503。"""
    if not settings.gitea_admin_token or not _belongs_to(access.tenant.org_id, org):
        return None
    allowed = await _current_company_admin(access, org, fresh=fresh)
    if allowed is not None:
        return settings.gitea_admin_token if allowed else None
    if not access.tenant.is_org_admin:
        return None
    try:
        m = await member(access, fresh=fresh, stale_ok=False)
    except HTTPException as exc:
        if exc.status_code == 503:  # 只有 fresh=True 会走到：改动入口要明说是暂时问不到
            raise
        return None  # 账号已停用 / 认不出身份：不提权，按读不到处理
    if m is None and bo_directory.directory_enabled():
        return None
    # 人已经调去别家公司、令牌还没过期：不算（同 require_org_admin / require_company_owner）
    if m is not None and not _belongs_to(m.org_id, org):
        return None
    return settings.gitea_admin_token if _legacy_org_admin_of(access, m, org) else None


async def member(access: SkillsAccess, *, fresh: bool, stale_ok: bool = True) -> Memberships | None:
    """bo 里此刻的我。返回 None = 没有 bo 的答复可用，调用方退回只信令牌。

    fresh=True 用于改动：强制问 bo，问不到就 503，不拿旧答案放行。
    fresh=False 用于只读展示：可用缓存；bo 答不上来时返回 None，不拦只读。
    stale_ok=False：fresh=False 时不沿用 bo 故障期间留下的旧答复，只认 TTL 内的有效答复。
    bo 明确说没有这个人 / 已停用 → 403。
    """
    if not bo_directory.directory_enabled():
        return None
    assert access.user is not None
    sub = get_user_db().get_provider_sub(access.user.id)
    if not sub:
        raise HTTPException(status_code=403, detail="无法确认你的身份")
    try:
        m = await bo_directory.get_memberships_checked(sub, force=fresh, stale_ok=stale_ok)
    except DirectoryUnavailable:
        if fresh:
            raise HTTPException(status_code=503, detail=UNAVAILABLE)
        return None
    if m is None or m.status != "active":
        raise HTTPException(status_code=403, detail="你的账号当前不可用")
    return m


async def require_company_owner(
    access: SkillsAccess, session: AsyncSession, repo: GiteaRepo, *, fresh: bool, to: str, action: str,
    org_admin_too: bool = False, recorded_only: bool = False,
) -> Grant:
    """确认调用者是这个公司 skill 的 owner 且仍在这家公司。

    ``to`` 是给人看的动作名，拼进提示里；``action`` 是审计里的动作名（如 ``delete``）。
    被拒的尝试在这里记审计；放行后的动作由调用方在做完时记（那时才知道成没成）。

    org_admin_too：允许本公司管理员代行 owner。bo 实时确认动作权限，旧版 bo 沿用令牌与目录判定。
    recorded_only：只认登记在 skill_owners 里的 owner，不退回 admin 协作者位。用于
    会动用 admin token 的破坏性动作——admin 位除了创建者，被手工加成 admin 协作者、
    或在 admin 级团队里的人也有，不足以证明"这是我建的"。
    """
    assert access.user is not None
    if not gitea_service.is_company_org(repo.owner_login):
        raise HTTPException(status_code=400, detail="只有公司名下的 skill 才能这样操作")

    try:
        m = await member(access, fresh=fresh)
    except HTTPException as exc:
        if exc.status_code == 403:  # 身份对不上 / 账号已停用：正是最该留痕的那种被拒
            await skill_audit.record(
                f"skill.{action}", session=session, actor=access.user.id, repo=repo, result=skill_audit.DENIED, reason="identity"
            )
        raise
    # 令牌和 bo 都得说他在这家公司：令牌过期前人可能已经调走，bo 才是现在时
    if not _belongs_to(access.tenant.org_id, repo.owner_login) or (
        m is not None and not _belongs_to(m.org_id, repo.owner_login)
    ):
        await skill_audit.record(
            f"skill.{action}", session=session, actor=access.user.id, repo=repo, result=skill_audit.DENIED, reason="not_in_company"
        )
        raise HTTPException(status_code=403, detail="你不在这个 skill 所属的公司")
    owner = await skill_owners.owner_of(session, repo.id)
    if owner is None:
        # 没登记的（表上线前建的）：退回 admin 协作者位——除非调用方只认登记
        is_owner = not recorded_only and bool(repo.permissions and repo.permissions.admin)
    else:
        is_owner = owner == access.user.id
    if is_owner:
        return Grant(m, owner=owner)
    if org_admin_too and await is_org_admin_of(access, m, repo.owner_login, fresh=fresh):
        return Grant(m, on_behalf=True, owner=owner)
    await skill_audit.record(
        f"skill.{action}", session=session, actor=access.user.id, repo=repo, result=skill_audit.DENIED, reason="not_owner"
    )
    raise HTTPException(status_code=403, detail=f"只有 owner 可以{to}")


def _belongs_to(org_id: str | None, company_org: str) -> bool:
    return bool(org_id) and gitea_service.company_org_slug(org_id).casefold() == company_org.casefold()


async def _current_company_admin(
    access: SkillsAccess, company_org: str, *, fresh: bool, m: Memberships | None = None,
) -> bool | None:
    org_id = access.tenant.org_id
    if not _belongs_to(org_id, company_org):
        return False
    allowed = await bo_authz.can(
        access, bo_authz.COMPANY_SKILL, {"type": "org", "pool_id": access.tenant.pool_id or "", "org_id": org_id or ""},
        fresh=fresh,
    )
    if not allowed:
        return allowed
    try:
        # 写路径可以复用本次已强制查询的归属；展示只接受仍在 TTL 内的成功答复。
        if m is None or not fresh:
            m = await member(access, fresh=fresh, stale_ok=False)
    except HTTPException as exc:
        if exc.status_code == 503:
            raise
        return False
    if m is None:
        if fresh:
            raise HTTPException(status_code=503, detail=UNAVAILABLE)
        return False
    return _belongs_to(m.org_id, company_org) and m.pool_id.casefold() == (access.tenant.pool_id or "").casefold()


def _legacy_org_admin_of(access: SkillsAccess, m: Memberships | None, company_org: str) -> bool:
    if not access.tenant.is_org_admin:
        return False
    if m is None:
        return True
    return any(
        a.role == "org_admin" and a.scope_type == "org"
        and gitea_service.company_org_slug(a.scope_id).casefold() == company_org.casefold()
        for a in m.assignments
    )


async def is_org_admin_of(
    access: SkillsAccess, m: Memberships | None, company_org: str, *, fresh: bool,
) -> bool:
    allowed = await _current_company_admin(access, company_org, fresh=fresh, m=m)
    return _legacy_org_admin_of(access, m, company_org) if allowed is None else allowed


async def show_company_admin(access: SkillsAccess, company_org: str) -> bool:
    allowed = await _current_company_admin(access, company_org, fresh=False)
    return access.tenant.is_org_admin if allowed is None else allowed


async def require_org_admin(access: SkillsAccess, *, fresh: bool) -> str:
    """确认调用者是自己公司的组织管理员，返回公司的 Gitea org 名。不是 → 403。"""
    org_id = access.tenant.org_id
    if not org_id:
        raise HTTPException(status_code=403, detail="只有组织管理员可以查看")
    company = gitea_service.company_org_slug(org_id)
    allowed = await _current_company_admin(access, company, fresh=fresh)
    if allowed is None:
        m = await member(access, fresh=fresh)
        if m is not None and not _belongs_to(m.org_id, company):
            raise HTTPException(status_code=403, detail="你已不在这家公司")
        allowed = _legacy_org_admin_of(access, m, company)
    if not allowed:
        raise HTTPException(status_code=403, detail="只有组织管理员可以查看")
    return company


async def still_owned_by(session: AsyncSession, repo_id: int, grant: Grant) -> bool:
    """在按名字的锁里调：登记的 owner 还是判权限时看到的那个（排队期间没被转让走）。"""
    return await skill_owners.owner_of(session, repo_id) == grant.owner


async def still_allowed(
    session: AsyncSession, access: SkillsAccess, grant: Grant, repo: GiteaRepo, *, team: str | None = None
) -> bool:
    """在按名字的锁里调：权限是在锁外判的，排队期间 skill 可能已转让、发起人可能已离职或被撤了授权。

    owner 变了返回 False（调用方按"刚刚发生了变化"处理）；发起人不合格、已不在目标 Team 里直接抛 403 / 503。
    """
    if not await still_owned_by(session, repo.id, grant):
        return False
    m = await member(access, fresh=True)  # 账号停用 → 403，bo 挂了 → 503
    company = repo.owner_login.casefold()
    if m is not None and not _belongs_to(m.org_id, company):
        raise HTTPException(status_code=403, detail="你不在这个 skill 所属的公司")
    if grant.on_behalf and not await is_org_admin_of(access, m, repo.owner_login, fresh=True):
        raise HTTPException(status_code=403, detail="你已不是这家公司的组织管理员")
    # 分享到 Team：排队期间他可能已经退出了那个 Team
    if team is not None and m is not None and team.lower() not in {t.id.lower() for t in m.teams if t.kind == "team"}:
        raise HTTPException(status_code=403, detail="只能分享到你所在的 Team")
    return True

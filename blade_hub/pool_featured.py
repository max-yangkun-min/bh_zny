"""渠道精选由谁管：本渠道的渠道管理员和超管（设计稿 §7）。

精选仓库在 bo 投影的 ``pool-<渠道>`` org 里。渠道管理员在它的 curators 团队（write），改内容、
改分类靠自己的 PAT 就行；但建仓库、删仓库、开关预装要 org 级权限，由 bh 判定后用 admin token
代做——和组织管理员代行公司 skill 同一个思路：令牌说他是渠道管理员还不够，改动前 bo 也得确认。
"""

from __future__ import annotations

import logging
import time

from fastapi import HTTPException

from . import skill_authz
from .config import settings
from .gitea import service as gitea_service
from .gitea.access import SkillsAccess
from .gitea.errors import GiteaError

logger = logging.getLogger(__name__)


_projected: dict[str, tuple[bool, float]] = {}
_PROJECTED_TTL = 600.0


async def projected_pool_org(access: SkillsAccess) -> str | None:
    """调用者渠道的精选 org，且确认是 bo 投影出来的；否则 None。动用 admin token 写它之前必须过这一关。

    private 不够：可见性是建 org 的人自己选的，前缀保留上线（#295）之前就可能有人自建了私有的同名 org。
    bo 用 Gitea 站点管理员账号建 org，Owners 团队里只有站点管理员；用户自建的，Owners 里是他自己。
    查不到一律按"不是"（fail closed）。按 org 缓存十分钟：org 的 Owners 不会频繁变。
    """
    slug = await gitea_service.resolve_pool_org(access.client, settings.gitea_admin_token, access.tenant.pool_id)
    if slug is None:
        return None
    key, now = slug.casefold(), time.monotonic()
    hit = _projected.get(key)
    if hit is None or now - hit[1] >= _PROJECTED_TTL:
        try:
            team = await access.client.find_team_id(slug, "Owners", token=settings.gitea_admin_token)
            owners = await access.client.list_team_members(team, token=settings.gitea_admin_token) if team else []
            ok = bool(owners) and all(o.is_admin for o in owners)
        except GiteaError:
            logger.warning("核对渠道 org %s 的 Owners 失败，按非 bo 投影处理", slug, exc_info=True)
            return None  # 不缓存失败：下次再查
        if not ok:
            logger.warning("Gitea org %s 的 Owners 里有非站点管理员，不是 bo 投影的，不提权", slug)
        _projected[key] = hit = (ok, now)
    return slug if hit[0] else None


def own_pool_org(access: SkillsAccess) -> str | None:
    """调用者所在渠道的精选 org 名（不查 Gitea 是否已投影）。"""
    pool_id = access.tenant.pool_id
    return gitea_service.pool_org_slug(pool_id) if pool_id else None


def _claims_curator(access: SkillsAccess) -> bool:
    return access.can_write and bool(access.tenant.pool_id) and (access.tenant.is_pool_admin or access.is_admin)


async def is_curator(access: SkillsAccess, org: str | None = None, *, fresh: bool) -> bool:
    """调用者此刻能否管 ``org``（缺省 = 自己渠道）的精选。只认自己所在的渠道。

    fresh=False 给展示（亮不亮按钮）：bo 答不上来就按令牌；fresh=True 给改动：问不到 bo 抛 503。
    没配 admin token 一律 False——代做的那几步做不了，别亮出点了必失败的按钮。
    """
    pool_org = own_pool_org(access)
    if not settings.gitea_admin_token or not pool_org or not _claims_curator(access):
        return False
    if org is not None and org.casefold() != pool_org.casefold():
        return False
    try:
        m = await skill_authz.member(access, fresh=fresh, stale_ok=not fresh)
    except HTTPException as exc:
        if exc.status_code == 503:
            raise
        return False  # 账号停用 / 认不出身份
    if m is None:
        # 目录启用却没有答复（只读路径 bo 故障）：按令牌亮按钮，真改动时 fresh 会再问
        return True
    if (m.pool_id or "").casefold() != (access.tenant.pool_id or "").casefold():
        return False  # 已经换了渠道，令牌还没过期
    if access.is_admin:
        return True
    return any(
        a.role == "pool_admin" and a.scope_type == "pool" and a.scope_id.casefold() == m.pool_id.casefold()
        for a in m.assignments
    )


async def require_curator(access: SkillsAccess, org: str | None = None) -> str:
    """改动入口用：确认能管，返回渠道精选 org 名。不能 → 403。"""
    if not await is_curator(access, org, fresh=True):
        raise HTTPException(status_code=403, detail="只有本渠道的渠道管理员可以管理精选")
    pool_org = own_pool_org(access)
    assert pool_org is not None
    # bo 投影出来才算：同名的用户自建 org 不是渠道精选
    if await projected_pool_org(access) is None:
        raise HTTPException(status_code=409, detail="本渠道的精选库还没有建好，请稍后再试")
    return pool_org

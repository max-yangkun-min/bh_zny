"""渠道精选由谁管：本渠道的渠道管理员；平台管理员可以管任意渠道（设计稿 §7）。

精选仓库在 bo 投影的 ``pool-<渠道>`` org 里。渠道管理员在它的 curators 团队（write），改内容、
改分类靠自己的 PAT 就行；但建仓库、删仓库、开关预装要 org 级权限，由 bh 判定后用 admin token
代做——和组织管理员代行公司 skill 同一个思路：令牌说他是渠道管理员还不够，改动前 bo 也得确认。
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

from fastapi import HTTPException

from . import skill_authz
from .auth import bo_authz, bo_directory
from .config import settings
from .gitea import service as gitea_service
from .gitea.access import SkillsAccess
from .gitea.errors import GiteaError

logger = logging.getLogger(__name__)


_projected: dict[str, tuple[bool, float]] = {}
_PROJECTED_TTL = 600.0


async def projected_pool_org(access: SkillsAccess, org: str | None = None) -> str | None:
    """``org``（缺省 = 调用者自己渠道）的精选 org，且确认是 bo 投影出来的；否则 None。
    动用 admin token 读写它之前必须过这一关。

    private 不够：可见性是建 org 的人自己选的，前缀保留上线（#295）之前就可能有人自建了私有的同名 org。
    bo 用 Gitea 站点管理员账号建 org，Owners 团队里只有站点管理员；用户自建的，Owners 里是他自己。
    查不到一律按"不是"（fail closed）。按 org 缓存十分钟：org 的 Owners 不会频繁变。
    """
    own = own_pool_org(access)
    if org is None or (own is not None and org.casefold() == own.casefold()):
        slug = await gitea_service.resolve_pool_org(access.client, settings.gitea_admin_token, access.tenant.pool_id)
    else:
        slug = await _private_pool_org(access, org)
    if slug is None:
        return None
    return slug if await _owned_by_site_admins(access, slug) else None


async def _private_pool_org(access: SkillsAccess, org: str) -> str | None:
    """别的渠道的精选 org（平台管理员切渠道用）：名字得是 ``pool-`` 前缀、Gitea 里存在且 private。
    返回 Gitea 的拼写。查不到 / 查询失败 → None。"""
    if not gitea_service.is_pool_org(org) or not settings.gitea_admin_token:
        return None
    try:
        info = await access.client.get_org(org, token=settings.gitea_admin_token)
    except GiteaError:
        logger.warning("查渠道 org %s 失败，本次按未投影处理", org, exc_info=True)
        return None
    if info is None or info.visibility != "private" or not gitea_service.is_pool_org(info.username):
        return None
    return info.username


async def _owned_by_site_admins(access: SkillsAccess, slug: str) -> bool:
    key, now = slug.casefold(), time.monotonic()
    hit = _projected.get(key)
    if hit is None or now - hit[1] >= _PROJECTED_TTL:
        try:
            team = await access.client.find_team_id(slug, "Owners", token=settings.gitea_admin_token)
            owners = await access.client.list_team_members(team, token=settings.gitea_admin_token) if team else []
            ok = bool(owners) and all(o.is_admin for o in owners)
        except GiteaError:
            logger.warning("核对渠道 org %s 的 Owners 失败，按非 bo 投影处理", slug, exc_info=True)
            return False  # 不缓存失败：下次再查
        if not ok:
            logger.warning("Gitea org %s 的 Owners 里有非站点管理员，不是 bo 投影的，不提权", slug)
        _projected[key] = hit = (ok, now)
    return hit[0]


def own_pool_org(access: SkillsAccess) -> str | None:
    """调用者所在渠道的精选 org 名（不查 Gitea 是否已投影）。"""
    pool_id = access.tenant.pool_id
    return gitea_service.pool_org_slug(pool_id) if pool_id else None


def is_platform_curator(access: SkillsAccess) -> bool:
    """平台管理员：可以切换渠道、管任意渠道的精选。只按令牌判（给展示用）；真动手走 is_curator。"""
    return bool(settings.gitea_admin_token and access.can_write and access.tenant.pool_id and access.is_admin)


def is_own_pool(access: SkillsAccess, org: str | None) -> bool:
    """``org`` 就是调用者自己渠道的精选 org（None 也算：缺省即自己渠道）。"""
    own = own_pool_org(access)
    return org is None or (own is not None and org.casefold() == own.casefold())


async def current_platform_curator(access: SkillsAccess) -> bool:
    """跨渠道提权只认 bo 此刻的平台角色；目录不可用时不退回信令牌。"""
    if not is_platform_curator(access):
        return False
    if access.user is None:
        return False
    sub = skill_authz.get_user_db().get_provider_sub(access.user.id)
    if not sub:
        return False
    try:
        return await bo_directory.is_platform_admin(sub, access.tenant.pool_id or "")
    except bo_directory.DirectoryUnavailable:
        raise HTTPException(status_code=503, detail="暂时无法确认你的平台管理员身份，请稍后再试")


async def is_curator(access: SkillsAccess, org: str | None = None, *, fresh: bool) -> bool:
    """调用者此刻能否管 ``org``（缺省 = 自己渠道）的精选。渠道管理员只认自己所在的渠道；
    平台管理员可以管任意渠道的（``org`` 得是 ``pool-`` 前缀，是不是 bo 投影的由 projected_pool_org 另判）。

    自己渠道 fresh=False 给展示，bo 答不上来时不提权。fresh=True 给改动，问不到 bo 抛 503。
    别的渠道始终强制刷新平台角色，bo 问不到抛 503；角色缺失时拒绝跨渠道。
    没配 admin token 一律 False——代做的那几步做不了，别亮出点了必失败的按钮。
    """
    pool_id = access.tenant.pool_id
    if not settings.gitea_admin_token or not pool_id or not access.can_write:
        return False
    if not is_own_pool(access, org):
        # 别的渠道：只对平台管理员放开；渠道管理员的授权只落在自己渠道上
        if not access.is_admin or org is None or not gitea_service.is_pool_org(org):
            return False
        # 包括归档列表这类 fresh=False 的调用：每次跨渠道访问都刷新角色，不能沿用缓存。
        return await current_platform_curator(access)
    allowed = await bo_authz.can(access, bo_authz.POOL_FEATURED, {"type": "pool", "pool_id": pool_id}, fresh=fresh)
    if allowed is False or (allowed is None and not (access.tenant.is_pool_admin or access.is_admin)):
        return False
    try:
        m = await skill_authz.member(access, fresh=fresh, stale_ok=allowed is None and not fresh)
    except HTTPException as exc:
        if exc.status_code == 503:
            raise
        return False  # 账号停用 / 认不出身份
    if m is None:
        if allowed is not None and fresh:
            raise HTTPException(status_code=503, detail=skill_authz.UNAVAILABLE)
        return allowed is None
    if m.pool_id.casefold() != pool_id.casefold():
        return False  # 已经换了渠道，令牌还没过期
    if allowed or access.is_admin:
        return True
    return any(
        a.role == "pool_admin" and a.scope_type == "pool" and a.scope_id.casefold() == m.pool_id.casefold()
        for a in m.assignments
    )


async def can_manage_archived(access: SkillsAccess, org: str, *, fresh: bool) -> bool:
    """已归档的精选能不能看 / 恢复：能管这个渠道的精选才行。别的渠道（平台管理员）还得确认 ``org``
    是 bo 投影的渠道 org——恢复是拿 admin token 把仓库转回去，前缀保留之前有人自建的同名 ``pool-*``
    org 留下的归档不能借平台管理员这条路动。自己渠道的照旧，不另加条件。"""
    if not await is_curator(access, org, fresh=fresh):
        return False
    return is_own_pool(access, org) or await projected_pool_org(access, org) is not None


async def require_curator_permission(access: SkillsAccess, org: str | None) -> None:
    if not await is_curator(access, org, fresh=True):
        raise HTTPException(status_code=403, detail="只有本渠道的渠道管理员可以管理精选")


async def require_curator(access: SkillsAccess, org: str | None = None) -> str:
    """改动入口用：确认能管 ``org``（缺省 = 自己渠道），返回已投影的渠道精选 org 名。"""
    await require_curator_permission(access, org)
    # bo 投影出来才算：同名的用户自建 org 不是渠道精选
    pool_org = await projected_pool_org(access, org)
    if pool_org is None:
        which = "本渠道" if is_own_pool(access, org) else "这个渠道"
        raise HTTPException(status_code=409, detail=f"{which}的精选库还没有建好，请稍后再试")
    return pool_org


async def admin_read_token(access: SkillsAccess, org: str, *, fresh: bool = False) -> str | None:
    """平台管理员读**别的渠道**精选用的 token：他不在那个渠道里，自己的 PAT 看不见，而删除、改分类、
    开关预装的入口在详情页上。自己渠道的不换（他本来就读得到）；不是 bo 投影的渠道 org 不换。

    每次都强制确认 bo 当前平台角色，不用缓存或令牌兜底。
    fresh=True 给改动入口，问不到 bo 抛 503；只读问不到则不提权。"""
    if is_own_pool(access, org) or not gitea_service.is_pool_org(org) or not is_platform_curator(access):
        return None
    try:
        allowed = await current_platform_curator(access)
    except HTTPException as exc:
        if exc.status_code == 503 and fresh:
            raise
        return None
    if not allowed:
        return None
    return settings.gitea_admin_token if await projected_pool_org(access, org) else None


@dataclass(frozen=True, slots=True)
class PoolRef:
    pool_org: str      # Gitea org 名：pool-<渠道 id>
    pool_id: str
    display_name: str
    ready: bool        # 精选库已由 bo 投影出来
    own: bool          # 调用者自己所在的渠道


async def manageable_pools(access: SkillsAccess, *, others: bool = True) -> list[PoolRef]:
    """有本渠道动作权限时列出本渠道，即使库尚未投影。平台管理员还可列出已投影的其他渠道。
    自己的排最前，其余按显示名。
    ``others=False``：只给自己的（调用方没能向 bo 确认身份时用）。

    渠道显示名取 Gitea 里 ``pool-*`` org 的 full_name（bo 投影时写的）：bo 的服务间目录接口
    没有"列出渠道"，不为这个去改 bo。
    """
    own = own_pool_org(access)
    if own is None:
        return []
    out = []
    if await is_curator(access, fresh=False):
        own_ready = await projected_pool_org(access)
        own_name = ""
        if own_ready:
            try:
                info = await access.client.get_org(own_ready, token=settings.gitea_admin_token)
                own_name = (info.full_name if info else "") or ""
            except GiteaError:
                pass
        pool_id = access.tenant.pool_id or ""
        out.append(PoolRef(own_ready or own, pool_id, own_name or pool_id, bool(own_ready), True))
    if not others or not is_platform_curator(access):
        return out
    others: list[PoolRef] = []
    limit = asyncio.Semaphore(4)

    async def checked_option(o) -> PoolRef | None:
        if (not gitea_service.is_pool_org(o.username) or o.username.casefold() == own.casefold()
                or o.visibility != "private"):
            return None
        async with limit:
            if not await _owned_by_site_admins(access, o.username):
                return None
        pid = o.username[len(gitea_service.POOL_ORG_PREFIX):]
        return PoolRef(o.username, pid, o.full_name or pid, True, False)

    page = 1
    while page <= 20:  # 20 页 × 50：org 再多也不会把这一个请求拖死
        try:
            batch = await access.client.list_all_orgs_page(token=settings.gitea_admin_token, page=page, limit=50)
        except GiteaError:
            logger.warning("列渠道 org 失败，只返回已取到的", exc_info=True)
            break
        options = await asyncio.gather(*(checked_option(o) for o in batch))
        others.extend(o for o in options if o is not None)
        if len(batch) < 50:
            break
        page += 1
    return out + sorted(others, key=lambda p: p.display_name)

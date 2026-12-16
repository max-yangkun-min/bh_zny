"""Gitea 访问上下文 + 仓库列举 / 写入——skill、solution、软件工厂模板共用。

原先长在 `routers/skills.py` 里，只有 skill 用。抽出来是因为模板要的是**同一套**
「用调用者自己的 PAT 问 Gitea，让 Gitea 判权」——各写一份必然分叉。

本模块不含任何资源类型语义：repo 前缀（`skill--` / `solution--` / `template--`）过滤、
DTO 映射一律留给调用方。这里只回答三件事——你是谁、你带什么 token、你能列到哪些 repo。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from fastapi import Depends, HTTPException, Request

from ..auth.bo_authz import request_read_checks
from ..auth.db import User, get_user_db
from ..auth.deps import _resolve_current_user
from ..config import settings
from . import service as gitea_service
from .client import GiteaClient
from .crypto import decrypt_pat
from .errors import GiteaError, GiteaNotFound
from .models import GiteaRepo
from .runtime import get_gitea_client

if TYPE_CHECKING:
    from ..auth.bo_authz import ReadChecks

logger = logging.getLogger(__name__)

_MAX_LIST_PAGES = 40
_LIST_PAGE_SIZE = 50


@dataclass(frozen=True, slots=True)
class Tenant:
    """调用者的租户身份，全部来自 bo 令牌（docs/BH重构设计-skill权限 §8）。

    pool_id 是渠道（行业），org_id 是组织（公司）。两个都为 None 表示令牌里没有这些
    字段（老 bo、关认证、本地模式），调用方应按"无租户"处理，退回今天的行为。
    org_id 为空串表示有令牌但未归属组织（个人用户）。
    """

    pool_id: str | None = None
    org_id: str | None = None
    is_pool_admin: bool = False  # 本渠道的渠道管理员
    is_org_admin: bool = False   # 本组织的组织管理员

    @property
    def has_org(self) -> bool:
        return bool(self.org_id)


def tenant_from_claims(claims: object | None) -> Tenant:
    """从 CasdoorClaims 抽租户身份。管理员身份只认落在自己所在渠道/组织上的授权。"""
    if claims is None:
        return Tenant()
    pool_id = getattr(claims, "pool_id", None)
    org_id = getattr(claims, "org_id", None)
    is_pool_admin = is_org_admin = False
    for a in getattr(claims, "assignments", None) or []:
        role, scope_type, scope_id = (
            getattr(a, "role", None), getattr(a, "scope_type", None), getattr(a, "scope_id", None)
        )
        if role == "pool_admin" and scope_type == "pool" and pool_id and scope_id == pool_id:
            is_pool_admin = True
        if role == "org_admin" and scope_type == "org" and org_id and scope_id == org_id:
            is_org_admin = True
    return Tenant(pool_id=pool_id, org_id=org_id, is_pool_admin=is_pool_admin, is_org_admin=is_org_admin)


@dataclass(frozen=True, slots=True)
class SkillsAccess:
    """访问上下文：要么是登录用户带自己的 PAT，要么匿名带 admin token。"""

    client: GiteaClient
    token: str
    user: User | None
    gitea_username: str | None  # None = 匿名，或已登录但 PAT 未配发
    is_admin: bool = False       # 旧版 bo 的管理员声明，仅供兼容回退
    tenant: Tenant = Tenant()    # 渠道 / 组织 / 管理员身份；匿名或无租户时全空
    user_token: str | None = field(default=None, repr=False)
    authz_read_checks: ReadChecks | None = field(default=None, repr=False, compare=False)

    @property
    def is_authenticated(self) -> bool:
        return self.user is not None

    @property
    def can_write(self) -> bool:
        """能不能代表这个人写 Gitea。

        **写守卫和 DTO 里的"能管理吗"必须共用这一个判据。** 分开写就会漏掉
        「已登录但 PAT 未配发」这一类：那种请求会降级用 admin token，而 Gitea 对
        admin token 会把每个 repo 的 `permissions.admin` 都报成 true——直接照抄那个
        位，未登录/未配发的人就会看到分享、删除入口，点了必然 401。
        """
        return self.user is not None and self.gitea_username is not None


async def display_starred_ids(access: SkillsAccess) -> set[int]:
    """仅供目录展示，权限、安装筛选、下载等均不能依赖这个短缓存。"""
    reads = getattr(access.client, "catalog_reads", None)
    if reads is None:
        return await gitea_service.starred_repo_ids(access.client, token=access.token)

    async def fetch():
        ids = set()
        page = 1
        while True:
            repos, more = await access.client.list_catalog_starred(token=access.token, page=page)
            ids.update(repo.id for repo in repos)
            if not more:
                return ids
            page += 1

    return await reads.display_ids(access, fetch)


async def get_skills_access(request: Request) -> SkillsAccess:
    client = get_gitea_client()
    if client is None:
        raise HTTPException(status_code=503, detail="存储后端未配置")

    user = await _resolve_current_user(request)
    # 保留旧版 bo 的声明，本地/无认证时视为管理员。
    claims = getattr(request.state, "blade_auth_claims", None)
    is_admin = (not settings.auth_enabled()) or bool(getattr(claims, "is_admin", False))
    tenant = tenant_from_claims(claims) if user is not None else Tenant()
    user_token = getattr(request.state, "blade_auth_token", None)

    if user is not None:
        # delegate 模式：每次问 bo 要当前 PAT（bo 权威，撤销/重签即时生效）。
        # 用 OAuth sub（= bo 侧用户 id）去问 bo，而非 bh 内部 user.id（两者不相等）。
        sub = get_user_db().get_provider_sub(user.id) if settings.delegate_pat_to_bo() else None
        if sub:
            from ..auth.gitea_provisioning import (
                GiteaAccessRevoked,
                fetch_gitea_pat_from_bo,
            )

            try:
                username, pat = await fetch_gitea_pat_from_bo(sub)
                return SkillsAccess(
                    client, pat, user, username, is_admin, tenant, user_token, request_read_checks(request),
                )
            except GiteaAccessRevoked as exc:
                raise HTTPException(
                    status_code=403,
                    detail="您的 Gitea 访问已被管理员撤销，请联系运维。",
                ) from exc
            except HTTPException:
                raise
            except Exception:
                logger.warning("向 bo 取 PAT 失败 user=%s，回退本地缓存", user.id)

        creds = get_user_db().get_gitea_credentials(user.id)
        if creds is not None:
            username, encrypted = creds
            try:
                pat = decrypt_pat(encrypted)
            except Exception:
                logger.exception("PAT 解密失败 user=%s——降级到 admin token", user.id)
            else:
                return SkillsAccess(
                    client, pat, user, username, is_admin, tenant, user_token, request_read_checks(request),
                )
        logger.warning("用户 %s 已登录但 Gitea 凭证缺失，本次请求走匿名路径", user.id)

    if not settings.gitea_admin_token:
        raise HTTPException(
            status_code=503, detail="后端管理凭证未配置——无法处理匿名/未配发请求"
        )
    return SkillsAccess(
        client, settings.gitea_admin_token, None, None, is_admin,
        user_token=user_token, authz_read_checks=request_read_checks(request),
    )


async def require_skills_write(access: SkillsAccess = Depends(get_skills_access)) -> SkillsAccess:
    """写路径要求真实登录用户（带 PAT），admin token 不允许代写。"""
    if not access.can_write:
        raise HTTPException(status_code=401, detail="登录后才能执行此操作")
    return access


async def require_login(request: Request) -> SkillsAccess:
    """只读本地库、不碰 Gitea 的接口用：要求登录，带上租户 claims，但不要求 Gitea PAT。

    get_skills_access 在 PAT 没配发 / 解不开时会退成匿名（tenant 丢了）；这类接口
    （比如看审计）和 Gitea 无关，不该因此 401。返回的 access 没有可用的 token，别拿它调 Gitea。
    """
    user = await _resolve_current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="登录后才能查看")
    claims = getattr(request.state, "blade_auth_claims", None)
    is_admin = (not settings.auth_enabled()) or bool(getattr(claims, "is_admin", False))
    return SkillsAccess(
        get_gitea_client(), "", user, None, is_admin, tenant_from_claims(claims),
        getattr(request.state, "blade_auth_token", None), request_read_checks(request),
    )


# ---------------------------------------------------------------------------
# 仓库列举
# ---------------------------------------------------------------------------


async def paginate(fetch) -> list:
    """把一个 `async (page, limit) -> list[repo]` 的取数函数翻页拉完（带上限）。"""
    out: list = []
    for page in range(1, _MAX_LIST_PAGES + 1):
        try:
            chunk = await fetch(page, _LIST_PAGE_SIZE)
        except GiteaNotFound:
            raise
        except GiteaError:
            logger.exception("翻页拉 repo 失败 page=%d", page)
            break
        out.extend(chunk)
        if len(chunk) < _LIST_PAGE_SIZE:
            break
    return out


async def fetch_repos_for_listing(
    access: SkillsAccess, *, org: str | None, preset_orgs: Sequence[str]
) -> list:
    """按 access 模式拉可见 repo（全部翻页拉完）。

    ``preset_orgs`` 必填、无默认值：这份「所有人都能看到的 org」清单按资源类型不同，
    给错了就会互相白扫、甚至把别的资源的 org 露进选择器。强制调用方明确给出。

    注意不在 Gitea 侧按 limit 截断——一个命名空间里混着多种类型的 repo，必须翻全，
    调用方再按自己的前缀过滤，否则 total / 分页会错。
    """
    if org is not None:
        # 个人 namespace（= 当前用户）用 list_user_repos；不要用 list_my_repos
        # （后者返回"自有 + 协作 + 所有 org 可见"，会把别处的 repo 混进"我的"）
        if gitea_service.is_user_namespace(org, access.gitea_username):
            return await paginate(
                lambda p, n: access.client.list_user_repos(org, token=access.token, page=p, limit=n)
            )
        try:
            return await paginate(
                lambda p, n: access.client.list_repos_in_org(org, token=access.token, page=p, limit=n)
            )
        except GiteaNotFound:
            try:
                return await paginate(
                    lambda p, n: access.client.list_user_repos(org, token=access.token, page=p, limit=n)
                )
            except GiteaNotFound:
                return []

    all_repos: list = []
    seen_ids: set[int] = set()

    def _extend(repos) -> None:
        for r in repos:
            if r.id not in seen_ids:
                seen_ids.add(r.id)
                all_repos.append(r)

    for preset in preset_orgs:
        try:
            _extend(await paginate(
                lambda p, n, _o=preset: access.client.list_repos_in_org(_o, token=access.token, page=p, limit=n)
            ))
        except GiteaError:
            logger.exception("列 preset org %s 失败", preset)
            continue

    if access.is_authenticated:
        _extend(await paginate(
            lambda p, n: access.client.list_my_repos(token=access.token, page=p, limit=n)
        ))
        # 公司 org 里我能访问的仓库：/user/repos 不返回"我是协作者"的仓库，而组织用户
        # 建的 skill 正是以 admin 协作者身份持有的；/orgs/{org}/repos 按调用者可访问
        # 范围返回（含协作者、含将来的团队授权），正好是"公司里我看得到的"。
        if access.tenant.org_id:
            company = gitea_service.company_org_slug(access.tenant.org_id)
            try:
                _extend(await paginate(
                    lambda p, n: access.client.list_repos_in_org(company, token=access.token, page=p, limit=n)
                ))
            except GiteaNotFound:
                pass  # bo 还没投影出这家公司
            except GiteaError:
                logger.exception("列公司 org %s 失败", company)

    return all_repos


async def repos_from_shares(
    access: SkillsAccess, rows: Sequence[tuple[str, str]]
) -> list[GiteaRepo]:
    """按点对点分享记录取 repo。``rows`` = ``(owner, gitea_repo_name)``。

    只返回当前身份仍读得到的——失权 / 被删的自动剔除（自愈）。分享可见性必须由 BH 的
    分享表驱动：Gitea 的 `/user/repos` 不返回"我是协作者"的 repo。
    """
    if not access.is_authenticated:
        return []
    semaphore = asyncio.Semaphore(8)

    async def load(owner: str, repo_name: str) -> GiteaRepo | None:
        async with semaphore:
            try:
                return await access.client.get_repo(owner, repo_name, token=access.token)
            except GiteaError:
                return None

    return [repo for repo in await asyncio.gather(*(load(owner, name) for owner, name in rows)) if repo is not None]


# ---------------------------------------------------------------------------
# 仓库写入
# ---------------------------------------------------------------------------


async def sync_files_to_branch(
    access: SkillsAccess,
    *,
    owner: str,
    repo_name: str,
    files: dict[str, bytes],
    branch: str = "main",
    message: str,
) -> str | None:
    """把一组文件同步进工作分支（一次 commit），让分支内容恰好等于 files。

    返回新 commit 的 sha；内容无变化时返回 None。调用方已保证 repo 存在 + 有写权限。
    """
    current_tree = await access.client.get_tree(owner, repo_name, branch, token=access.token)
    ops = gitea_service.build_sync_operations(current_tree, files)
    if not ops:
        return None
    try:
        result = await access.client.batch_contents(
            owner, repo_name, files=ops, message=message, branch=branch, token=access.token,
        )
    except GiteaError as exc:
        if exc.status_code == 403:
            raise HTTPException(status_code=403, detail="无权写入该仓库")
        logger.exception("批量写内容失败 %s/%s", owner, repo_name)
        raise HTTPException(status_code=500, detail="内容写入失败")
    return ((result.get("commit") or {}).get("sha")) or None


async def rollback_repo(access: SkillsAccess, owner: str, repo_name: str) -> None:
    """删掉刚建但首次上传失败的 repo。先用用户 PAT；删不动（org 下可能无删权）再用
    admin token 兜底，避免留下占名孤儿。"""
    try:
        await access.client.delete_repo(owner, repo_name, token=access.token)
        return
    except GiteaError:
        logger.warning("用户 PAT 回滚删 repo 失败，尝试 admin %s/%s", owner, repo_name)
    if settings.gitea_admin_token:
        try:
            await access.client.delete_repo(
                owner, repo_name, token=settings.gitea_admin_token
            )
            return
        except GiteaError:
            pass
    logger.exception("回滚删除 repo 失败 %s/%s", owner, repo_name)

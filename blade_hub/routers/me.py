"""Per-user views——通过 Gitea star 表达"我的 skill"。

star == 订阅，agent 运行时只加载 starred；"install"/"uninstall"=star/unstar。
没有 resource 概念了。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlmodel.ext.asyncio.session import AsyncSession

from .. import company_presets, database, skill_authz, skill_catalog, skill_stats
from ..skill_catalog_queries import catalog_starred_skills
from ..gitea.access import SkillsAccess, Tenant
from ..auth.db import get_user_db
from ..auth.deps import GiteaSession, require_gitea_session
from ..database import get_session
from ..gitea import service as gitea_service
from ..gitea.errors import GiteaError, GiteaNotFound
from ..models import SkillListResponse
from ..config import settings
from ..solutions import blade_os, from_gitea_solution_repo, to_gitea_solution_repo
from ..solutions.installs import readable_starred_solution_repos
from ..solutions.models import SolutionListResponse, SolutionSummary
from ..solutions.parser import SolutionReader, load_solution_logo, parse_summary_only
from ..solutions.routers.solutions import enrich_deploy_status

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/me", tags=["me"])


@router.get("/skills", response_model=SkillListResponse, dependencies=[Depends(skill_catalog.catalog_read_context)])
async def list_my_skills(
    session: GiteaSession = Depends(require_gitea_session),
    db: AsyncSession = Depends(get_session),
):
    """当前用户已 star 的所有 skill repo。

    只列**当前仍可读**的——star 失去访问权后不自动清除，复核见
    gitea_service.readable_starred_skill_repos。
    """
    if await skill_catalog.ready(db):
        try:
            starred = await catalog_starred_skills(db, session.client, token=session.token)
        except GiteaError:
            logger.exception("拉已安装 Skill 失败")
            starred = []
    else:
        starred = await gitea_service.readable_starred_skill_repos(session.client, token=session.token)

    summaries = []
    starred_ids = {r.id for r in starred}
    from .skills import owners_for, presets_for_pool  # 局部导入避免循环

    presets = await presets_for_pool(session.client, session.token, session.pool_id)
    owners = await owners_for(db, starred, session.user.id)
    for repo in starred:
        topics = await gitea_service.topics_for_listing(
            session.client, repo, token=session.token
        )
        summaries.append(
            gitea_service.repo_to_summary(
                repo,
                topics=topics,
                gitea_username=session.username,
                starred_repo_ids=starred_ids,
                pool_orgs=presets,
                owners=owners,
            )
        )

    await company_presets.apply_company_locks(db, summaries, starred, org_id=session.org_id, pool_id=session.pool_id)
    return SkillListResponse(
        skills=summaries,
        total=len(summaries),
        offset=0,
        limit=len(summaries),
    )


@router.get("/recent-skills")
async def my_recent_skills(
    limit: int = Query(8, ge=1, le=20),
    gsession: GiteaSession = Depends(require_gitea_session),
    db: AsyncSession = Depends(get_session),
):
    """当前用户「最近使用」的 skill——按取用(getcontent/download)时间倒序。
    首页个人化用。display_name/org 已随记录反规范化存表，无需回 Gitea。"""
    items = await skill_stats.recent_skills(db, gsession.user.id, limit)
    return {"items": items}


@router.post("/skills/{org}/{skill_name}/install", status_code=204)
async def install_skill(
    org: str,
    skill_name: str,
    session: GiteaSession = Depends(require_gitea_session),
):
    """Star = 安装订阅。Gitea 的 star 操作天然幂等。"""
    repo_name = gitea_service.to_gitea_repo(skill_name)
    try:
        repo = await session.client.get_repo(org, repo_name, token=session.token)
        if repo is None:
            raise HTTPException(404, f"Skill not found: {org}/{skill_name}")
        get_user_db().set_skill_install_intent(session.user.id, str(repo.id), "manual", org, repo_name)
        await session.client.star_repo(org, repo_name, token=session.token)
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    except GiteaError:
        logger.exception(
            "star 失败 user=%s skill=%s/%s", session.user.id, org, skill_name
        )
        raise HTTPException(status_code=500, detail="后端调用失败")
    logger.info("Skill installed (starred): user=%s skill=%s/%s", session.user.id, org, skill_name)


@router.delete("/skills/{org}/{skill_name}/install", status_code=204)
async def uninstall_skill(
    org: str,
    skill_name: str,
    session: GiteaSession = Depends(require_gitea_session),
):
    """Unstar = 卸载——但 locked topic 的 repo 拒绝卸载（系统精选）。

    locked 是写路径约束——取 topics 失败时 fail-closed：宁可短时间不让卸载，
    也不让 locked skill 因为 Gitea 故障被绕过。
    """
    repo_name = gitea_service.to_gitea_repo(skill_name)
    try:
        topics = await session.client.get_repo_topics(
            org, repo_name, token=session.token
        )
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    except GiteaError as exc:
        logger.exception(
            "uninstall 取 topics 失败 user=%s skill=%s/%s——fail-closed",
            session.user.id, org, skill_name,
        )
        raise HTTPException(
            status_code=503,
            detail="暂时无法核实卸载权限，请稍后重试",
        ) from exc

    locked = gitea_service.TOPIC_LOCKED in {t.lower() for t in topics}
    repo = await session.client.get_repo(org, repo_name, token=session.token)
    if repo is None:
        raise HTTPException(404, f"Skill not found: {org}/{skill_name}")
    if locked and session.org_id and session.pool_id:
        # 允许公司覆盖 locked 前，确认调用者当前公司；旧令牌不能借旧公司的清单绕过限制。
        member = await skill_authz.member(SkillsAccess(session.client, session.token, session.user,
            session.username, False, Tenant(pool_id=session.pool_id, org_id=session.org_id)), fresh=True)
        current_org = member.org_id if member is not None else None
        current_pool = member.pool_id if member is not None else None
        async with database.async_session_factory() as db:
            from types import SimpleNamespace
            flag = SimpleNamespace(uninstall_disabled=True)
            await company_presets.apply_company_locks(db, [flag], [repo], org_id=current_org, pool_id=current_pool)
            locked = flag.uninstall_disabled
    if locked:
        logger.warning(
            "Uninstall rejected for locked skill user=%s skill=%s/%s",
            session.user.id, org, skill_name,
        )
        raise HTTPException(
            status_code=403, detail="该 Skill 为系统精选锁定项，禁止卸载"
        )

    try:
        get_user_db().set_skill_install_intent(session.user.id, str(repo.id), "manual_removed", org, repo_name)
        await session.client.unstar_repo(org, repo_name, token=session.token)
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    except GiteaError:
        logger.exception(
            "unstar 失败 user=%s skill=%s/%s", session.user.id, org, skill_name
        )
        raise HTTPException(status_code=500, detail="后端调用失败")
    logger.info("Skill uninstalled (unstarred): user=%s skill=%s/%s", session.user.id, org, skill_name)


# ---------------------------------------------------------------------------
# 解决方案安装(= star,与 skill 对称)
# ---------------------------------------------------------------------------


@router.get("/solutions", response_model=SolutionListResponse)
async def list_my_solutions(session: GiteaSession = Depends(require_gitea_session)):
    """当前用户已收藏(star)的解决方案——install_required=false 的进工作区候选,
    =true 的点开直链已部署服务。只列当前仍可读的。"""
    starred = await readable_starred_solution_repos(session.client, token=session.token)
    summaries: list[SolutionSummary] = []
    for repo in starred:
        sol_name = from_gitea_solution_repo(repo.name)
        if not sol_name:
            continue
        owner = repo.owner_login
        reader = SolutionReader(
            session.client, owner, repo.name,
            ref=repo.default_branch or "main", token=session.token,
        )
        try:
            info = await parse_summary_only(reader, org=owner, solution_id=sol_name)
        except GiteaError:
            logger.exception("读 starred solution.yaml 失败 %s/%s", owner, repo.name)
            continue
        if info is None:
            continue
        summaries.append(SolutionSummary(
            id=info.id, name=info.name, description=info.description, org=owner,
            version=info.version, layout_type=info.layout_type,
            role_count=len(info.roles), builtin_skill_count=len(info.builtin_skill_ids),
            install_required=bool(info.deploy and info.deploy.install_required),
            type=info.type,
            installed=True,
        ))
    # 补部署态/service_url —— 否则已安装且已上线的方案在「我的」里点不开(缺直链入口)。
    await enrich_deploy_status(summaries)
    return SolutionListResponse(
        solutions=summaries, total=len(summaries), offset=0, limit=len(summaries),
    )


@router.post("/solutions/{org}/{solution_name}/install", status_code=204)
async def install_solution(
    org: str, solution_name: str, request: Request,
    session: GiteaSession = Depends(require_gitea_session),
):
    """安装 = 收藏(star) + 若该方案已上线(running),把它作为外链 app 装到当前用户的 blade-os。

    install_required=true 且已部署:点开 app 直链 service_url(打通「点击应用进入」)。
    未部署 / install_required=false:仅收藏(进工作区候选)。

    装到 blade-os 这一步走**当前用户自己的 blade-oauth PAT**(统一身份 + 用户隔离):
    blade-os 据 Bearer 令牌解析出用户,装到该用户桌面;读「是否已上线 + service_url」
    才是系统级共享状态,用 service token 读。
    """
    repo_name = to_gitea_solution_repo(solution_name)
    try:
        await session.client.star_repo(org, repo_name, token=session.token)
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    except GiteaError:
        logger.exception("star solution 失败 user=%s %s/%s", session.user.id, org, solution_name)
        raise HTTPException(status_code=500, detail="后端调用失败")

    # 已上线的方案 → 装到该用户自己的 blade-os 桌面(外链 app → service_url)。
    if settings.blade_os_enabled():
        user_token = getattr(request.state, "blade_auth_token", None)
        # 查部署态做 best-effort:star(收藏)已成功,blade-os 临时不可用 / 方案未部署
        # 都不该让「安装」整体失败(否则纯逻辑/未上线方案一遇 blade-os 抖动就报错)。
        row = None
        try:
            row = await blade_os.find_deployment(org, solution_name)
        except blade_os.BladeOsError as exc:
            logger.warning("查部署态失败,跳过桌面安装 %s/%s: %s", org, solution_name, exc)
        if row and row.get("status") == "running" and row.get("service_url"):
            # 用方案自己的 logo 作为桌面 app 图标(取不到则回退首字母)。
            logo = None
            try:
                repo = await session.client.get_repo(org, repo_name, token=session.token)
                if repo is not None:
                    logo = await load_solution_logo(
                        session.client, org, repo_name,
                        ref=repo.default_branch or "main", token=session.token,
                    )
            except GiteaError:
                logger.warning("取方案 logo 失败 %s/%s,用文字图标兜底", org, solution_name)
            try:
                await blade_os.install_app_for_user(
                    user_token=user_token or "",
                    app_id=blade_os.app_id_for(org, solution_name, user_key=session.user.id),
                    title=row.get("title") or solution_name,
                    external_url=row["service_url"],
                    logo=logo,
                )
            except blade_os.BladeOsError as exc:
                # 已确认有 running 部署、却装不进桌面 → 是真错误,显式 502。
                raise HTTPException(status_code=502, detail=f"安装到 blade-os 失败: {exc}") from exc
            logger.info("装到 blade-os user=%s %s/%s", session.username, org, solution_name)
    logger.info("Solution installed: user=%s %s/%s", session.user.id, org, solution_name)


@router.delete("/solutions/{org}/{solution_name}/install", status_code=204)
async def uninstall_solution(
    org: str, solution_name: str, request: Request,
    session: GiteaSession = Depends(require_gitea_session),
):
    """卸载 = 取消收藏 + 从该用户的 blade-os 移除外链 app(best-effort,走用户自己的 PAT)。"""
    repo_name = to_gitea_solution_repo(solution_name)
    try:
        await session.client.unstar_repo(org, repo_name, token=session.token)
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    except GiteaError:
        logger.exception("unstar solution 失败 user=%s %s/%s", session.user.id, org, solution_name)
        raise HTTPException(status_code=500, detail="后端调用失败")

    if settings.blade_os_enabled():
        user_token = getattr(request.state, "blade_auth_token", None)
        try:
            await blade_os.uninstall_app_for_user(
                user_token=user_token or "",
                app_id=blade_os.app_id_for(org, solution_name, user_key=session.user.id),
            )
        except blade_os.BladeOsError:
            logger.warning("从 blade-os 卸载 app 失败(忽略)user=%s %s/%s", session.username, org, solution_name)
    logger.info("Solution uninstalled: user=%s %s/%s", session.user.id, org, solution_name)

"""Per-user views——通过 Gitea star 表达"我的 skill"。

star == 订阅，agent 运行时只加载 starred；"install"/"uninstall"=star/unstar。
没有 resource 概念了。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException

from ..auth.deps import GiteaSession, require_gitea_session
from ..gitea import service as gitea_service
from ..gitea.errors import GiteaError, GiteaNotFound
from ..models import SkillListResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/me", tags=["me"])


@router.get("/skills", response_model=SkillListResponse)
async def list_my_skills(session: GiteaSession = Depends(require_gitea_session)):
    """当前用户已 star 的所有 skill repo。"""
    page = 1
    starred = []
    while True:
        try:
            chunk = await session.client.list_starred(
                token=session.token, page=page, limit=50
            )
        except GiteaError:
            logger.exception("list_starred 失败 user=%s", session.user.id)
            break
        starred.extend(chunk)
        if len(chunk) < 50:
            break
        page += 1

    summaries = []
    starred_ids = {r.id for r in starred}
    for repo in starred:
        # 只保留 skill repo——用户可能 star 了非 skill 的仓库（软件等）
        if not gitea_service.is_skill_repo(repo.name):
            continue
        try:
            topics = await session.client.get_repo_topics(
                repo.owner_login, repo.name, token=session.token
            )
        except GiteaError:
            topics = []
        summaries.append(
            gitea_service.repo_to_summary(
                repo,
                topics=topics,
                gitea_username=session.username,
                starred_repo_ids=starred_ids,
            )
        )

    return SkillListResponse(
        skills=summaries,
        total=len(summaries),
        offset=0,
        limit=len(summaries),
    )


@router.post("/skills/{org}/{skill_name}/install", status_code=204)
async def install_skill(
    org: str,
    skill_name: str,
    session: GiteaSession = Depends(require_gitea_session),
):
    """Star = 安装订阅。Gitea 的 star 操作天然幂等。"""
    repo_name = gitea_service.to_gitea_repo(skill_name)
    try:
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

    if gitea_service.TOPIC_LOCKED in {t.lower() for t in topics}:
        logger.warning(
            "Uninstall rejected for locked skill user=%s skill=%s/%s",
            session.user.id, org, skill_name,
        )
        raise HTTPException(
            status_code=403, detail="该 Skill 为系统精选锁定项，禁止卸载"
        )

    try:
        await session.client.unstar_repo(org, repo_name, token=session.token)
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    except GiteaError:
        logger.exception(
            "unstar 失败 user=%s skill=%s/%s", session.user.id, org, skill_name
        )
        raise HTTPException(status_code=500, detail="后端调用失败")
    logger.info("Skill uninstalled (unstarred): user=%s skill=%s/%s", session.user.id, org, skill_name)

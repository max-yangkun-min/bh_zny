"""归档区：删除的 skill 在期限内可以看到、恢复（设计稿 §16）。见 ``blade_hub/skill_archive.py``。"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel
from sqlmodel.ext.asyncio.session import AsyncSession

from .. import skill_archive, skill_audit
from ..auth.db import get_user_db
from ..config import settings
from ..database import get_session
from ..gitea.access import SkillsAccess, require_skills_write
from ..gitea.errors import GiteaError
from ..skill_acl_models import SkillArchive

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/skills", tags=["skills"])


class ArchivedEntry(BaseModel):
    repo_id: int
    skill_id: str  # 原来的 org/对外名（恢复后回到这里）
    skill_name: str
    display_name: str  # 删除时的展示名；这个字段加之前归档的退回对外名
    archived_by: str  # bh 用户名；已注销时是 user_id
    archived_at: str
    purge_at: str  # 到这个时间彻底删除
    state: str  # archiving（归档中）/ archived / restoring（恢复到一半，再点一次接着做）


class ArchivedListResponse(BaseModel):
    days: float  # 保留期限（天）
    entries: list[ArchivedEntry]


class RestoreResponse(BaseModel):
    skill_id: str


@router.get("/archived", response_model=ArchivedListResponse)
async def list_archived(
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """我能恢复的已归档 skill：自己的、本公司的（组织管理员）、本渠道精选的（渠道管理员）。

    要带 PAT 的身份（不能用 require_login）：判个人 skill 看 Gitea 用户名，判渠道管理员要 can_write——
    和恢复接口同一套身份，列得出来的才恢复得了。"""
    rows = await skill_archive.visible_to(session, access)
    names = get_user_db().usernames_by_ids([r.archived_by for r in rows])
    return ArchivedListResponse(
        days=skill_archive.retention_days(),
        entries=[
            ArchivedEntry(
                repo_id=r.repo_id, skill_id=f"{r.org}/{r.skill_name}", skill_name=r.skill_name,
                display_name=r.display_name or r.skill_name, archived_by=names.get(r.archived_by, r.archived_by), archived_at=r.archived_at,
                purge_at=skill_archive.purge_at(r).isoformat(), state=r.state,
            )
            for r in rows
        ],
    )


@router.post("/archived/{repo_id}/restore", response_model=RestoreResponse)
async def restore_archived(
    repo_id: int = Path(..., ge=1),
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """恢复到原来的名字。原名被占了 409；问不到 bo 503。"""
    assert access.user is not None
    token = settings.gitea_admin_token
    if not token:
        raise HTTPException(status_code=503, detail="恢复功能暂不可用")
    row = await session.get(SkillArchive, repo_id)
    if row is None or not await skill_archive.can_manage(session, access, row, fresh=True):
        raise HTTPException(status_code=404, detail="没有这条归档")
    on_behalf = row.owner_user_id not in (None, access.user.id) and row.archived_by != access.user.id
    org, name = row.org, row.skill_name  # 回滚后 row 会过期，审计用的先取出来
    try:
        skill_id = await skill_archive.restore(
            session, access.client, token, row, actor=access.user.id, on_behalf=on_behalf,
            still_allowed=lambda r: skill_archive.can_manage(session, access, r, fresh=True),
        )
    except skill_archive.Conflict as exc:
        await session.rollback()
        await skill_audit.record(
            "skill.restore", session=session, actor=access.user.id, org=org, skill_name=name,
            repo_id=repo_id, result=skill_audit.DENIED, reason="conflict", error=str(exc)[:200],
        )
        raise HTTPException(status_code=409, detail=str(exc))
    except GiteaError as exc:
        await session.rollback()
        logger.exception("恢复归档失败 repo=%s", repo_id)
        await skill_audit.record(
            "skill.restore", session=session, actor=access.user.id, org=org, skill_name=name,
            repo_id=repo_id, result=skill_audit.FAILED, error=str(exc)[:200],
        )
        raise HTTPException(status_code=502, detail="恢复失败，请稍后再试")
    return RestoreResponse(skill_id=skill_id)

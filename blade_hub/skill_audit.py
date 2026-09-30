"""写审计。用请求自己的会话写、立刻提交：不另开会话——PG 的连接池只有 10 个，请求手里
攥着一个连接再去要第二个，十个并发就把池子耗干，全都等到超时。

调用方在失败路径上先回滚再记，所以"请求回滚了，他试过这件事仍要留下"照样成立。
审计写失败不能让业务动作失败——动作已经做了，报错只会让用户重试一遍。失败记错误日志。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from .gitea import service as gitea_service
from .skill_acl_models import SkillAudit

logger = logging.getLogger(__name__)

OK, DENIED, FAILED = "ok", "denied", "failed"


async def record(
    action: str,
    *,
    session: AsyncSession,
    actor: str,
    repo=None,
    org: str = "",
    skill_name: str = "",
    result: str = OK,
    on_behalf: bool = False,
    repo_id: int | None = None,
    **detail: Any,
) -> None:
    """repo 给了就从它取 org / 名字 / id；还没有仓库（新建失败、查无此仓）时用 org + skill_name。"""
    if repo is not None:
        org = repo.owner_login
        skill_name = gitea_service.from_gitea_repo(repo.name) or repo.name
    # 同时留一行日志：库写不进去时至少日志里有
    logger.info(
        "audit %s %s %s/%s by %s%s %s", action, result, org, skill_name, actor,
        "（代行）" if on_behalf else "", detail or "",
    )
    try:
        session.add(SkillAudit(
            actor_user_id=actor, action=action, result=result, on_behalf=on_behalf,
            repo_id=getattr(repo, "id", repo_id), skill_org=org.lower(), skill_name=skill_name.lower(),
            detail=json.dumps(detail, ensure_ascii=False, default=str) if detail else "",
        ))
        await session.commit()
    except Exception:  # noqa: BLE001
        logger.exception("审计写入失败 %s %s/%s by %s", action, org, skill_name, actor)
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001
            pass

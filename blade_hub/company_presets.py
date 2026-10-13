"""公司最终预装策略：未调整时继承，首次调整后保持自己的快照。"""
from __future__ import annotations

import sqlalchemy as sa
from fastapi import HTTPException
from sqlmodel import select

from . import pool_featured
from .config import settings
from .gitea import service as gitea_service
from .gitea.errors import GiteaError
from .skill_acl_models import CompanyPreset, CompanyPresetPolicy, SkillArchive, SkillScope


async def policy(session, company: str):
    return await session.get(CompanyPresetPolicy, company.lower())


async def channel_defaults(access):
    pool = await pool_featured.projected_pool_org(access)
    if not pool:
        if access.tenant.pool_id:
            raise HTTPException(503, "暂时无法确认渠道默认清单，请稍后重试")
        return []
    out, page = [], 1
    while True:
        batch = await access.client.list_repos_in_org(pool, token=access.token, page=page, limit=50)
        for repo in batch:
            if not gitea_service.is_skill_repo(repo.name):
                continue
            topics = repo.topics
            if topics is None:
                topics = await access.client.get_repo_topics(pool, repo.name, token=access.token)
            if gitea_service.TOPIC_PRESET in {t.lower() for t in topics}:
                out.append(repo)
        if len(batch) < 50:
            return out
        page += 1


async def validate_source(session, access, company: str, skill_id: str, *, catalog=None, shared_ids=None):
    parts = skill_id.split("/")
    if len(parts) != 2 or any(not p or any(c in p for c in "\\?%#\r\n") or p in (".", "..") for p in parts):
        raise HTTPException(400, "无效的 skill id")
    org, name = parts
    pool = pool_featured.own_pool_org(access)
    featured = pool is not None and org.casefold() == pool.casefold()
    if not featured and org.casefold() != company.casefold():
        raise HTTPException(400, "公司预装只能选本渠道精选或本公司的 skill")
    if featured and not await pool_featured.projected_pool_org(access):
        raise HTTPException(409, "本渠道的精选库还没有建好")
    token = access.token if featured else settings.gitea_admin_token
    if catalog is not None:
        repo = catalog.get((org.casefold(), gitea_service.to_gitea_repo(name).casefold()))
    else:
        try:
            repo = await access.client.get_repo(org, gitea_service.to_gitea_repo(name), token=token)
        except GiteaError as exc:
            raise HTTPException(503, "暂时无法确认预装来源，请稍后再试") from exc
    if repo is None or repo.owner_login.casefold() != org.casefold() or repo.name.casefold() != gitea_service.to_gitea_repo(name).casefold():
        raise HTTPException(404, f"Skill not found: {skill_id}")
    if not featured:
        if shared_ids is None:
            shared = (await session.exec(select(SkillScope.id).where(
                SkillScope.repo_id == repo.id, SkillScope.scope_type == "org",
                SkillScope.scope_id == (access.tenant.org_id or "").lower(),
            ))).first() is not None
        else:
            shared = repo.id in shared_ids
        if not shared:
            raise HTTPException(400, "先把这个 skill 分享到全公司，才能设为公司预装")
    return repo


async def freeze(session, access, company: str, *, baseline: list | None, expected_revision: int | None):
    current = await policy(session, company)
    revision = current.revision if current else 0
    if expected_revision is not None and expected_revision != revision:
        raise HTTPException(409, "公司预装清单已被修改，请刷新后重试")
    if current:
        return current
    rows = (await session.exec(select(CompanyPreset).where(CompanyPreset.company_org == company.lower()))).all()
    existing = {r.repo_id for r in rows}
    # 新页面提交它实际展示过的基线，避免页面加载后渠道新增项被偷偷纳入首次快照。
    if baseline is None:
        repos = await channel_defaults(access)
    else:
        if len(baseline) > 2000:
            raise HTTPException(400, "预装清单过长")
        catalog = {}
        pool = pool_featured.own_pool_org(access)
        organizations = {item.id.split("/", 1)[0].casefold() for item in baseline}
        for org in organizations:
            if org != company.casefold() and (not pool or org != pool.casefold()):
                raise HTTPException(400, "公司预装只能选本渠道精选或本公司的 skill")
            token = access.token if org != company.casefold() else settings.gitea_admin_token
            page = 1
            while True:
                batch = await access.client.list_repos_in_org(org, token=token, page=page, limit=50)
                for repo in batch:
                    if repo.owner_login.casefold() == org:
                        catalog[(org, repo.name.casefold())] = repo
                if len(batch) < 50:
                    break
                page += 1
        shared_ids = set((await session.exec(select(SkillScope.repo_id).where(
            SkillScope.scope_type == "org", SkillScope.scope_id == (access.tenant.org_id or "").lower(),
        ))).all())
        repos = []
        for item in baseline:
            repo = await validate_source(session, access, company, item.id, catalog=catalog, shared_ids=shared_ids)
            if repo.id != item.repo_id:
                raise HTTPException(409, "清单中的 Skill 已被替换，请刷新后重试")
            repos.append(repo)
    for repo in repos:
        # 同名删后重建的继承默认优先；归档旧行保留供恢复，外部已删除的旧行不制造重复路径。
        await session.exec(sa.delete(CompanyPreset).where(
            CompanyPreset.company_org == company.lower(), CompanyPreset.repo_id != repo.id,
            CompanyPreset.skill_org == repo.owner_login.lower(),
            CompanyPreset.skill_name == gitea_service.public_skill_name(repo.name).lower(),
            CompanyPreset.repo_id.not_in(select(SkillArchive.repo_id)),
        ))
        if repo.id not in existing:
            session.add(CompanyPreset(
                company_org=company.lower(), repo_id=repo.id, skill_org=repo.owner_login.lower(),
                skill_name=gitea_service.public_skill_name(repo.name).lower(), set_by=access.user.id,
            ))
            existing.add(repo.id)
    current = CompanyPresetPolicy(company_org=company.lower(), updated_by=access.user.id)
    session.add(current)
    await session.flush()
    return current


async def install_policy(org_id: str | None):
    if not org_id:
        return False, 0
    from . import database
    async with database.async_session_factory() as session:
        row = await policy(session, gitea_service.company_org_slug(org_id))
        return (row is not None, row.revision if row else 0)


async def apply_company_locks(session, summaries, repos, *, org_id: str | None, pool_id: str | None):
    """公司已排除的渠道项不能再用 locked 的展示规则伪装成已安装。原可见权限不变。"""
    if session is None or not org_id or not pool_id:
        return
    company = gitea_service.company_org_slug(org_id)
    if not await policy(session, company):
        return
    selected = set((await session.exec(select(CompanyPreset.repo_id).where(CompanyPreset.company_org == company.lower()))).all())
    pool = gitea_service.pool_org_slug(pool_id)
    for summary, repo in zip(summaries, repos):
        if repo.owner_login.casefold() == pool.casefold() and repo.id not in selected:
            summary.uninstall_disabled = False

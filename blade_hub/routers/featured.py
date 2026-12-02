"""渠道精选管理与公司预装（设计稿 §7）。

- 渠道管理员：看本渠道精选的来历、把看得到的 skill **收录**进来（复制一份，原件不动、
  不自动同步）、照原来源**重新收录**拉最新。编辑、删除、开关渠道预装走 skill 详情页那几个接口
  （routers/skills 里按渠道管理员提权）。
- 平台管理员：同渠道管理员，但可以切换渠道（``pool_org`` 参数），管任意渠道的精选。
- 组织管理员：设**公司预装**——本渠道精选，或本公司已分享到全公司的 skill。

每个改动都写审计。
"""

from __future__ import annotations

import logging
from dataclasses import replace

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from .. import company_presets, pool_featured, skill_audit, skill_authz, skill_scopes
from ..auth import bo_directory
from ..auth.db import get_user_db
from ..auth.gitea_provisioning import invalidate_preset_sync
from ..config import settings
from ..database import get_session
from ..gitea import service as gitea_service
from ..gitea.access import SkillsAccess, require_skills_write
from ..gitea.errors import GiteaError, GiteaNotFound
from ..gitea.models import GiteaRepo
from ..skill_acl_models import CompanyPreset, PoolFeaturedItem, SkillArchive, SkillScope
from ..skill_share_models import _utcnow_iso
from .skills import (
    _download_filtered_archive,
    _same_path,
    _sync_skill_to_branch,
    _validate_path_component,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/featured", tags=["featured"])

SEEDED_BY = "平台精选迁移"  # 从 presets.yaml 精选灌进来的副本，没有收录人


class FeaturedItem(BaseModel):
    id: str  # pool-<渠道>/<对外名>
    name: str
    display_name: str
    description: str
    category: str
    preinstalled: bool
    locked: bool  # 锁定（禁止卸载）：必须保持预装，开关不能关
    source_id: str | None  # 从哪收录的；直接新建的为空
    curated_by: str | None  # 收录人 / 新建人；平台精选迁移来的为 SEEDED_BY
    curated_at: str | None
    recurated_at: str | None
    can_recurate: bool


class FeaturedListResponse(BaseModel):
    pool_org: str
    ready: bool  # 精选库已由 bo 投影出来：没有时收录、新建都做不了
    items: list[FeaturedItem]


class CurateRequest(BaseModel):
    source_id: str  # org/name
    name: str | None = None  # 精选里的对外名；缺省同来源。重名时换一个
    pool_org: str | None = None  # 收录进哪个渠道的精选；缺省 = 自己渠道。别的渠道只有平台管理员能指定


class PoolOption(BaseModel):
    pool_org: str
    pool_id: str
    display_name: str
    ready: bool
    own: bool


class PoolListResponse(BaseModel):
    pools: list[PoolOption]
    can_switch: bool  # 平台管理员：页面上给渠道下拉


def _target_pool(pool_org: str | None) -> str | None:
    """请求里指定的渠道精选 org：空 = 自己渠道。名字不像渠道 org 的直接 400（别拿它去查 Gitea）。"""
    target = (pool_org or "").strip()
    if not target:
        return None
    _validate_path_component(target, "org")
    if not gitea_service.is_pool_org(target):
        raise HTTPException(status_code=400, detail="pool_org 应是渠道精选组织（pool-<渠道>）")
    return target


async def _people(user_ids: list[str]) -> dict[str, str]:
    """bh user_id → 给人看的名字：bo 里的显示名，取不到退回 bh 用户名，再不行就是 id 本身。"""
    udb = get_user_db()
    names = udb.usernames_by_ids(user_ids)
    subs = udb.subs_by_user_ids(user_ids)
    shown = await bo_directory.display_names(list(subs.values()))
    return {uid: shown.get(subs.get(uid, ""), names.get(uid, uid)) for uid in {u for u in user_ids if u}}


def _split_id(skill_id: str) -> tuple[str, str]:
    org, _, name = skill_id.strip().partition("/")
    if not org or not name:
        raise HTTPException(status_code=400, detail="skill id 应形如 org/name")
    _validate_path_component(org, "org")
    _validate_path_component(name, "skill_name")
    return org, name


def _admin(access: SkillsAccess) -> SkillsAccess:
    """bh 判定过之后写渠道精选用的 access（admin token）。只用来写仓库。"""
    return replace(access, token=settings.gitea_admin_token)


async def _all_repos(access: SkillsAccess, org: str) -> list[GiteaRepo]:
    out, page = [], 1
    while True:
        batch = await access.client.list_repos_in_org(org, token=settings.gitea_admin_token, page=page, limit=50)
        out += batch
        if len(batch) < 50:
            return out
        page += 1


async def _read_source(access: SkillsAccess, org: str, name: str) -> GiteaRepo:
    """来源必须是**调用者自己的 PAT** 读得到的——不借组织管理员的提权读：没分享给他的公司
    skill 不能经收录变成全渠道可见。"""
    repo = await gitea_service.resolve_owner_name(
        access.client, org, gitea_service.to_gitea_repo(name), token=access.token
    )
    if repo is None:
        raise HTTPException(status_code=404, detail=f"找不到来源 skill，或你看不到它：{org}/{name}")
    return repo


async def _copy_content(access: SkillsAccess, src: GiteaRepo, pool_org: str, repo_name: str, message: str) -> None:
    """来源 default branch 的内容（下载同款过滤，不带 .env 之类）整份同步进精选仓库 main。"""
    zip_bytes = await _download_filtered_archive(access, src.owner_login, src.name, src.default_branch)
    await _sync_skill_to_branch(_admin(access), org=pool_org, repo_name=repo_name, zip_bytes=zip_bytes,
                                branch="main", message=message)


async def _sync_has_tools(access: SkillsAccess, src: GiteaRepo, pool_org: str, repo_name: str) -> None:
    """has-tools 跟着内容走（展示名、分类、预装不跟）。只动这一个 topic，不整份替换。"""
    # 写路径：来源的 topics 取不到就报错、不动标记（topics_for_listing 会把失败吞成 []，那是给展示用的）
    src_topics = src.topics if src.topics is not None else await access.client.get_repo_topics(
        src.owner_login, src.name, token=access.token)
    want = gitea_service.TOPIC_HAS_TOOLS in {t.lower() for t in src_topics}
    have = gitea_service.TOPIC_HAS_TOOLS in {t.lower() for t in await access.client.get_repo_topics(
        pool_org, repo_name, token=settings.gitea_admin_token)}
    if want and not have:
        await access.client.add_repo_topic(pool_org, repo_name, gitea_service.TOPIC_HAS_TOOLS, token=settings.gitea_admin_token)
    elif have and not want:
        try:
            await access.client.remove_repo_topic(pool_org, repo_name, gitea_service.TOPIC_HAS_TOOLS, token=settings.gitea_admin_token)
        except GiteaNotFound:
            pass


@router.get("/pools", response_model=PoolListResponse)
async def list_pools(access: SkillsAccess = Depends(require_skills_write)):
    """能管哪些渠道的精选：渠道管理员只有自己所在的；平台管理员是全部（页面上据此给下拉）。"""
    # 别的渠道是拿 admin token 列出来的：同 /manage，要 bo 此刻的答复；问不到就只给自己的、不给下拉
    can_switch = pool_featured.is_platform_curator(access)
    if can_switch:
        try:
            can_switch = await pool_featured.current_platform_curator(access)
        except HTTPException as exc:
            if exc.status_code != 503:
                raise
            can_switch = False
    pools = await pool_featured.manageable_pools(access, others=can_switch)
    if not pools and not can_switch:
        raise HTTPException(status_code=403, detail="只有本渠道的渠道管理员可以管理精选")
    return PoolListResponse(
        pools=[PoolOption(pool_org=p.pool_org, pool_id=p.pool_id, display_name=p.display_name, ready=p.ready, own=p.own)
               for p in pools],
        can_switch=can_switch,
    )


@router.get("/manage", response_model=FeaturedListResponse)
async def list_featured(
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
    pool_org: str | None = None,  # 查询参数：看哪个渠道的精选；缺省 = 自己渠道。别的渠道只有平台管理员能看
):
    """渠道精选，带收录人和来源。本渠道的渠道管理员看自己渠道的；平台管理员可以指定渠道。"""
    target = _target_pool(pool_org)
    # 跨渠道用 admin token 列精选，必须实时确认平台角色，bo 不可用时返回 503。
    other = not pool_featured.is_own_pool(access, target)
    if not await pool_featured.is_curator(access, target, fresh=other):
        raise HTTPException(status_code=403, detail="只有本渠道的渠道管理员可以管理精选")
    # 要用 admin token 列它：先确认是 bo 投影的，不能借此读到同名自建 org 的私有仓库
    projected = await pool_featured.projected_pool_org(access, target)
    if projected is None:
        shown = target or pool_featured.own_pool_org(access)
        assert shown is not None
        return FeaturedListResponse(pool_org=shown, ready=False, items=[])
    pool_org = projected
    repos = [r for r in await _all_repos(access, pool_org) if gitea_service.is_skill_repo(r.name)]
    rows = {
        r.repo_id: r for r in (await session.exec(
            select(PoolFeaturedItem).where(PoolFeaturedItem.repo_id.in_([r.id for r in repos]))
        )).all()
    } if repos else {}
    names = await _people([r.curated_by for r in rows.values()])
    items = []
    for repo in repos:
        name = gitea_service.public_skill_name(repo.name)
        display, blurb = gitea_service.split_repo_description(repo.description, fallback=name)
        row = rows.get(repo.id)
        source = curated_by = curated_at = recurated_at = None
        if row is not None:
            if row.source_org and row.source_name:
                source = f"{row.source_org}/{row.source_name}"
            curated_by = names.get(row.curated_by, row.curated_by)
            curated_at, recurated_at = row.curated_at, row.recurated_at
        elif repo.fork:
            # 平台精选灌进来的副本（featured_seed）不登记：来源就是 Gitea 记的 fork 来源。
            # 列表里的 fork 不一定带 parent，单独取一次（只有这类副本要取，几十个封顶）
            parent = repo.parent
            if parent is None:
                try:
                    full = await access.client.get_repo(pool_org, repo.name, token=settings.gitea_admin_token)
                    parent = full.parent if full else None
                except GiteaError:
                    parent = None
            if parent is not None and gitea_service.is_skill_repo(parent.name):
                source = f"{parent.owner_login}/{gitea_service.public_skill_name(parent.name)}"
            curated_by = SEEDED_BY
        # 列表没带 topics（None ≠ []）要回捞，否则带 preset 的也显示成不预装
        topics = {t.lower() for t in await gitea_service.topics_for_listing(access.client, repo, token=settings.gitea_admin_token)}
        items.append(FeaturedItem(
            id=f"{pool_org}/{name}", name=name, display_name=display, description=blurb,
            category=gitea_service.repo_category(repo) or "", preinstalled=gitea_service.TOPIC_PRESET in topics,
            locked=gitea_service.TOPIC_LOCKED in topics,
            source_id=source, curated_by=curated_by, curated_at=curated_at, recurated_at=recurated_at,
            can_recurate=source is not None,
        ))
    items.sort(key=lambda i: i.display_name)
    return FeaturedListResponse(pool_org=pool_org, ready=True, items=items)


@router.post("/curate", response_model=FeaturedItem, status_code=201)
async def curate(
    body: CurateRequest,
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """收录：把一个看得到的 skill 复制一份进渠道精选（缺省本渠道；平台管理员可指定渠道）。
    原件不动、以后也不自动同步。来源始终按调用者自己的 PAT 读——切了渠道也读不到别人没给他看的。"""
    assert access.user is not None
    pool_org = await pool_featured.require_curator(access, _target_pool(body.pool_org))
    src_org, src_name = _split_id(body.source_id)
    if src_org.casefold() == pool_org.casefold():
        raise HTTPException(status_code=400, detail="它已经在这个渠道的精选里了")
    name = (body.name or src_name).strip()
    _validate_path_component(name, "skill_name")
    src = await _read_source(access, src_org, src_name)
    src_id = f"{src.owner_login}/{gitea_service.public_skill_name(src.name)}"
    repo_name = gitea_service.to_gitea_repo(name)
    admin = settings.gitea_admin_token
    async with skill_scopes.name_lock(pool_org, repo_name):
        await pool_featured.require_curator_permission(access, pool_org)
        try:
            created = await access.client.create_repo_in_org(
                pool_org, repo_name, token=admin, description=src.description, auto_init=True, private=True,
            )
        except GiteaError as exc:
            if exc.status_code in (409, 422):
                raise HTTPException(status_code=409, detail=f"精选里已有同名 skill：{name}，请换个名字收录")
            logger.exception("收录建仓失败 %s/%s", pool_org, repo_name)
            raise HTTPException(status_code=502, detail="后端调用失败")
        try:
            if src.website:
                await access.client.update_repo(pool_org, repo_name, token=admin, website=src.website)
            await _copy_content(access, src, pool_org, repo_name, f"收录自 {src_id}")
            await _sync_has_tools(access, src, pool_org, repo_name)
            # 来历记不上也算失败：留下的精选没有收录人、来源，也重新收录不了，重试还会撞名
            row = PoolFeaturedItem(
                repo_id=created.id, pool_org=pool_org.lower(), skill_name=name.lower(),
                source_org=src.owner_login.lower(), source_name=gitea_service.public_skill_name(src.name).lower(),
                source_repo_id=src.id, curated_by=access.user.id,
            )
            session.add(row)
            await session.commit()
        except Exception as exc:
            await session.rollback()
            # 半成品不留：名字被占着、内容是空的
            try:
                await access.client.delete_repo(pool_org, repo_name, token=admin)
            except GiteaError:
                logger.exception("收录回滚删仓失败 %s/%s，需要手工清理", pool_org, repo_name)
            await skill_audit.record(
                "featured.curate", session=session, actor=access.user.id, org=pool_org, skill_name=name,
                result=skill_audit.FAILED, on_behalf=True, source=src_id, error=str(getattr(exc, "detail", exc))[:200],
            )
            if isinstance(exc, HTTPException):
                raise
            logger.exception("收录失败 %s → %s/%s", src_id, pool_org, name)
            raise HTTPException(status_code=502, detail="收录失败，请稍后再试")
    await skill_audit.record(
        "featured.curate", session=session, actor=access.user.id, org=pool_org, skill_name=name,
        repo_id=created.id, on_behalf=True, source=src_id,
    )
    display, blurb = gitea_service.split_repo_description(src.description, fallback=name)
    return FeaturedItem(
        id=f"{pool_org}/{name}", name=name, display_name=display, description=blurb,
        category=src.website or "", preinstalled=False, locked=False, source_id=src_id,
        curated_by=(await _people([access.user.id])).get(access.user.id), curated_at=row.curated_at, recurated_at=None, can_recurate=True,
    )


@router.post("/{name}/recurate", status_code=204)
async def recurate(
    name: str,
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
    pool_org: str | None = None,  # 查询参数：哪个渠道的精选；缺省 = 自己渠道
):
    """重新收录：照原来源再复制一次内容（覆盖精选里的改动；展示名、分类、预装不动）。"""
    assert access.user is not None
    _validate_path_component(name, "skill_name")
    pool_org = await pool_featured.require_curator(access, _target_pool(pool_org))
    repo_name = gitea_service.to_gitea_repo(name)
    admin = settings.gitea_admin_token
    async with skill_scopes.name_lock(pool_org, repo_name):
        await pool_featured.require_curator_permission(access, pool_org)
        repo = await access.client.get_repo(pool_org, repo_name, token=admin)
        if repo is None or not _same_path(repo, pool_org, repo_name):
            raise HTTPException(status_code=404, detail=f"精选里没有 {name}")
        row = await session.get(PoolFeaturedItem, repo.id)
        if row is not None and row.source_org and row.source_name:
            src_org, src_name, src_repo_id = row.source_org, row.source_name, row.source_repo_id
        elif row is None and repo.parent is not None and gitea_service.is_skill_repo(repo.parent.name):
            # 平台精选灌进来的副本：来源是 fork 来源
            src_org, src_name = repo.parent.owner_login, gitea_service.public_skill_name(repo.parent.name)
            src_repo_id = repo.parent.id
        else:
            raise HTTPException(status_code=400, detail="这个精选是直接新建的，没有来源可以重新收录")
        src = await _read_source(access, src_org, src_name)
        if src_repo_id is not None and src.id != src_repo_id:
            # 名字下已经换了仓库（删了重建 / 被别人占了）：不是当初收录的那个
            raise HTTPException(status_code=409, detail="来源已经不是当初收录的那个 skill，请重新收录一个新的")
        src_id = f"{src.owner_login}/{gitea_service.public_skill_name(src.name)}"
        try:
            await _copy_content(access, src, pool_org, repo_name, f"重新收录自 {src_id}")
            await _sync_has_tools(access, src, pool_org, repo_name)
        except Exception as exc:
            await skill_audit.record(
                "featured.recurate", session=session, actor=access.user.id, repo=repo, on_behalf=True,
                result=skill_audit.FAILED, source=src_id, error=str(getattr(exc, "detail", exc))[:200],
            )
            raise
        if row is not None:
            row.recurated_at = _utcnow_iso()
            session.add(row)
            await session.commit()
    await skill_audit.record(
        "featured.recurate", session=session, actor=access.user.id, repo=repo, on_behalf=True, source=src_id,
    )


# ---------------------------------------------------------------------------
# 公司预装
# ---------------------------------------------------------------------------


class CompanyPresetItem(BaseModel):
    id: str
    repo_id: int
    display_name: str
    source: str  # featured | company
    missing: bool  # 仓库已经没了 / 换了（之后不会再替人装）
    set_by: str
    created_at: str
    inherited: bool = False  # 没有公司决策，继承渠道默认预装
    enabled: bool = True
    unavailable_reason: str | None = None


class CompanyPresetList(BaseModel):
    items: list[CompanyPresetItem]
    customized: bool = False
    revision: int = 0


class CompanyPresetRef(BaseModel):
    id: str
    repo_id: int


class CompanyPresetBaseline(BaseModel):
    baseline: list[CompanyPresetRef] | None = None
    expected_revision: int | None = None


class CompanyPresetRequest(CompanyPresetBaseline):
    skill_id: str


@router.get("/company-presets", response_model=CompanyPresetList)
async def list_company_presets(
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    company = await skill_authz.require_org_admin(access, fresh=False)
    rows = (await session.exec(
        select(CompanyPreset).where(
            CompanyPreset.company_org == company.lower(),
            # 来源在归档区里的不列（恢复后回来）：否则和同名新 skill 的那行撞成两个一样的 id
            CompanyPreset.repo_id.not_in(select(SkillArchive.repo_id)),
        ).order_by(CompanyPreset.id)
    )).all()
    names = await _people([r.set_by for r in rows])
    items = []
    inherited_paths = set()
    current = await company_presets.policy(session, company)
    if current is None:
        for repo in await company_presets.channel_defaults(access):
            if repo.id in {r.repo_id for r in rows}:
                continue
            name = gitea_service.public_skill_name(repo.name)
            inherited_paths.add((repo.owner_login.casefold(), name.casefold()))
            display = gitea_service.split_repo_description(repo.description, fallback=name)[0]
            items.append(CompanyPresetItem(
                id=f"{repo.owner_login}/{name}", repo_id=repo.id, display_name=display, source="featured", missing=False,
                set_by="", created_at="", inherited=True,
            ))
    shared = set((await session.exec(select(SkillScope.repo_id).where(
        SkillScope.scope_type == "org", SkillScope.scope_id == (access.tenant.org_id or "").lower(),
    ))).all())
    own_pool = pool_featured.own_pool_org(access)
    for r in rows:
        if (r.skill_org.casefold(), r.skill_name.casefold()) in inherited_paths:
            continue  # 活的渠道继承项已经占了这个路径，不再显示同名旧仓库的失效行。
        repo = None
        if settings.gitea_admin_token:
            try:
                repo = await access.client.get_repo(
                    r.skill_org, gitea_service.to_gitea_repo(r.skill_name), token=settings.gitea_admin_token
                )
            except GiteaError:
                repo = None
        missing = repo is None or repo.id != r.repo_id
        reason = "这个 skill 已删除或被替换" if missing else None
        if r.skill_org == company.lower() and r.repo_id not in shared:
            missing, reason = True, "这个 skill 未分享到全公司，暂不预装"
        elif gitea_service.is_pool_org(r.skill_org) and (not own_pool or r.skill_org.casefold() != own_pool.casefold()):
            missing, reason = True, "这个 skill 不属于公司当前渠道，暂不预装"
        display = r.skill_name if missing else gitea_service.split_repo_description(repo.description, fallback=r.skill_name)[0]
        items.append(CompanyPresetItem(
            id=f"{r.skill_org}/{r.skill_name}", repo_id=r.repo_id, display_name=display,
            source="featured" if gitea_service.is_pool_org(r.skill_org) else "company",
            missing=missing, unavailable_reason=reason, set_by=names.get(r.set_by, r.set_by), created_at=r.created_at,
        ))
    return CompanyPresetList(items=items, customized=current is not None, revision=current.revision if current else 0)


async def _edit_company_preset(access, session, skill_id: str, enabled: bool, baseline: CompanyPresetBaseline):
    assert access.user is not None
    company = await skill_authz.require_org_admin(access, fresh=True)
    if not settings.gitea_admin_token:
        raise HTTPException(503, "bh 未配置 admin token，无法设置公司预装")
    m = await skill_authz.member(access, fresh=True)
    if m is not None and (m.pool_id or "").casefold() != (access.tenant.pool_id or "").casefold():
        raise HTTPException(400, "公司渠道已变化，请重新登录后调整预装")
    org, name = _split_id(skill_id)
    async with skill_scopes.name_lock(company, "__company_preinstall__"):
        await skill_authz.require_org_admin(access, fresh=True)
        previous = await company_presets.policy(session, company)
        if enabled:
            repo = await company_presets.validate_source(session, access, company, skill_id)
        else:
            # 删除失效的既有项也允许；没有这条项时不把无关 DELETE 当作首次定制。
            existing = (await session.exec(select(CompanyPreset).where(
                CompanyPreset.company_org == company.lower(), CompanyPreset.skill_org == org.lower(),
                CompanyPreset.skill_name == name.lower(),
                CompanyPreset.repo_id.not_in(select(SkillArchive.repo_id)),
            ))).all()
            inherited = [] if previous else await company_presets.channel_defaults(access)
            if not existing and not any(r.owner_login.casefold() == org.casefold()
                                        and gitea_service.public_skill_name(r.name).casefold() == name.casefold() for r in inherited):
                return
        try:
            current = await company_presets.freeze(session, access, company,
                baseline=baseline.baseline, expected_revision=baseline.expected_revision)
            if enabled and previous is not None:
                duplicate = (await session.exec(select(CompanyPreset.id).where(
                    CompanyPreset.company_org == company.lower(), CompanyPreset.repo_id == repo.id,
                ))).first()
                if duplicate is not None:
                    return
            # CAS 串行化不同 worker 的编辑：陈旧页面不能覆盖另一管理员刚改过的清单。
            result = await session.exec(sa.update(type(current)).where(
                type(current).company_org == company.lower(), type(current).revision == current.revision,
            ).values(revision=current.revision + 1, updated_by=access.user.id, updated_at=_utcnow_iso()))
            if result.rowcount != 1:
                raise HTTPException(409, "公司预装清单已被修改，请刷新后重试")
            if enabled:
                # 保留归档中的旧仓库记录，恢复后仍能找回原来的公司配置。
                await session.exec(sa.delete(CompanyPreset).where(
                    CompanyPreset.company_org == company.lower(), CompanyPreset.skill_org == org.lower(),
                    CompanyPreset.skill_name == name.lower(), CompanyPreset.repo_id != repo.id,
                    CompanyPreset.repo_id.not_in(select(SkillArchive.repo_id)),
                ))
                found = (await session.exec(select(CompanyPreset.id).where(
                    CompanyPreset.company_org == company.lower(), CompanyPreset.repo_id == repo.id,
                ))).first()
                if found is None:
                    session.add(CompanyPreset(company_org=company.lower(), repo_id=repo.id,
                        skill_org=org.lower(), skill_name=name.lower(), set_by=access.user.id))
            else:
                await session.exec(sa.delete(CompanyPreset).where(
                    CompanyPreset.company_org == company.lower(), CompanyPreset.skill_org == org.lower(),
                    CompanyPreset.skill_name == name.lower(),
                    CompanyPreset.repo_id.not_in(select(SkillArchive.repo_id)),
                ))
            await session.commit()
        except IntegrityError as exc:
            await session.rollback()
            raise HTTPException(409, "公司预装清单已被修改，请刷新后重试") from exc
        except Exception:
            await session.rollback()
            raise
    invalidate_preset_sync(org_id=access.tenant.org_id or "")
    if previous is None:
        await skill_audit.record("preset.company.takeover", session=session, actor=access.user.id, org=company,
                                skill_name=name, source=skill_id)
    await skill_audit.record("preset.company.add" if enabled else "preset.company.remove", session=session,
                            actor=access.user.id, org=company, skill_name=name, source=skill_id)


@router.put("/company-presets", status_code=204)
async def add_company_preset(body: CompanyPresetRequest, access: SkillsAccess = Depends(require_skills_write),
                             session: AsyncSession = Depends(get_session)):
    await _edit_company_preset(access, session, body.skill_id, True, body)


@router.delete("/company-presets/{org}/{name}", status_code=204)
async def remove_company_preset(org: str, name: str, access: SkillsAccess = Depends(require_skills_write),
                                session: AsyncSession = Depends(get_session),
                                body: CompanyPresetBaseline | None = None):
    _validate_path_component(org, "org")
    _validate_path_component(name, "skill_name")
    await _edit_company_preset(access, session, f"{org}/{name}", False, body or CompanyPresetBaseline())

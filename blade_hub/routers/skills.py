"""Skill 路由——后端对接 Gitea。

写入能力刻意收窄：应用只承担 list / detail / files / download / fork / delete
+ org 管理；上传新版本、打 tag、编辑文件等内容写入操作交给 Gitea 自身（git push
或 Gitea Web 编辑）。

可见性模型:
- 登录用户：用自己的 PAT 调 Gitea，Gitea 真实判定权限——应用不再做 org 白名单。
- 匿名用户：用 admin token，但只能看 preset_orgs 下的 repo（service 层硬限制）。
- "我的"对应当前用户的 Gitea personal namespace（org == gitea_username）。

响应模型保持与重构前一致——SkillSummary / SkillDetail / FileListResponse 等
都不变，前端无需改 URL/字段。
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import logging
import re
from dataclasses import replace
from datetime import datetime, timezone
from typing import Annotated, Literal

import httpx

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
import sqlalchemy as sa
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from ..auth import bo_authz
from ..auth.db import get_user_db
from ..auth.gitea_provisioning import invalidate_preset_sync
from ..config import settings
from ..database import get_session
from ..gitea import service as gitea_service
from ..gitea.access import (
    display_starred_ids,
    SkillsAccess,
    fetch_repos_for_listing,
    get_skills_access,
    repos_from_shares,
    require_skills_write,
    rollback_repo as _rollback_repo,
    sync_files_to_branch,
)
from ..gitea.errors import GiteaError, GiteaNotFound
from ..gitea.models import GiteaPermissions, GiteaRepo
from ..reserved_orgs import is_reserved_org
from ..search import bm25 as bm25_search
from .. import skill_catalog, skill_stats
from .. import pool_featured, skill_aliases, skill_archive, skill_audit, skill_authz, skill_flows, skill_owners, skill_scopes
from ..skill_catalog_filters import InstallStatus, installation_for, make_facets, matches_category
from ..skill_catalog_queries import SortMode, as_repo, catalog_access, catalog_starred_skills, hydrate_live_repos
from ..showcase import SkillShowcase, validate_showcase_path
from ..skill_share_models import SkillShare
from ..skill_acl_models import PoolFeaturedItem, SkillScope
from ..models import (
    DiffEntry,
    DirListResponse,
    FileContentResponse,
    FileListResponse,
    SearchResponse,
    SearchResult,
    SkillDetail,
    SkillListResponse,
    UploadResponse,
    VersionDiffResponse,
    VersionListResponse,
)

from .. import company_presets

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/skills", tags=["skills"])

# Org/skill name 合法性：跟 Gitea 一致（字母数字 . _ -）
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][\w.-]*$")


def _validate_path_component(value: str, param_name: str) -> None:
    if not _SAFE_NAME_RE.match(value or ""):
        raise HTTPException(status_code=400, detail=f"Invalid {param_name}")
    # skill 名是"对外名"，不该带 skill-- 前缀（前缀只活在 Gitea 一侧）。
    # 否则 to_gitea_repo 会把 org/skill--x alias 到本应暴露为 org/x 的 repo。
    if param_name == "skill_name" and value.startswith(gitea_service.SKILL_REPO_PREFIX):
        raise HTTPException(status_code=400, detail="skill name must not start with skill--")


def _validate_repo_file_path(file_path: str) -> str:
    """禁止 path traversal / 绝对路径 / 空段——Gitea contents endpoint 拼装前必查。

    httpx 不一定规范化 `..`，但 Gitea / 中间代理可能会；任一行为下 `..` 都意味着
    跨 repo 读取风险。strip 后再走 segment 校验。
    """
    if not file_path:
        raise HTTPException(status_code=400, detail="file_path is required")
    if file_path.startswith("/") or "\\" in file_path:
        raise HTTPException(status_code=400, detail="file_path must be relative")
    parts = file_path.split("/")
    for seg in parts:
        if seg in ("", ".", ".."):
            raise HTTPException(status_code=400, detail="Invalid file_path segment")
        # NUL / control chars
        if any(ord(c) < 0x20 for c in seg):
            raise HTTPException(status_code=400, detail="Invalid file_path characters")
    return file_path


def _validate_repo_dir_path(dir_path: str) -> str:
    """目录路径校验：空串=仓库根（合法）；非空走与文件同款的 traversal 防护。"""
    if not dir_path:
        return ""
    return _validate_repo_file_path(dir_path)


# 访问上下文（SkillsAccess / get_skills_access / require_skills_write）与仓库
# 列举、写入、回滚都在 ../gitea/access.py——solution 与软件工厂模板复用同一套。


# 版本/tag 名：字母数字 . _ -（Gitea tag 允许更多，但收紧到安全集）
_VERSION_RE = re.compile(r"^[A-Za-z0-9][\w.-]*$")


def _validate_version(version: str) -> None:
    if not _VERSION_RE.match(version or "") or len(version) > 64:
        raise HTTPException(status_code=400, detail="Invalid version")


async def _list_all_tags(
    access: SkillsAccess, org: str, repo_name: str, *, token: str | None = None
) -> list[dict]:
    """翻页拉全部 tag——单页 list_tags 只回 100 条，version 数过百会丢老版本。"""
    tags: list[dict] = []
    page = 1
    while page <= 50:  # 安全上限：5000 个版本
        batch = await access.client.list_tags(
            org, repo_name, token=token or access.token, page=page, limit=100
        )
        tags.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return tags


async def _sync_skill_to_branch(
    access: SkillsAccess,
    *,
    org: str,
    repo_name: str,
    zip_bytes: bytes,
    branch: str = "main",
    message: str = "publish skill content",
) -> str | None:
    """把 zip 同步进 repo 的工作分支（一次 commit），**不打 tag**。

    返回新 commit 的 sha；无写操作（内容无变化）时返回 None。
    调用方已保证 repo 存在 + 用户有写权限。这是"发布=更新到 main 最新"的核心——
    检索/下载/展示都读 main，版本 tag 只是可选语义层（见 _upload_version）。
    """
    try:
        new_files = gitea_service.unpack_skill_zip(zip_bytes)
    except gitea_service.UploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    # 必须含 SKILL.md（大小写敏感）——详情/版本接口都按 SKILL_FILENAME="SKILL.md"
    # 严格读，写 skill.md 会变成"看不了"的空壳（Codex P2 反馈：放过小写仍会建出
    # 坏数据）。
    if "SKILL.md" not in new_files:
        raise HTTPException(status_code=400, detail="zip 里缺 SKILL.md")
    # flows/*.yaml 是固定流程（设计「工作流并入 Skill」§3）：三条写路径都经这里，
    # 坏流程在这一处拦住，不让它进仓库再在 ba 运行时炸。
    try:
        skill_flows.validate_skill_flows(new_files)
    except skill_flows.FlowError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    sha = await sync_files_to_branch(
        access, owner=org, repo_name=repo_name, files=new_files,
        branch=branch, message=message,
    )
    # 三条写路径都只写 default branch（检索/展示也只读它）。内容没变（sha None）也要
    # 对一次 topic——可能上次没写上
    await _sync_flow_topic(access, org, repo_name, branch)
    return sha


async def _sync_flow_topic(access: SkillsAccess, org: str, repo_name: str, branch: str) -> None:
    """按分支上 ``flows/main.yaml`` 的现状设/清 ``has-flow`` topic（列表页 ⚡ 徽标的数据源）。

    看分支而不是看本次 zip：同一仓库两次发布交错时（A 提交了流程、B 接着提交了没流程
    的内容、A 才走到这里），按 zip 会把 A 的旧结论写回去；按分支拿到的是最新提交的事实。

    与 ``has-tools`` 同款约定。best-effort：topic 写不上只 log——内容已经同步成功，
    详情页有 flows/main.yaml 的文件兜底，列表最多少个徽标到下次发布。
    设与清走同一条路，不会出现"设得上、清不掉"。

    只动 ``has-flow`` 这一个 topic（Gitea 的单 topic PUT/DELETE 端点），不整份替换——
    否则与管理员开关预装（只动 ``preset``）撞上时会互相盖掉对方的改动。
    """
    # 读分支与写 topic 之间串行:否则 A 读到"有流程"、B 发布无流程并对完 topic、A 才写回
    # 旧结论。独立的锁键,不与创建路径已持有的 name_lock 嵌套。
    # ponytail: 进程内锁,bh 单 uvicorn 足够;多 worker 时改成按 HEAD sha 比对重试
    async with skill_scopes.name_lock(org, f"{repo_name}#has-flow"):
        await _sync_flow_topic_locked(access, org, repo_name, branch)


async def _sync_flow_topic_locked(access: SkillsAccess, org: str, repo_name: str, branch: str) -> None:
    topic = gitea_service.TOPIC_HAS_FLOW
    try:
        flow_file = await access.client.get_file(
            org, repo_name, gitea_service.FLOW_MAIN_PATH, ref=branch, token=access.token
        )
        has_main_flow = flow_file is not None
        topics = await access.client.get_repo_topics(org, repo_name, token=access.token)
        if (topic in {t.lower() for t in topics}) == has_main_flow:
            return
        op = access.client.add_repo_topic if has_main_flow else access.client.remove_repo_topic
        try:
            await op(org, repo_name, topic, token=access.token)
        except GiteaNotFound:
            return  # 要删的 topic 已经不在了——目标状态已达成
        except GiteaError as exc:
            # 用户 PAT 对 org 仓库可能只有 push 没有 admin（Gitea 改 topics 要 admin 位）
            if exc.status_code != 403 or not settings.gitea_admin_token:
                raise
            await op(org, repo_name, topic, token=settings.gitea_admin_token)
    except GiteaError:
        logger.warning("同步 has-flow topic 失败 %s/%s", org, repo_name, exc_info=True)


async def _upload_version(
    access: SkillsAccess,
    *,
    org: str,
    repo_name: str,
    version: str,
    zip_bytes: bytes,
    branch: str = "main",
) -> None:
    """把 zip 同步进工作分支再对该 commit 打版本 tag（= 同步 + tag）。

    调用方已保证 repo 存在 + 用户有写权限。
    """
    # 先确认 tag 不存在，避免「改了工作分支才发现版本号重复」留下未 tag 的内容。
    # 与下面 create_tag 的 409 互为兜底（并发同名上传仍可能漏过这层检查）。
    existing = await _list_all_tags(access, org, repo_name)
    if any(t.get("name") == version for t in existing):
        raise HTTPException(status_code=409, detail=f"版本 {version} 已存在")

    sha = await _sync_skill_to_branch(
        access, org=org, repo_name=repo_name, zip_bytes=zip_bytes,
        branch=branch, message=f"upload version {version}",
    )
    # 有写操作就对新 commit sha 打 tag（避免并发把 tag 指向别人的 commit）；
    # 无写操作（内容没变）则对分支名打 tag。
    tag_target = sha or branch
    try:
        await access.client.create_tag(
            org, repo_name, tag_name=version, target=tag_target, token=access.token
        )
    except GiteaError as exc:
        if exc.status_code in (409, 422):
            raise HTTPException(status_code=409, detail=f"版本 {version} 已存在")
        logger.exception("打 tag 失败 %s/%s@%s", org, repo_name, version)
        raise HTTPException(status_code=500, detail="打 tag 失败")


# ---------------------------------------------------------------------------
# 可见性
# ---------------------------------------------------------------------------


def _enforce_anonymous_org_allowlist(org: str, access: SkillsAccess) -> None:
    """匿名访问时只放行 **skill 的** preset org。登录用户不受此限制——Gitea PAT
    会真实判定。

    必须按资源类型判，不能用「任意预置 org」：模板的预置 org 里可能躺着一个私有的
    skill-- 仓库（维护者直接 git push 的），放行之后匿名请求走 admin token，就能
    把它读出来。
    """
    if access.is_authenticated:
        return
    if org in _skill_presets():
        return
    raise HTTPException(status_code=404, detail=f"Org not found: {org}")


# Gitea 拉 star 失败时的哨兵：行为上等同空 set（is_installed=False，不影响展示），
# 但靠 `is _STARS_ERROR` 身份判定可与「真没 star（空 set）」区分开——installed_only
# 的 gate 据此 fail-open 放行，避免 Gitea 抖一下就误把已装用户挡在占位页。
_STARS_ERROR: frozenset[int] = frozenset()


async def _maybe_starred_ids(access: SkillsAccess, *, display_only: bool = False) -> set[int] | frozenset[int] | None:
    """登录用户拉一次 star 集合用于 is_installed 标注；匿名返回 None；
    Gitea 出错返回 _STARS_ERROR 哨兵（展示按空集，gate 按放行）。"""
    if not access.is_authenticated:
        return None
    try:
        if display_only:
            return await display_starred_ids(access)
        return await gitea_service.starred_repo_ids(access.client, token=access.token)
    except GiteaError:
        logger.exception(
            "拉 starred 列表失败 user=%s",
            access.user.id if access.user else None,
        )
        return _STARS_ERROR


# 未安装时返回给「内容」字段的占位提示（get 的 content / download 的 SKILL.md）。
# 与 search 的 installed_only 语义对齐：调用方传 installed_only=true 时，没安装就只
# 给提示、不给真内容，引导用户去能力中心安装。
_NOT_INSTALLED_NOTICE = (
    "# 该技能尚未安装\n\n"
    "技能 `{skill_id}` 你还没有安装，无法获取其内容。\n\n"
    "请前往**能力中心**安装该技能后再使用。\n"
)


def _not_installed_notice(skill_id: str) -> str:
    return _NOT_INSTALLED_NOTICE.format(skill_id=skill_id)


def _not_installed_zip(skill_id: str, top_dir: str) -> bytes:
    """未安装时 download 返回的 zip——SKILL.md 套一层顶层目录，和真 Gitea 归档结构
    （``<repo>/...``）一致：消费方（agent/编辑器）剥掉顶层目录后就拿到提示 SKILL.md，
    否则会因「顶层有裸文件」被拒。"""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{top_dir}/SKILL.md", _not_installed_notice(skill_id))
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


async def _company_org_for(access: SkillsAccess) -> str | None:
    """组织用户的 skill 该落在哪个 Gitea org；不适用时返回 None（走原路径）。

    条件：令牌里有 org_id、bh 持有 admin token（建仓要用）、且 bo 已把这个公司投影成
    Gitea org（用户在 bo 登录过就有）。任一不满足就退回个人空间并记日志——宁可暂时
    放错地方，也不让人建不了 skill。
    """
    org_id = access.tenant.org_id
    if not org_id or not access.can_write:
        return None
    if not settings.gitea_admin_token:
        logger.warning("用户 %s 属于组织 %s，但 bh 未配 admin token，skill 退回个人空间", access.user.id, org_id)
        return None
    slug = gitea_service.company_org_slug(org_id)
    try:
        exists = await access.client.get_org(slug, token=settings.gitea_admin_token) is not None
    except GiteaError:
        logger.exception("查公司 org %s 失败，skill 退回个人空间", slug)
        return None
    if not exists:
        logger.warning("公司 org %s 尚未由 bo 投影到 Gitea，用户 %s 的 skill 退回个人空间", slug, access.user.id)
        return None
    return slug


async def owners_for(session: AsyncSession, repos, user_id: str | None) -> dict[int, bool]:
    """这批仓库里登记过 owner 的 → 是不是我的；给 is_owner 判定用。

    按仓库查，不按调用者的公司查：平台管理员、换过公司的人看别家公司的 skill 时，
    也得以表为准，不能因为自己没有 org_id 就退回 admin 位。只有公司 org 里的才登记。
    查库失败不拖垮列表：返回空，is_owner 退回 admin 协作者位兜底。
    """
    ids = [r.id for r in repos if gitea_service.is_company_org(r.owner_login)]
    if not ids or not user_id:
        return {}
    try:
        return await skill_owners.mine(session, ids, user_id)
    except Exception:  # noqa: BLE001
        await session.rollback()
        logger.warning("查 skill owner 失败，本次按 Gitea 权限位判", exc_info=True)
        return {}


async def _owners_for(access: SkillsAccess, session: AsyncSession, repos) -> dict[int, bool]:
    return await owners_for(session, repos, access.user.id if access.user else None)


async def _limit_scope_panel(detail: SkillDetail, access: SkillsAccess) -> SkillDetail:
    """「分享范围」入口只亮给接口真会放行的人：是 owner 还不够，得是这家公司的人
    （平台 / Gitea 管理员、换了公司的人在没登记 owner 的老 skill 上也有 admin 位），
    且 bh 配了 admin token（没配的话每次勾选都是 503）。bo 里是否在职留给接口运行时判。
    """
    org = detail.id.split("/", 1)[0]
    if (
        not detail.can_manage_scopes
        and detail.is_owner is True
        and access.gitea_username
        and org.casefold() == access.gitea_username.casefold()
        and access.tenant.org_id
        and settings.gitea_admin_token
    ):
        # 组织用户自己名下的 skill：也能分享——第一次分享时会迁进公司（skill_migrate）
        return detail.model_copy(update={"can_manage_scopes": True, "access_level": "owner"})
    mine = gitea_service.company_org_slug(access.tenant.org_id or "")
    in_my_company = (
        bool(access.tenant.org_id)
        and bool(settings.gitea_admin_token)
        and mine.casefold() == org.casefold()
    )
    # 转让：owner 之外，本公司的组织管理员也能（代行，接口再问 bo）——没登记 owner 的老 skill、
    # owner 已离职的 skill 只能靠他
    # 只认登记的 owner：没登记的老 skill 上有 admin 位的人能分享，但转让 / 删除接口只认登记
    # （recorded_only），亮了也是 403
    can_transfer = in_my_company and gitea_service.is_company_org(org) and (
        (detail.can_manage_scopes and detail.owner_recorded) or await skill_authz.show_company_admin(access, org)
    )
    update = {
        "can_manage_scopes": detail.can_manage_scopes and in_my_company, "can_transfer": can_transfer,
        # write 只指「公司 skill 分享给我可写」：精选上平台管理员的 can_manage 是提权来的，不算
        "access_level": "owner" if detail.is_owner is True
        else "write" if detail.can_manage and gitea_service.is_company_org(org) else "read",
    }
    if gitea_service.is_company_org(org):
        # 删除和转让同一批人：owner，或本公司的组织管理员。原 owner 转让后还有可写权限，别再亮删除
        update["can_delete"] = can_transfer
    return detail.model_copy(update=update)


async def _limit_legacy_share(detail: SkillDetail, session: AsyncSession, org: str, skill_name: str) -> SkillDetail:
    """公司名下的 skill：没有存量点对点分享就不亮老的分享弹窗（里面只能撤回，空的没意义）。"""
    if not detail.can_share or detail.can_add_share:
        return detail
    try:
        has_legacy = (
            await session.exec(
                select(SkillShare.id)
                .where(
                    sa.func.lower(SkillShare.skill_org) == org.lower(),
                    sa.func.lower(SkillShare.skill_name) == skill_name.lower(),
                )
                .limit(1)
            )
        ).first() is not None
    except Exception:  # noqa: BLE001
        await session.rollback()
        logger.warning("查存量点对点分享失败 %s/%s", org, skill_name, exc_info=True)
        has_legacy = True  # 查不了就留着入口：多一个空弹窗，好过撤不掉
    return detail if has_legacy else detail.model_copy(update={"can_share": False})


def _skill_presets() -> list[str]:
    """skill 的预置 org。模板 org（repo_prefix: template--）下一个 skill 都没有，
    扫它是白翻页，露到 org 选择器里更是干扰。"""
    return gitea_service.preset_org_names(gitea_service.SKILL_REPO_PREFIX)


async def _skill_presets_for(access: SkillsAccess) -> list[str]:
    """这个人看到的"精选"是哪个 org（docs/BH重构设计-skill权限 §7）。

    令牌里带渠道、且 bo 已把渠道投影成 Gitea org → 只看本渠道的 pool-<id>（没有平台级
    精选，每人只属于一个渠道）。匿名、老令牌、渠道 org 还没投影出来 → 退回 presets.yaml
    的全局精选，行为和今天一样。
    """
    if not access.is_authenticated:
        return _skill_presets()
    return await presets_for_pool(access.client, access.token, access.tenant.pool_id)


async def presets_for_pool(client, token: str, pool_id: str | None) -> list[str]:
    """按渠道解析精选 org；/me/skills 那种只有 GiteaSession 的调用方也用它。
    渠道 org 未投影（或不是 bo 投影的）→ 退回 presets.yaml 的全局精选。"""
    slug = await gitea_service.resolve_pool_org(client, token, pool_id)
    return [slug] if slug else _skill_presets()


def _is_skill_preset_org(org: str) -> bool:
    # casefold：Gitea 解析 org 名不分大小写（同 is_reserved_org 的理由）
    return org.casefold() in {p.casefold() for p in _skill_presets()}


async def _can_admin_presets(access: SkillsAccess, *, fresh: bool) -> bool:
    return access.can_write and bool(settings.gitea_admin_token) and await bo_authz.is_platform_admin(access, fresh=fresh)


async def _elevate_for_preset(access: SkillsAccess, org: str) -> SkillsAccess:
    """平台管理员写**精选（skill 预置）org** 时，把 token 换成 admin token。

    管理员的个人 PAT 在预置 org 里没有写权限（org 由 bootstrap 用 admin token 铺设），
    不提权就只能绕去 Gitea 用超管账号改、或重灌 skill-seed。提权范围刻意收窄：只限
    skill 的预置 org（模板 org 不算），repo 名又恒带 skill-- 前缀——admin token 碰不到
    别的东西。其余 org 原样返回，仍由 Gitea 按用户 PAT 判权。

    ⚠️ 提权后的 access 只能用于**写 repo**；star/unstar 这类按人记的操作必须用原 access。
    """
    if _is_skill_preset_org(org) and await _can_admin_presets(access, fresh=True):
        logger.info(
            "管理员提权写精选 org=%s user=%s", org, access.user.id if access.user else "?"
        )
        return replace(access, token=settings.gitea_admin_token)
    return access


async def _elevate_featured(access: SkillsAccess, org: str) -> SkillsAccess:
    """精选的建仓、删仓、开关预装：平台管理员管 presets.yaml 的精选 org（_elevate_for_preset），
    渠道管理员管本渠道的 ``pool-<id>``、平台管理员管任意渠道的（bo 此刻确认后换 admin token）。其余原样返回。

    和 _elevate_for_preset 一样，提权后的 access 只能用来写仓库，star 之类按人记的不能用。
    """
    writer = await _elevate_for_preset(access, org)
    if writer is not access or not gitea_service.is_pool_org(org):
        return writer
    # 名字对上还不够：bo 投影之前同名的 org 可能被人自建过（public），不能拿 admin token 去改它
    # 平台管理员可以管别的渠道的：是不是 bo 投影的按 org 本身查，不按调用者自己的渠道
    if await pool_featured.is_curator(access, org, fresh=True) and await pool_featured.projected_pool_org(access, org):
        logger.info("渠道管理员提权写精选 org=%s user=%s", org, access.user.id if access.user else "?")
        return replace(access, token=settings.gitea_admin_token)
    return access


async def _elevate_content(access: SkillsAccess, org: str) -> SkillsAccess:
    """改 skill 内容（同步 main、上传版本、设正式版）用的 token。presets.yaml 的精选 org 同
    _elevate_for_preset；**别的渠道**的精选由平台管理员管，他不在那个渠道里、自己的 PAT 写不了，
    走 _elevate_featured（bo 此刻确认 + 确是 bo 投影的渠道 org）。自己渠道的渠道管理员
    在 curators 团队里，照旧用自己的 PAT；单独的平台管理员须实时确认角色后代写。"""
    writer = await _elevate_for_preset(access, org)
    if writer is not access or not gitea_service.is_pool_org(org):
        return writer
    if pool_featured.is_own_pool(access, org):
        # 渠道管理员的 PAT 有 curators 写权限；单独的超管没有，须实时确认平台角色后代写。
        if not await pool_featured.current_platform_curator(access):
            return writer
    return await _elevate_featured(access, org)


def _by_curator(access: SkillsAccess, writer: SkillsAccess, org: str) -> bool:
    """这次写是渠道管理员代渠道做的（审计里记成代行）。"""
    return writer is not access and gitea_service.is_pool_org(org)


async def _mark_admin_manageable(detail: SkillDetail, access: SkillsAccess, org: str) -> SkillDetail:
    """精选 skill 对平台管理员 / 本渠道的渠道管理员亮出管理入口（can_manage）——Gitea 按其个人
    PAT 报的可能没有删、开关预装的权限，但写路径会提权，两边口径必须一致。can_share 不动：精选本就公开。"""
    if (_is_skill_preset_org(org) and await _can_admin_presets(access, fresh=False)) or (
        gitea_service.is_pool_org(org) and await pool_featured.is_curator(access, org, fresh=False)
    ):
        return detail.model_copy(update={"can_manage": True, "can_set_preinstalled": True})
    return detail


@router.get("/orgs")
async def list_orgs(
    access: SkillsAccess = Depends(get_skills_access),
    session: AsyncSession = Depends(get_session),
    include_catalog_orgs: bool = False,
):
    """可见 org + 渲染元数据。

    - 匿名：只列 preset orgs。
    - 登录：preset orgs + 用户加入的 Gitea orgs + 自己的 namespace。
    """
    preset = await _skill_presets_for(access)
    # 「展示成 preset 的那批」按资源类型分（上面），但「不许用户往里建的那批」与
    # 资源类型无关——模板的 preset org 也是预置空间。两者用同一份会出岔子：用户若
    # 是模板 org 的成员，它就会以 can_author=true 出现在归属下拉里，而建仓路由用
    # is_reserved_org() 一律 403。选择器给出的选项必须都是真能用的。
    # org slug → 展示名（full_name，可中文）。preset 各 get_org 拉一次；登录用户
    # 参与的 org 从 list_my_orgs 一把拿到。
    display_by_slug: dict[str, str] = {}
    user_orgs_names: list[str] = []
    # 本公司 org（org-<org_id>）：bo 投影时把用户放进 all 团队，所以 list_my_orgs 里有它——
    # 不再额外用 admin token 查一次（那条路每次列表都会打 warning，且依赖 PAT 已配发）。
    # 取 Gitea 拼写的 username，display_name / 比较都用它，不用令牌里的大小写。
    company: str | None = None
    if access.is_authenticated:
        try:
            my_orgs = await access.client.list_my_orgs(token=access.token)
            # 必须用 is_reserved_org（casefold），不能拿集合做逐字比较：配置里写
            # software-factory 而 Gitea 规范化成 Software-Factory 时，逐字比较放行，
            # 于是它带着 can_author=true 进了归属下拉，而建仓路由用的 casefold 判据
            # 会一律 403——选择器给出的选项必须都是真能用的。
            user_orgs_names = [
                o.username for o in my_orgs if not is_reserved_org(o.username)
            ]
            for o in my_orgs:
                if o.full_name:
                    display_by_slug[o.username] = o.full_name
            if access.tenant.org_id:
                want = gitea_service.company_org_slug(access.tenant.org_id).casefold()
                company = next((o.username for o in my_orgs if o.username.casefold() == want), None)
        except GiteaError:
            logger.exception("list_my_orgs 失败 user=%s", access.user.id)

    for p in preset:
        try:
            org_info = await access.client.get_org(p, token=access.token)
        except GiteaError:
            org_info = None
        if org_info is not None and org_info.full_name:
            display_by_slug[p] = org_info.full_name

    # 公司 org 是保留前缀（上面被滤掉了），但列表页要靠它出「组织」页签、卡片要它的
    # 展示名，所以带上；can_author 刻意不给——fork / 模板上传都拿 can_author 当选项，
    # 而那两条路对保留 org 一律 403。skill 上传不用选：create_skill 自动落公司 org。
    orgs = preset + user_orgs_names
    if company:
        orgs.append(company)
    if access.gitea_username and access.gitea_username not in orgs:
        orgs.append(access.gitea_username)

    joined = set(user_orgs_names)
    preset_set = {p.casefold() for p in preset}
    admin_presets = await _can_admin_presets(access, fresh=False)
    curator = await pool_featured.is_curator(access, fresh=False) if access.is_authenticated else False
    own_pool = (pool_featured.own_pool_org(access) or "").casefold()
    options = []
    for org in orgs:
        is_personal = org == access.gitea_username
        if is_personal:
            kind = "personal"
        elif org.casefold() in preset_set:
            kind = "preset"
        elif org == company:
            kind = "company"
        else:
            kind = "org"
        options.append(
            {
                "id": org,
                "display_name": "我的" if is_personal else display_by_slug.get(org, org),
                "kind": kind,
                "is_mine": is_personal,
                # can_author = 能在此空间新建 skill：个人空间，或用户已加入的非 preset
                # org（preset 由运维铺设）。前端新建归属选择器据此过滤。
                "can_author": is_personal or org in joined,
                # 平台管理员可往精选 org 里**新建 skill**（写时提权，见 _elevate_for_preset）。
                # 刻意不并进 can_author：fork 对话框、模板上传也拿 can_author 当选项，
                # 那两条路不提权，并进去就成了「选得到、点了 403」。
                # 只对 presets.yaml 的精选 org 成立：渠道 org 的写权限走 bo 投影的 curators
                # 团队（Gitea 判），bh 不提权，别把它标成"管理员可建"再让人点了 403。
                # 本渠道的渠道管理员同理可往自己渠道的 pool org 里建（bh 判定后提权，见 _elevate_featured）。
                "can_author_preset_skill": (admin_presets and _is_skill_preset_org(org))
                or (curator and org.casefold() == own_pool),
            }
        )
    # tenant_mode：新令牌（带渠道）的用户，前端把 org chip 换成「个人 / 精选 / 组织」三页签。
    # has_shared：有人点对点分享给我——「组织」页签是否出现的依据之一；前端只拉前 1000 条
    # 列表、分享的排在后面，不能靠那一页推断。只查表不复核 Gitea，够用（页签空着不算错）。
    # 老的自建 org（我加入的、非保留的）里别人的 skill 也归「组织」页签
    has_shared = bool(user_orgs_names)
    if not has_shared and access.is_authenticated and access.user is not None:
        has_shared = (
            await session.exec(
                select(SkillShare.id).where(SkillShare.recipient_user_id == access.user.id).limit(1)
            )
        ).first() is not None
    if include_catalog_orgs and await skill_catalog.ready(session):
        live_direct = {repo.id for repo, _ in await _shared_to_me_repos(access, session)}
        scope = await catalog_access(session, access, _skill_presets(), direct_ids=live_direct, include_stars=False)
        if access.tenant.pool_id and not has_shared:
            has_shared = await scope.query(tab="shared").count(session) > 0
        elif not access.tenant.pool_id:
            for slug, display in await scope.query().orgs(session):
                if slug in orgs:
                    continue
                orgs.append(slug)
                options.append({
                    "id": slug, "display_name": display, "kind": "org", "is_mine": False,
                    "can_author": False, "can_author_preset_skill": False,
                })
    return {
        "orgs": orgs,
        "org_options": options,
        "tenant_mode": bool(access.tenant.pool_id),
        "has_shared": has_shared,
        # 管理员入口改由 /skills/admin-roles 给（侧栏「Skill 管理」）
    }


@router.get("/categories", dependencies=[Depends(skill_catalog.catalog_read_context)])
async def list_categories(
    access: SkillsAccess = Depends(get_skills_access),
    session: AsyncSession = Depends(get_session),
):
    """当前可见 skill 已用到的分类，供编辑分类时复用。"""
    if await skill_catalog.ready(session):
        scope = await catalog_access(session, access, _skill_presets(), include_stars=False)
        facets = await scope.query().facets(session)
        return {"categories": facets.categories}
    repos = await fetch_repos_for_listing(access, org=None, preset_orgs=await _skill_presets_for(access))
    cats: list[str] = []
    seen: set[str] = set()
    for repo in repos:
        if not gitea_service.is_skill_repo(repo.name):
            continue
        cat = (repo.website or "").strip()
        if cat and cat not in seen:
            seen.add(cat)
            cats.append(cat)
    cats.sort()
    return {"categories": cats}


# 翻页拉取的安全上限——避免极端情况下无限翻页。混存非 skill repo 后必须翻全
# 才能保证 skill 不被前几页的非 skill repo 挤掉。
async def _shared_to_me_repos(access: SkillsAccess, session: AsyncSession) -> list[tuple]:
    """当前用户被点对点分享的 skill repo。返回 (repo, 分享者 bh 用户名)。

    可见性由 skill_shares 表驱动——Gitea 的 /user/repos 不返回协作者 repo。
    """
    if not access.is_authenticated or access.user is None:
        return []
    rows = (
        await session.exec(
            select(SkillShare).where(SkillShare.recipient_user_id == access.user.id)
        )
    ).all()
    by_repo = {
        (r.skill_org, gitea_service.to_gitea_repo(r.skill_name)): r.sharer_user_id
        for r in rows
    }
    udb = get_user_db()
    out: list[tuple] = []
    for repo in await repos_from_shares(access, list(by_repo)):
        if not gitea_service.is_skill_repo(repo.name):
            continue
        sharer_uid = by_repo.get((repo.owner_login, repo.name))
        sharer = udb.get_by_id(sharer_uid) if sharer_uid else None
        out.append((repo, sharer.username if sharer else None))
    return out


async def _share_sources(access: SkillsAccess, session: AsyncSession, repos: list, direct_ids=()) -> dict[int, list[str]]:
    """只标记当前可见仓库的实际分享来源；小组按当前有效归属过滤，批量读一次范围表。"""
    found = {r.id: {"direct"} for r in repos if r.id in direct_ids}
    if session is None or not access.is_authenticated or access.user is None or not repos:
        return {rid: sorted(values) for rid, values in found.items()}
    member = await skill_authz.member(access, fresh=False, stale_ok=False)
    company = member.org_id if member is not None else access.tenant.org_id
    teams = member.team_ids if member is not None else frozenset()
    targets = []
    if company:
        targets.append(sa.and_(SkillScope.scope_type == "org", SkillScope.scope_id == company.lower()))
    if teams:
        targets.append(sa.and_(SkillScope.scope_type == "team", SkillScope.scope_id.in_([t.lower() for t in teams])))
    if targets:
        repo_ids = list({r.id for r in repos})
        for start in range(0, len(repo_ids), 500):
            for row in (await session.exec(select(SkillScope).where(
                SkillScope.repo_id.in_(repo_ids[start:start + 500]), sa.or_(*targets),
            ))).all():
                found.setdefault(row.repo_id, set()).add("company" if row.scope_type == "org" else "team")
    return {rid: [kind for kind in ("company", "team", "direct") if kind in values]
            for rid, values in found.items()}


def _summary_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    except ValueError:
        return None


def _sort_summaries(summaries: list, sort: str) -> None:
    now = datetime.now(timezone.utc)
    max_recent = max((s.recent_call_count for s in summaries), default=0)
    max_installs = max((s.install_count for s in summaries), default=0)

    def score(s):
        if sort == "installs":
            return s.install_count
        if sort == "calls":
            return s.call_count
        updated = _summary_date(s.updated_at)
        if sort == "newest":
            return (updated or _summary_date(s.created_at) or
                    datetime.min.replace(tzinfo=timezone.utc)).timestamp()
        age = max(0, (now - updated).total_seconds() / 86400) if updated else 90
        return (0.5 * s.recent_call_count / max_recent if max_recent else 0) + (
            0.3 * s.install_count / max_installs if max_installs else 0
        ) + 0.2 * max(0, 1 - age / 90)

    summaries.sort(key=lambda summary: summary.id)
    summaries.sort(key=score, reverse=True)


async def _list_counts(session: AsyncSession | None, summaries: list) -> dict[str, tuple[int, int]]:
    if session is None:
        return {}
    try:
        return await skill_stats.list_call_counts(session, [row.id for row in summaries])
    except Exception:
        await session.rollback()
        logger.warning("批量回填调用量失败", exc_info=True)
        return {}


@router.get("", response_model=SkillListResponse, dependencies=[Depends(skill_catalog.catalog_read_context)])
async def list_skills(
    response: Response,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    org: str | None = Query(None),
    tab: Literal["default", "mine", "featured", "shared"] | None = Query(
        None, description="只要某个页签的：mine=我是 owner 的 / featured=精选 / shared=别人分享给我的"
    ),
    access: SkillsAccess = Depends(get_skills_access),
    session: AsyncSession = Depends(get_session),
    share_source: Literal["company", "team", "direct"] | None = None,
    category: str | None = None,
    exclude_org: Annotated[list[str] | None, Query()] = None,
    install_status: InstallStatus | None = None,
    include_facets: bool = False,
    sort: SortMode = "mix",
):
    if access.is_authenticated:
        response.headers["Cache-Control"] = "private, no-store"

    if org:
        _validate_path_component(org, "org")
        _enforce_anonymous_org_allowlist(org, access)

    if tab == "default":
        tab = "mine" if access.tenant.pool_id else None
    if share_source and tab != "shared":
        raise HTTPException(400, "分享来源筛选只适用于组织页签")
    indexed = await skill_catalog.ready(session)
    indexed_listing = indexed and (
        org is None or not access.is_authenticated or gitea_service.is_user_namespace(org, access.gitea_username)
    )
    if indexed_listing:
        shared_by_id = dict(
            (repo.id, sharer) for repo, sharer in await _shared_to_me_repos(access, session)
        ) if org is None else {}
        scope = await catalog_access(
            session, access, _skill_presets(), direct_ids=shared_by_id.keys(), live_stars=bool(install_status),
        )
        presets = scope.presets
        starred_ids = scope.starred_ids
        query = scope.query(org=org, tab=tab, share_source=share_source, exclude_org=exclude_org or (), ranked=False)
        facets = await query.facets(session) if include_facets else None
        installation = await installation_for(access, session, starred_ids) if install_status else None
        query = query.filtered(category=category, install_status=install_status, installation=installation)
        page_repos, total, owners, sources = await scope.page(session, query, limit=limit, offset=offset, sort=sort)
    else:
        presets = await _skill_presets_for(access)
        # 两个独立的 Gitea 读取并行，数据库会话只在当前任务中使用。
        all_repos, starred_ids = await asyncio.gather(
            fetch_repos_for_listing(access, org=org, preset_orgs=presets),
            _maybe_starred_ids(access, display_only=not install_status),
        )
        # Explicit legacy namespaces retain Gitea's live visibility.
        all_repos = [r for r in all_repos if gitea_service.is_skill_repo(r.name)]
        if indexed:
            all_repos = await hydrate_live_repos(session, all_repos)

        # 把「分享给我的」skill 拼进总列表（仅"全部"视图，按 org 过滤时不注入别处的）。
        # 已有可见性的也保留直接分享来源；同一仓库只展示一次。
        shared_by_id: dict[int, str | None] = {}
        if org is None:
            existing_ids = {r.id for r in all_repos}
            for repo, sharer in await _shared_to_me_repos(access, session):
                shared_by_id[repo.id] = sharer
                if repo.id not in existing_ids:
                    all_repos.append(repo)
                    existing_ids.add(repo.id)

        sources = None
        excluded = set(exclude_org or ())
        all_repos = [repo for repo in all_repos if repo.owner_login not in excluded]

        if tab is not None:
            owners = await _owners_for(access, session, all_repos)
            all_repos = [
                r for r in all_repos
                if gitea_service.repo_tab(
                    r, gitea_username=access.gitea_username, pool_orgs=presets, owners=owners
                ) == tab
            ]
            if share_source:
                sources = await _share_sources(access, session, all_repos, shared_by_id)
                all_repos = [r for r in all_repos if share_source in sources.get(r.id, [])]

        facets = make_facets(gitea_service.repo_category(r) for r in all_repos) if include_facets else None
        if category is not None:
            all_repos = [r for r in all_repos if matches_category(r, category)]
        if install_status:
            installation = await installation_for(access, session, starred_ids)
            all_repos = [
                r for r in all_repos if installation.matches(
                    r, await gitea_service.topics_for_listing(access.client, r, token=access.token), install_status
                )
            ]
        candidates = [gitea_service.repo_to_summary(
            repo, topics=repo.topics or [], gitea_username=access.gitea_username,
            starred_repo_ids=starred_ids,
        ) for repo in all_repos]
        counts = await _list_counts(session, candidates)
        for candidate in candidates:
            candidate.call_count, candidate.recent_call_count = counts.get(candidate.id, (0, 0))
        _sort_summaries(candidates, sort)
        repos_by_id = {
            f"{repo.owner_login}/{gitea_service.public_skill_name(repo.name)}": repo for repo in all_repos
        }
        total = len(candidates)
        page_repos = [repos_by_id[row.id] for row in candidates[offset : offset + limit]]
        if tab is None:
            owners = await _owners_for(access, session, page_repos)

        if sources is None:
            sources = await _share_sources(access, session, page_repos, shared_by_id)
    summaries = []
    for repo in page_repos:
        topics = await gitea_service.topics_for_listing(
            access.client, repo, token=access.token
        )
        summary = gitea_service.repo_to_summary(
            repo,
            topics=topics,
            gitea_username=access.gitea_username,
            starred_repo_ids=starred_ids,
            pool_orgs=presets,
            owners=owners,
        )
        summary.share_sources = sources.get(repo.id, [])
        if repo.id in shared_by_id:
            summary.shared_by = shared_by_id[repo.id]
        summaries.append(summary)

    if indexed_listing:
        counts = await _list_counts(session, summaries)
    for summary in summaries:
        summary.call_count, summary.recent_call_count = counts.get(summary.id, (0, 0))

    await company_presets.apply_company_locks(session, summaries, page_repos,
        org_id=access.tenant.org_id, pool_id=access.tenant.pool_id)
    return SkillListResponse(skills=summaries, total=total, offset=offset, limit=limit, facets=facets)


@router.post("", response_model=UploadResponse, status_code=201)
async def create_skill(
    display_name: str = Form(..., description="skill 中文/展示名"),
    version: str | None = Form(None, description="可选版本号；给了才打 tag，不给只同步 main"),
    org: str = Form("", description="归属 org slug；空=个人空间"),
    file: UploadFile = File(..., description="skill 内容 zip"),
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """新建 skill = 建 repo + 首次上传内容到 main。归属可选：

    - org 空 / 等于个人 namespace → 建在用户个人空间
    - org 给定 → 建在该 org（用户须对其有建 repo 权限，否则 Gitea 403）

    version 可选：不给（默认）= 只把内容同步到 main、不打 tag（"发布=更新到最新"的
    简单模型）；给了才额外打版本 tag。repo slug 由中文名转拼音得到（加 skill-- 前缀）。
    """
    assert access.gitea_username is not None
    if version is not None:
        _validate_version(version)
    slug = gitea_service.pinyin_slug(display_name)
    repo_name = gitea_service.to_gitea_repo(slug)

    target_org = org.strip()
    # Gitea 解析 namespace 不分大小写：ALICE 就是 alice 的个人空间
    in_org = bool(target_org) and target_org.casefold() != access.gitea_username.casefold()
    # 组织用户：不指定 org、或指定的就是自己公司时，落到公司 org（用 admin token 建仓，
    # 再把创建者加成 admin 协作者）。指定了别的 org（精选 / 老的自建组织）走原路径。
    company_org = await _company_org_for(access)
    # Gitea 解析 org 名不分大小写，比较也得 casefold，否则 ORG-O28 会漏到老路径建成公开仓库
    in_company = company_org is not None and (not in_org or target_org.casefold() == company_org.casefold())
    if in_company:
        in_org, target_org, writer = True, company_org, access
    elif in_org:
        _validate_path_component(target_org, "org")
        # preset org 由运维铺设，不让普通用户往里建
        # 写侧用「平台保留」这个与资源类型无关的判据：模板的预置 org 同样不许
        # 用户往里建 skill。例外：平台管理员可往 skill 的精选 org 里建（提权写）。
        writer = await _elevate_featured(access, target_org)
        if is_reserved_org(target_org) and writer is access:
            raise HTTPException(status_code=403, detail="不能在预置组织下新建 skill")
    else:
        writer = access
    owner = target_org if in_org else access.gitea_username

    zip_bytes = await file.read()
    if len(zip_bytes) > gitea_service.MAX_UPLOAD_TOTAL_BYTES:
        raise HTTPException(status_code=400, detail="上传文件过大")

    # 先校验 zip，避免建了 repo 才发现内容非法 → 在空间里留下用不了的孤儿 repo。
    # flows/*.yaml 同理：坏流程要在建仓之前就拦住，不能靠建完再回滚。
    try:
        unpacked = gitea_service.unpack_skill_zip(zip_bytes)
        skill_flows.validate_skill_flows(unpacked)
    except (gitea_service.UploadError, skill_flows.FlowError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # 从 SKILL.md frontmatter 拿 description 作简介，与 display_name 拼成
    # "展示名\n简介"——列表卡片副标题用次行（见 repo_to_summary 拆分约定）。
    blurb = ""
    skill_md_bytes = unpacked.get("SKILL.md") or unpacked.get("skill.md")
    if skill_md_bytes:
        try:
            parsed = gitea_service.parse_skill_md_text(
                skill_md_bytes.decode("utf-8", errors="replace"), fallback_id=""
            )
            blurb = " ".join(parsed.description.split())  # 折叠空白成一行
        except Exception:
            blurb = ""
    name_clean = display_name.strip()
    repo_description = f"{name_clean}\n{blurb}" if blurb else name_clean

    # 公司 skill：从建仓到首次上传完成，全程拿着按名字的锁（和同名的删除、分享排队）。
    # 这几步都按名字寻址、都用 admin token 或创建者的 admin 位；中途放锁的话，仓库若被
    # 删掉、别人同名新建，后面的加协作者 / 上传就会落到别人的仓库上。
    async with contextlib.AsyncExitStack() as held:
        assert access.user is not None  # require_skills_write 已保证
        await held.enter_async_context(_audit_create_failure(session, access.user.id, owner, slug))
        if in_company:
            await held.enter_async_context(skill_scopes.name_lock(target_org, repo_name))
        # auto_init=True 先让 main 分支存在（带个占位 README），首次上传会把它同步成
        # zip 内容（README 不在 zip 里 → 被 delete）。比 auto_init=False 省掉"空 repo
        # 无 main 分支"的边界。
        try:
            if in_company:
                # 私有仓库 + 创建者 admin 协作者：此时能看到它的只有创建者和 org 的 Owners
                # （只有 bo 的管理员账号）。之后分享 = 把仓库加进 Team / all 团队，仓库不动。
                created = await access.client.create_repo_in_org(
                    target_org, repo_name, token=settings.gitea_admin_token,
                    description=repo_description, auto_init=True, private=True,
                )
                try:
                    await access.client.add_collaborator(
                        target_org, repo_name, access.gitea_username,
                        permission="admin", token=settings.gitea_admin_token,
                    )
                except GiteaError:
                    await _rollback_company_repo(access, target_org, repo_name, created.id, held=True)
                    raise
            elif in_org:
                created = await access.client.create_repo_in_org(
                    target_org, repo_name, token=writer.token,
                    description=repo_description, auto_init=True,
                    # 渠道精选和收录一样建私有：只给渠道里的人看（members 团队），不能经直链被外面读到
                    private=_by_curator(access, writer, target_org),
                )
            else:
                created = await access.client.create_user_repo(
                    repo_name, token=access.token,
                    description=repo_description, auto_init=True,
                )
        except GiteaError as exc:
            if exc.status_code in (409, 422):
                raise HTTPException(status_code=409, detail=f"该空间已有同名 skill：{slug}")
            if exc.status_code == 403:
                raise HTTPException(status_code=403, detail="无权在该组织下新建 skill")
            if exc.status_code == 404:
                raise HTTPException(status_code=404, detail=f"组织不存在: {target_org}")
            logger.exception("建 skill repo 失败 %s/%s", owner, repo_name)
            raise HTTPException(status_code=500, detail="后端调用失败")

        # 首次上传失败 → 回滚删掉刚建的 repo，否则该 slug 被占用且用户无法从 bh 清理。
        # org repo 下「能建」未必「能删」（取决于 team 配置），用户 PAT 删失败时退回
        # admin token 兜底，保证不留孤儿。
        try:
            if version is not None:
                await _upload_version(
                    writer, org=owner, repo_name=repo_name,
                    version=version, zip_bytes=zip_bytes, branch="main",
                )
            else:
                await _sync_skill_to_branch(
                    writer, org=owner, repo_name=repo_name,
                    zip_bytes=zip_bytes, branch="main",
                )
        except Exception:
            if in_company:
                await _rollback_company_repo(access, owner, repo_name, created.id, held=True)
            else:
                await _rollback_repo(writer, owner, repo_name)
            raise
        # 渠道管理员直接在精选里新建：记来历（没有来源），精选管理页靠它显示收录人
        if _by_curator(access, writer, owner):
            try:
                session.add(PoolFeaturedItem(
                    repo_id=created.id, pool_org=owner.lower(), skill_name=slug.lower(), curated_by=access.user.id,
                ))
                await session.commit()
            except Exception:  # noqa: BLE001
                # 来历是管理页认收录人的唯一依据、事后补不回来：记不上就撤销这次新建，让人重试
                await session.rollback()
                logger.exception("登记精选来历失败 %s/%s，撤销新建", owner, slug)
                await _rollback_repo(writer, owner, repo_name)
                raise HTTPException(status_code=500, detail="新建精选失败（登记来历出错），已撤销，请重试")
        # 登记 owner：只记公司 org 里的（个人空间的仓库在谁名下就是谁的；精选的 owner 是渠道
        # 这个角色）。登记失败不回滚仓库：is_owner 会退回 admin 协作者位兜底，skill 是好的。
        # 要在锁里做：排队的转让 / 删除拿到锁后会查登记，此时必须已经有创建者这一行——否则
        # 组织管理员代行转让会把"没登记"当成无主的，之后创建者的登记又把接手人盖掉
        if in_company:
            try:
                await skill_owners.record(session, created.id, owner, slug, access.user.id, "org")
            except Exception:  # noqa: BLE001
                await session.rollback()
                logger.exception("登记 skill owner 失败 %s/%s", owner, slug)
    # 新建即自动 star——/api/me/skills 只看 star，否则用户传完自己看不到（Codex P2 反馈）。
    try:
        await access.client.star_repo(owner, repo_name, token=access.token)
    except GiteaError:
        logger.warning("auto-star 失败 %s/%s（用户可手动安装）", owner, repo_name)
    await skill_audit.record(
        "skill.create", session=session, actor=access.user.id, org=owner, skill_name=slug,
        repo_id=getattr(created, "id", None), on_behalf=_by_curator(access, writer, owner),
    )
    with contextlib.suppress(Exception):  # 这个路径下现在有真的仓库了：别再被迁走时留下的别名遮住
        await skill_aliases.forget_old(session, owner, slug)
    return UploadResponse(
        id=f"{owner}/{slug}", version=version or "main", message="created",
    )


# 精确命中（q == skill_id 或 q == 中文 display_name）的置顶加权——远高于任何
# BM25 + 子串 bonus，保证智能体拿 id/全名精确搜时该项一定排第一。
_EXACT_MATCH_BONUS = 1000.0


@router.get("/search", response_model=SearchResponse, dependencies=[Depends(skill_catalog.catalog_read_context)])
async def search_skills(
    q: str = Query(..., min_length=1),
    limit: int = Query(10, ge=1, le=100),
    installed_only: bool = Query(False),
    candidates: list[str] | None = Query(None),
    access: SkillsAccess = Depends(get_skills_access),
    session: AsyncSession = Depends(get_session),
    tab: Literal["default", "mine", "featured", "shared"] | None = None,
    share_source: Literal["company", "team", "direct"] | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    org: str | None = None,
    category: str | None = None,
    exclude_org: Annotated[list[str] | None, Query()] = None,
    install_status: InstallStatus | None = None,
    include_facets: bool = False,
):
    """本地 BM25 关键字搜索（jieba 分词），返回中文 display_name。

    召回对齐旧架构：不再甩给 Gitea repo search（子串匹配、多词/中文召回为 0），而是
    先列出一个有界 candidate 集、再本地 BM25 + 子串 bonus 打分。

    candidate 集 / visibility：
        - ``installed_only=true`` 且已登录：用户已 star 且当前仍可读的 skill。
          （匿名时已安装无意义 → 空结果。）
        - 否则（浏览搜索）：当前可见的全部 skill——匿名=preset orgs；登录=preset +
          用户自己可访问的。可见性在 Gitea 拉列表时已过滤。

    candidates: 可选 skill_id（org/slug）白名单——ba 按场景收窄时传；提供时只在交集
    内搜。
    """
    if tab == "default":
        tab = "mine" if access.tenant.pool_id else None
    if share_source and tab != "shared":
        raise HTTPException(400, "分享来源筛选只适用于组织页签")
    if org:
        _validate_path_component(org, "org")
        _enforce_anonymous_org_allowlist(org, access)
    indexed = await skill_catalog.ready(session)
    scope = None
    if indexed and not installed_only and (org is None or not access.is_authenticated or gitea_service.is_user_namespace(org, access.gitea_username)):
        direct_ids = {
            repo.id for repo, _ in await _shared_to_me_repos(access, session)
        } if org is None else set()
        scope = await catalog_access(
            session, access, _skill_presets(), direct_ids=direct_ids, live_stars=bool(install_status),
        )
        presets = scope.presets
        starred_ids = scope.starred_ids
        query = scope.query(org=org, tab=tab, share_source=share_source, exclude_org=exclude_org or (), ranked=False)
        facets = await query.facets(session) if include_facets else None
        installation = await installation_for(access, session, starred_ids) if install_status else None
        query = query.filtered(category=category, install_status=install_status, installation=installation, candidates=candidates)
        repos = [as_repo(entry) for entry in await query.entries(session)]
        candidate_set = None  # already applied in SQL
        owners = None
        sources = {}
    else:
        presets = await _skill_presets_for(access)
        direct_ids = set()
        if installed_only:
            if not access.is_authenticated:
                return SearchResponse(results=[], total=0)
            if indexed:
                try:
                    repos = await catalog_starred_skills(session, access.client, token=access.token)
                except GiteaError:
                    logger.exception("拉已安装 Skill 搜索候选失败")
                    repos = []
            else:
                repos = await gitea_service.readable_starred_skill_repos(access.client, token=access.token)
        else:
            repos = await fetch_repos_for_listing(access, org=org, preset_orgs=presets)
            if org is None:
                seen_ids = {r.id for r in repos}
                for repo, _sharer in await _shared_to_me_repos(access, session):
                    direct_ids.add(repo.id)
                    if repo.id not in seen_ids:
                        repos.append(repo)
                        seen_ids.add(repo.id)
            elif indexed:
                repos = await hydrate_live_repos(session, [r for r in repos if gitea_service.is_skill_repo(r.name)])

        excluded = set(exclude_org or ())
        repos = [r for r in repos if gitea_service.is_skill_repo(r.name)
                 and r.owner_login not in excluded and (org is None or r.owner_login.lower() == org.lower())]
        owners = None
        if tab is not None:
            owners = await _owners_for(access, session, repos)
            repos = [r for r in repos if gitea_service.repo_tab(
                r, gitea_username=access.gitea_username, pool_orgs=presets, owners=owners) == tab]
        sources = await _share_sources(access, session, repos, direct_ids)
        if share_source:
            repos = [r for r in repos if share_source in sources.get(r.id, [])]
        facets = make_facets(gitea_service.repo_category(r) for r in repos) if include_facets else None
        if category is not None:
            repos = [r for r in repos if matches_category(r, category)]
        starred_ids = {repo.id for repo in repos} if installed_only and indexed else await _maybe_starred_ids(access)
        if install_status:
            installation = await installation_for(access, session, starred_ids)
            repos = [
                r for r in repos if installation.matches(
                    r, await gitea_service.topics_for_listing(access.client, r, token=access.token), install_status
                )
            ]
        candidate_set = {c for c in candidates if c} if candidates else None

    # repo → (skill_id, display_name, blurb)，按 skill_id 去重；同时备索引文本。
    by_id: dict[str, tuple[str, str]] = {}  # skill_id -> (display_name, blurb)
    name_by_id: dict[str, str] = {}  # skill_id -> 拼音 slug
    repo_by_id = {}
    docs: list[tuple[str, str]] = []  # (skill_id, 索引文本 = 中文名 + 简介)
    for repo in repos:
        skill_name = gitea_service.from_gitea_repo(repo.name)
        if skill_name is None:  # 非 skill repo（软件等），忽略
            continue
        skill_id = f"{repo.owner_login}/{skill_name}"
        if skill_id in by_id:
            continue
        if candidate_set is not None and skill_id not in candidate_set:
            continue
        display, blurb = gitea_service.split_repo_description(
            repo.description, fallback=skill_name
        )
        by_id[skill_id] = (display, blurb)
        name_by_id[skill_id] = skill_name
        repo_by_id[skill_id] = repo
        # 索引文本含拼音 slug——让 q=拼音（如 "ppt"）也能召回，且对齐"id/name 供精确搜"。
        docs.append((skill_id, f"{display} {blurb} {skill_name}".strip()))

    scored = bm25_search.rank(q, docs)

    # 精确搜短路：q 精确等于 skill_id / 拼音 slug / 中文 display_name 时强制置顶
    # （即便 BM25=0）——智能体拿稳定 id 或全名精确搜时该项必排第一。
    q_norm = q.strip()
    for skill_id, (display, _blurb) in by_id.items():
        if q_norm in (skill_id, name_by_id[skill_id], display):
            scored[skill_id] = scored.get(skill_id, 0.0) + _EXACT_MATCH_BONUS

    total = len(scored)
    ordered = sorted(scored.items(), key=lambda kv: kv[1], reverse=True)[offset : offset + limit]

    counts: dict[str, int] = {}
    try:
        counts = await skill_stats.call_counts(session, [skill_id for skill_id, _score in ordered])
    except Exception:  # noqa: BLE001
        await session.rollback()
        logger.warning("搜索结果回填调用量失败", exc_info=True)

    if scope is not None:
        owners, sources = await scope.annotations(session, [repo_by_id[sid].id for sid, _ in ordered])
    elif owners is None:
        owners = await _owners_for(access, session, [repo_by_id[sid] for sid, _ in ordered])
    summaries = []
    for skill_id, score in ordered:
        repo = repo_by_id[skill_id]
        topics = await gitea_service.topics_for_listing(
            access.client, repo, token=access.token
        )
        summary = gitea_service.repo_to_summary(
            repo,
            topics=topics,
            gitea_username=access.gitea_username,
            starred_repo_ids=starred_ids,
            pool_orgs=presets,
            owners=owners,
        )
        summary.call_count = counts.get(skill_id, 0)
        summaries.append(summary)
    await company_presets.apply_company_locks(session, summaries, [repo_by_id[sid] for sid, _ in ordered],
        org_id=access.tenant.org_id, pool_id=access.tenant.pool_id)
    results: list[SearchResult] = []
    for (skill_id, score), summary in zip(ordered, summaries, strict=True):
        repo = repo_by_id[skill_id]
        results.append(SearchResult(
            id=skill_id,
            name=summary.name,
            display_name=summary.display_name,
            # 简介为空（repo.description 只有中文名一行，无第二行）时回退到中文名，
            # 避免给 LLM/前端返回空 description。
            description=summary.description or summary.display_name,
            score=score,
            share_sources=sources.get(repo.id, []),
            is_owner=summary.is_owner,
            type="skill",
            org_display_name=summary.org_display_name,
            org_is_mine=summary.org_is_mine,
            is_installed=summary.is_installed,
            is_preset=summary.is_preset,
            preinstalled=summary.preinstalled,
            uninstall_disabled=summary.uninstall_disabled,
            has_flow=summary.has_flow,
            category=summary.category,
            install_count=summary.install_count,
            call_count=summary.call_count,
        ))
    # total = 命中总数（截断前），供"共 N 个"/分页消费者；results 仍按 limit 截断。
    return SearchResponse(results=results, total=total, facets=facets)


async def _resolve_readable(access: SkillsAccess, org: str, skill_name: str) -> tuple[GiteaRepo, str]:
    """按名字找仓库，返回 (repo, 接下来读它该用的 token)。调用者自己的 PAT 读不到、而他是本公司的
    组织管理员时换 admin token（skill_authz.admin_read_token）——代行转让 / 删除的入口在详情页上，
    详情页的版本 / 文件 / 下载都得跟着能读，否则半个页面 404。"""
    repo_name = gitea_service.to_gitea_repo(skill_name)
    repo = await gitea_service.resolve_owner_name(access.client, org, repo_name, token=access.token)
    if repo is not None:
        return repo, access.token
    if admin_token := await _admin_read_token(access, org):
        repo = await gitea_service.resolve_owner_name(access.client, org, repo_name, token=admin_token)
        if repo is not None and _same_path(repo, org, repo_name):
            return repo, admin_token
    raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")


async def _admin_read_token(access: SkillsAccess, org: str, *, fresh: bool = False) -> str | None:
    """自己的 PAT 读不到时能不能换 admin token 读：本公司的组织管理员读本公司的 skill，
    平台管理员读别的渠道的精选。两者互斥（公司 org / 渠道 org 前缀不同）。"""
    return await skill_authz.admin_read_token(access, org, fresh=fresh) or await pool_featured.admin_read_token(
        access, org, fresh=fresh)


def _same_path(repo: GiteaRepo, org: str, repo_name: str) -> bool:
    """Gitea 按旧路径能重定向到搬走 / 改名后的仓库。提权读只认路径和仓库对得上的：
    否则旧公司的组织管理员拿着一条老地址就能读到转去别家公司的私有 skill。"""
    return repo.owner_login.casefold() == org.casefold() and repo.name.casefold() == repo_name.casefold()


async def _fetch_view(access: SkillsAccess, org: str, skill_name: str, *, version: str | None = None) -> tuple[gitea_service.SkillView | None, str | None]:
    """详情视图，同 _resolve_readable 的回退规则；返回 (view | None, 是否换了 admin token 才读到)。
    换 admin token 读到的按只读呈现：admin token 对谁都是 admin，不压掉 permissions 组织管理员
    会被当成 owner 亮出编辑 / 分享。"""
    repo_name = gitea_service.to_gitea_repo(skill_name)
    view = await gitea_service.fetch_skill_view(access.client, token=access.token, owner=org, name=repo_name, version=version)
    if view is not None:
        return view, None
    if admin_token := await _admin_read_token(access, org):
        view = await gitea_service.fetch_skill_view(access.client, token=admin_token, owner=org, name=repo_name, version=version)
        if view is not None and _same_path(view.repo, org, repo_name):
            return replace(view, repo=view.repo.model_copy(update={"permissions": GiteaPermissions(pull=True)})), admin_token
    return None, None


@router.get("/{org}/{skill_name}", response_model=SkillDetail)
async def get_skill(
    org: str,
    skill_name: str,
    installed_only: bool = Query(
        False,
        description="为 true 时，未安装（未 star）则 content 返回占位提示而非真内容（与 search 的 installed_only 对齐）",
    ),
    access: SkillsAccess = Depends(get_skills_access),
    session: AsyncSession = Depends(get_session),
    meta_only: bool = False,
):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    _enforce_anonymous_org_allowlist(org, access)

    view, admin_view = await _fetch_view(access, org, skill_name)
    if view is None:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")

    presets = await _skill_presets_for(access)
    starred_ids = await _maybe_starred_ids(access)
    detail = gitea_service.view_to_detail(
        view,
        gitea_username=access.gitea_username,
        starred_repo_ids=starred_ids,
        pool_orgs=presets,
        owners=await _owners_for(access, session, [view.repo]),
    )
    await company_presets.apply_company_locks(session, [detail], [view.repo],
        org_id=access.tenant.org_id, pool_id=access.tenant.pool_id)
    detail = await _mark_admin_manageable(detail, access, org)
    detail = await _limit_scope_panel(detail, access)
    detail = await _limit_legacy_share(detail, session, org, skill_name)
    if admin_view:
        detail = detail.model_copy(update={"admin_view": True})
    # installed_only：没安装就只给提示、不给真内容（匿名 is_installed 为 None 也算没装）。
    # Gitea 拉 star 失败（哨兵）→ fail-open 放行，不拿占位误伤可能已装的用户。
    serving_placeholder = (
        installed_only and not detail.is_installed and starred_ids is not _STARS_ERROR
    )
    # 这是 getcontent——真正吐出正文时才记一次调用量（占位提示不算）。
    # ponytail: 不区分 UI 浏览 vs agent 取用；要更准可让 ba 带个标头再 gate。
    # 写库失败绝不影响取 skill：吞掉记日志（失败后 record_call 内部已 rollback，session 可复用）。
    # 调用量统计整段失败都不能影响取 skill（Gitea 已成功返回）——record + 读取都吞掉。
    try:
        if not meta_only and not serving_placeholder:
            await skill_stats.record_call(session, detail.id, detail.category or "", repo_id=view.repo.id)
            # 登录用户取真内容 → 记一次「最近使用」（首页个人化用）
            if access.user is not None:
                await skill_stats.record_recent(
                    session,
                    access.user.id,
                    detail.id,
                    detail.display_name or detail.name,
                    detail.org_display_name or org,
                    repo_id=view.repo.id,
                )
        detail.call_count = (await skill_stats.call_counts(session, [detail.id])).get(detail.id, 0)
    except Exception:  # noqa: BLE001
        await session.rollback()
        logger.warning("调用量统计失败 %s", detail.id, exc_info=True)
    if meta_only or not serving_placeholder:
        detail.showcase = await _read_showcase(access, org, view.repo.name, view.skill_md_ref, token=admin_view)
    if meta_only:
        return detail.model_copy(update={"content": ""})
    if serving_placeholder:
        return detail.model_copy(update={"content": _not_installed_notice(detail.id)})
    return detail


async def _read_showcase(
    access: SkillsAccess, org: str, repo_name: str, ref: str, *, token: str | None = None
) -> SkillShowcase | None:
    try:
        file = await access.client.get_file(
            org, repo_name, "showcase/showcase.json", ref=ref, token=token or access.token
        )
        if file is None:
            return None
        if file.type != "file" or file.size > 65536:
            raise ValueError("missing, non-file or larger than 64KB")
        text = gitea_service.decode_file_text(file)
        if text is None or len(text.encode("utf-8")) > 65536:
            raise ValueError("invalid encoding or larger than 64KB")
        return SkillShowcase.model_validate_json(text)
    except (GiteaError, ValueError, TypeError):
        logger.warning("无法读取 showcase %s/%s", org, repo_name, exc_info=True)
        return None


@router.get("/{org}/{skill_name}/showcase/{path:path}")
async def get_showcase_image(
    org: str, skill_name: str, path: str,
    access: SkillsAccess = Depends(get_skills_access),
):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    _enforce_anonymous_org_allowlist(org, access)
    # URL path 相对 showcase/，与 showcase.json 中的 image 去掉此前缀后对应。
    try:
        file_path = validate_showcase_path(f"showcase/{path}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid showcase path") from exc
    media_types = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                   "webp": "image/webp", "gif": "image/gif"}
    media_type = media_types.get(path.rsplit(".", 1)[-1].lower())
    if media_type is None:
        raise HTTPException(status_code=400, detail="Unsupported image format")
    repo_name = gitea_service.to_gitea_repo(skill_name)
    repo, token = await _resolve_readable(access, org, skill_name)
    file = await access.client.get_file(
        org, repo_name, file_path, ref=repo.default_branch, token=token
    )
    if file is None or file.type != "file":
        raise HTTPException(status_code=404, detail="Image not found")
    max_size = 5 * 1024 * 1024
    if file.size > max_size:
        raise HTTPException(status_code=413, detail="Image too large")
    try:
        if file.encoding != "base64" or file.content is None:
            raise ValueError("Missing image data")
        data = base64.b64decode(file.content, validate=False)
    except (ValueError, binascii.Error) as exc:
        raise HTTPException(status_code=400, detail="Invalid image data") from exc
    if len(data) > max_size:
        raise HTTPException(status_code=413, detail="Image too large")
    # 私有图每次重新鉴权；公开预置图可短期缓存。禁止内容嗅探。
    return Response(data, media_type=media_type, headers={
        "Cache-Control": "private, no-store" if access.is_authenticated else "public, max-age=300",
        "X-Content-Type-Options": "nosniff",
        "Vary": "Authorization, Cookie",
    })


@router.get("/{org}/{skill_name}/versions", response_model=VersionListResponse)
async def list_versions(
    org: str,
    skill_name: str,
    access: SkillsAccess = Depends(get_skills_access),
):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    _enforce_anonymous_org_allowlist(org, access)

    repo_name = gitea_service.to_gitea_repo(skill_name)
    repo, token = await _resolve_readable(access, org, skill_name)

    # 版本 = tag 全集（上传都打 tag）；release 指针来自最新 Gitea release。
    # head_sha 用来认出哪个 tag 指向当前默认分支 HEAD（= 最新上传），不靠 tag 顺序。
    tags = await _list_all_tags(access, org, repo_name, token=token)
    latest_release = await access.client.get_latest_release(org, repo_name, token=token)
    head_sha = await access.client.get_branch_sha(
        org, repo_name, repo.default_branch, token=token
    )
    return gitea_service.build_version_list_from_tags(
        tags,
        release_tag=latest_release.tag_name if latest_release else None,
        default_branch=repo.default_branch,
        head_sha=head_sha,
    )


@router.post("/{org}/{skill_name}/versions", response_model=UploadResponse, status_code=201)
async def upload_version(
    org: str,
    skill_name: str,
    version: str = Form(...),
    file: UploadFile = File(...),
    access: SkillsAccess = Depends(require_skills_write),
):
    """上传新版本：zip 同步进 main + 打版本 tag。写权限由 Gitea 判。"""
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    access = await _elevate_content(access, org)
    _validate_version(version)

    repo_name = gitea_service.to_gitea_repo(skill_name)
    repo = await gitea_service.resolve_owner_name(
        access.client, org, repo_name, token=access.token
    )
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")

    zip_bytes = await file.read()
    if len(zip_bytes) > gitea_service.MAX_UPLOAD_TOTAL_BYTES:
        raise HTTPException(status_code=400, detail="上传文件过大")
    await _upload_version(
        access, org=org, repo_name=repo_name, version=version,
        zip_bytes=zip_bytes, branch=repo.default_branch,
    )
    return UploadResponse(id=f"{org}/{skill_name}", version=version, message="uploaded")


@router.put("/{org}/{skill_name}/content", response_model=UploadResponse)
async def sync_skill_content(
    org: str,
    skill_name: str,
    file: UploadFile = File(...),
    access: SkillsAccess = Depends(require_skills_write),
):
    """把 zip 内容同步到 skill 的 default branch（main），**不打 tag、不建 release**。

    "发布 = 更新到最新"的简单模型——检索/下载/展示都读 main。repo 须已存在（不存在
    用 POST /api/skills 新建）。写权限由 Gitea 判。
    """
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    access = await _elevate_content(access, org)
    repo_name = gitea_service.to_gitea_repo(skill_name)
    repo = await gitea_service.resolve_owner_name(
        access.client, org, repo_name, token=access.token
    )
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    zip_bytes = await file.read()
    if len(zip_bytes) > gitea_service.MAX_UPLOAD_TOTAL_BYTES:
        raise HTTPException(status_code=400, detail="上传文件过大")
    await _sync_skill_to_branch(
        access, org=org, repo_name=repo_name,
        zip_bytes=zip_bytes, branch=repo.default_branch,
    )
    # 顺带按新内容刷新 repo.description（"展示名\n简介"）——否则改了 SKILL.md 的
    # 描述再发布，列表卡片/搜索仍是旧 description（search 索引的就是它）。失败不阻断。
    await _refresh_repo_description(access, org, repo_name, zip_bytes)
    return UploadResponse(id=f"{org}/{skill_name}", version=repo.default_branch, message="synced")


async def _refresh_repo_description(
    access: SkillsAccess, org: str, repo_name: str, zip_bytes: bytes
) -> None:
    """从 zip 里的 SKILL.md frontmatter 重算 repo.description = "展示名\\n简介" 并写回。

    与 create_skill 的拼法一致；解析/写入失败只 log、不抛（内容已同步成功，描述
    刷新是 best-effort）。
    """
    try:
        files = gitea_service.unpack_skill_zip(zip_bytes)
        skill_md = files.get("SKILL.md") or files.get("skill.md")
        if not skill_md:
            return
        parsed = gitea_service.parse_skill_md_text(
            skill_md.decode("utf-8", errors="replace"), fallback_id=""
        )
        name_line = (parsed.name or "").strip() or gitea_service.public_skill_name(repo_name)
        blurb = " ".join((parsed.description or "").split())
        description = f"{name_line}\n{blurb}" if blurb else name_line
        await access.client.update_repo(
            org, repo_name, token=access.token, description=description
        )
    except Exception:
        logger.warning("刷新 repo.description 失败 %s/%s", org, repo_name)


@router.get("/{org}/{skill_name}/diff", response_model=VersionDiffResponse)
async def diff_versions(
    org: str,
    skill_name: str,
    base: str = Query(..., description="基准版本 tag"),
    head: str = Query(..., description="对比版本 tag"),
    access: SkillsAccess = Depends(get_skills_access),
):
    """比较两个版本（tag）的文件级差异（added/modified/deleted）。不下钻 commit。"""
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    _validate_version(base)
    _validate_version(head)
    _enforce_anonymous_org_allowlist(org, access)

    repo_name = gitea_service.to_gitea_repo(skill_name)
    _, token = await _resolve_readable(access, org, skill_name)
    # diff 契约是「比较两个版本 tag」——先确认两个 ref 都是真实 tag，否则 get_tree
    # 会把缺失 ref 当空 tree，误报「整包新增/删除」而不是报版本不存在。
    tag_names = {t.get("name") for t in await _list_all_tags(access, org, repo_name, token=token)}
    if base not in tag_names or head not in tag_names:
        raise HTTPException(status_code=404, detail="版本不存在")
    base_tree = await access.client.get_tree(org, repo_name, base, token=token)
    head_tree = await access.client.get_tree(org, repo_name, head, token=token)
    files = gitea_service.tree_diff(base_tree, head_tree)
    return VersionDiffResponse(
        base=base, head=head,
        files=[DiffEntry(path=f["path"], status=f["status"]) for f in files],
    )


@router.get("/{org}/{skill_name}/versions/{version}", response_model=SkillDetail)
async def get_skill_version(
    org: str,
    skill_name: str,
    version: str,
    access: SkillsAccess = Depends(get_skills_access),
    session: AsyncSession = Depends(get_session),
):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    _enforce_anonymous_org_allowlist(org, access)

    view, admin_view = await _fetch_view(access, org, skill_name, version=version)
    if view is None or not view.skill_md_text:
        raise HTTPException(
            status_code=404, detail=f"Version not found: {org}/{skill_name}@{version}"
        )

    starred_ids = await _maybe_starred_ids(access)
    presets = await _skill_presets_for(access)
    detail = gitea_service.view_to_detail(
        view,
        gitea_username=access.gitea_username,
        starred_repo_ids=starred_ids,
        version=version,
        pool_orgs=presets,
        owners=await _owners_for(access, session, [view.repo]),
    )
    await company_presets.apply_company_locks(session, [detail], [view.repo],
        org_id=access.tenant.org_id, pool_id=access.tenant.pool_id)
    detail = await _mark_admin_manageable(detail, access, org)
    detail = await _limit_scope_panel(detail, access)
    detail = await _limit_legacy_share(detail, session, org, skill_name)
    return detail.model_copy(update={"admin_view": True}) if admin_view else detail


async def _rollback_company_repo(
    access: SkillsAccess, org: str, repo_name: str, repo_id: int, *, held: bool = False
) -> None:
    """公司 skill 新建到一半失败，删掉刚建的那个仓库——只删它。

    回滚用的是 admin token，按名字删；所以先确认名字下还是自己建的那个（按 id），是才删。
    held=True 表示调用方已经拿着这个名字的锁（锁不可重入）。回滚尽力而为，失败只记日志。
    """
    async def _do() -> None:
        now = await access.client.get_repo(org, repo_name, token=settings.gitea_admin_token)
        if now is None or now.id != repo_id:
            logger.warning("回滚跳过：%s/%s 已不是本次新建的仓库", org, repo_name)
            return
        await access.client.delete_repo(org, repo_name, token=settings.gitea_admin_token)

    try:
        if held:
            await _do()
        else:
            async with skill_scopes.name_lock(org, repo_name):
                await _do()
    except GiteaError:
        logger.exception("回滚公司 skill 仓库失败 %s/%s", org, repo_name)


@contextlib.asynccontextmanager
async def _audit_create_failure(session: AsyncSession, actor: str, org: str, slug: str):
    """新建到一半失败（建仓被拒、加协作者失败、首次上传失败后回滚）也留痕。"""
    try:
        yield
    except Exception as exc:
        await skill_audit.record(
            "skill.create", session=session, actor=actor, org=org, skill_name=slug,
            result=skill_audit.FAILED, error=str(getattr(exc, "detail", exc))[:200],
        )
        raise


async def _forget_stats(session: AsyncSession, org: str, skill_name: str) -> None:
    """真删后清这个 skill id 的调用量 / 最近使用（按名字记，不清的话同名重建的继承它）。要在删除的那把
    名字锁里做：锁一放，排队的同名新建就开始记它自己的统计了，再按名字清会连带删掉。"""
    try:
        await skill_stats.forget_skill_id(session, f"{org}/{skill_name}")
    except Exception:  # noqa: BLE001
        await session.rollback()
        logger.warning("清 skill 统计失败 %s/%s", org, skill_name, exc_info=True)


async def _delete_company_repo(
    access: SkillsAccess, repo, org: str, repo_name: str, skill_name: str, still_allowed=None, session=None,
    stats_session=None,
) -> None:
    """用 admin token 删掉刚判过权限的那个公司仓库。

    admin token 什么都删得掉，所以复核和删除要在按名字的锁里一气做完：公司 org 里的仓库
    只能经 bh 新建（成员对 org 没有建仓权限），新建也拿这把锁，于是"复核之后、删除之前
    名字下换成了别人的新仓库"不会发生。
    """
    if not settings.gitea_admin_token:
        raise HTTPException(status_code=503, detail="删除功能暂不可用")
    token = settings.gitea_admin_token
    async with skill_scopes.name_lock(org, repo_name):
        try:
            now = await access.client.get_repo(org, repo_name, token=token)
            # 路径和仓库对得上（没被重定向到别处），且这个名字下还是同一个仓库
            # （判权限要问 bo，期间可能被删了同名重建）
            if (
                now is None
                or now.id != repo.id
                or repo.owner_login.casefold() != org.casefold()
                or repo.name.casefold() != repo_name.casefold()
                # 权限是在锁外判的：排队期间 skill 可能已经转让给别人了
                or (still_allowed is not None and not await still_allowed())
            ):
                raise HTTPException(status_code=409, detail="这个 skill 刚刚发生了变化，请刷新后重试")
            if session is not None:
                await skill_archive.archive(session, access.client, token, now, actor=access.user.id)
            else:
                await access.client.delete_repo(org, repo_name, token=token)
                if stats_session is not None:
                    await _forget_stats(stats_session, org, skill_name)
        except GiteaError as exc:
            _admin_token_refused(exc, org, skill_name)
            raise


def _admin_token_refused(exc: GiteaError, org: str, skill_name: str, what: str = "删除") -> None:
    """bh 自己的 admin token 被 Gitea 拒了（过期 / 权限不够）：是功能不可用，不是调用者没权限
    ——他已经过了 owner 判定。不是这种情况就什么都不做，由调用方照常处理。"""
    if exc.status_code in (401, 403):
        logger.error("admin token 被 Gitea 拒绝 %s/%s", org, skill_name, exc_info=exc)
        raise HTTPException(status_code=503, detail=f"{what}功能暂不可用")


@router.delete("/{org}/{skill_name}", status_code=204)
async def delete_skill(
    org: str,
    skill_name: str,
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """删除 skill 等于 Gitea 删 repo。个人 / 老自建 org 的由 Gitea 判权限；公司名下的由 bh 判
    （只有 owner）后代删；平台管理员删精选 skill、渠道管理员删本渠道精选时提权。"""
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    caller = access
    access = await _elevate_featured(access, org)
    by_curator = _by_curator(caller, access, org)

    repo_name = gitea_service.to_gitea_repo(skill_name)
    # presets.yaml 里声明的种子删了不算数：bootstrap 见 repo 不在就照种子重建（带回
    # preset topic、丢掉管理员改过的内容）。宁可明说，也不给一个「删了又复活」的假删除。
    # org 和 repo 名 Gitea 都按大小写不敏感解析，两边都 casefold
    seeded = {(o.casefold(), r.casefold()) for o, r in gitea_service.preset_skill_rank()}
    if (org.casefold(), repo_name.casefold()) in seeded:
        assert access.user is not None
        await skill_audit.record(
            "skill.delete", session=session, actor=access.user.id, org=org, skill_name=skill_name,
            result=skill_audit.DENIED, reason="seeded_preset",
        )
        raise HTTPException(
            status_code=409,
            detail="该 skill 在 presets.yaml 种子清单里，删除后下次启动/重灌会被重建；"
            "请先从清单移除，或改为关闭「预装」",
        )
    # 删除默认进归档区（期限内可恢复）；没配 admin token 或期限设成 0 时照旧真删
    archiving = skill_archive.enabled()
    try:
        # 先记下仓库 id：删完之后的清理按它来，不按名字（见下）
        repo = await access.client.get_repo(org, repo_name, token=access.token)
        if repo is None and (admin_token := await skill_authz.admin_read_token(access, org, fresh=True)):
            repo = await access.client.get_repo(org, repo_name, token=admin_token)  # 组织管理员代删没分享给他的
        if repo is None:
            raise GiteaNotFound(404, "repo not found")
        if gitea_service.is_company_org(repo.owner_login):
            # 公司名下的 skill：Gitea 删仓库要 org 的 owner 级权限，创建者只是 admin 协作者，
            # 用他自己的 PAT 删不掉。由 bh 判定（owner，或本公司的组织管理员代行）后用
            # admin token 代删。
            # 没登记 owner 的老 skill 只能由组织管理员删：admin 协作者位不足以动用 admin token
            grant = await skill_authz.require_company_owner(
                access, session, repo, fresh=True, to="删除", action="delete",
                org_admin_too=True, recorded_only=True,
            )
            owner = await skill_owners.owner_of(session, repo.id)
            try:
                await _delete_company_repo(
                    access, repo, org, repo_name, skill_name,
                    still_allowed=lambda: skill_authz.still_allowed(session, access, grant, repo),
                    session=session if archiving else None,
                    stats_session=None if archiving else session,
                )
            except Exception as exc:  # noqa: BLE001
                # 失败也留痕：超时之类的失败仓库可能已经没了，这行是唯一的记录
                await skill_audit.record(
                    "skill.delete", session=session, actor=access.user.id, repo=repo, on_behalf=grant.on_behalf,
                    result=skill_audit.DENIED if isinstance(exc, HTTPException) and exc.status_code < 500 else skill_audit.FAILED,
                    owner=owner, error=str(getattr(exc, "detail", exc))[:200],
                )
                raise
            await skill_audit.record(
                "skill.archive" if archiving else "skill.delete", session=session, actor=access.user.id, repo=repo,
                on_behalf=grant.on_behalf, owner=owner, **({"days": int(settings.skill_archive_days)} if archiving else {}),
            )
        else:
            # 个人 / 老自建 org / 精选：删除由 Gitea 判权限。归档要动用 admin token，得先自己判：
            # 他对这个仓库有 admin（Gitea 删仓库要的就是这一档），或是提权过的渠道 / 平台管理员
            if archiving and access.token != settings.gitea_admin_token and not (repo.permissions and repo.permissions.admin):
                await skill_audit.record(
                    "skill.delete", session=session, actor=access.user.id, repo=repo, on_behalf=by_curator,
                    result=skill_audit.DENIED, reason="not_admin",
                )
                raise HTTPException(status_code=403, detail="无权删除该 skill")
            try:
                if archiving:
                    async with skill_scopes.name_lock(org, repo_name):
                        now = await access.client.get_repo(org, repo_name, token=settings.gitea_admin_token)
                        if now is None or now.id != repo.id:
                            raise HTTPException(status_code=409, detail="这个 skill 刚刚发生了变化，请刷新后重试")
                        # 锁里按他自己的身份再判一次：拿到锁之前 admin 可能刚被撤（原来真删走的是他的 PAT，
                        # Gitea 在执行那一刻判权限；归档用 admin token，得自己补上这一判）
                        if access.token != settings.gitea_admin_token:
                            mine = await access.client.get_repo(org, repo_name, token=access.token)
                            if mine is None or mine.id != repo.id or not (mine.permissions and mine.permissions.admin):
                                raise HTTPException(status_code=403, detail="无权删除该 skill")
                        elif by_curator:
                            # 渠道管理员提权是在锁外判的：排队期间授权可能被撤
                            await pool_featured.require_curator_permission(caller, org)
                        elif access is not caller and not await _can_admin_presets(caller, fresh=True):
                            raise HTTPException(status_code=403, detail="需要平台管理员权限")
                        await skill_archive.archive(
                            session, access.client, settings.gitea_admin_token, now, actor=access.user.id,
                        )
                else:
                    async with skill_scopes.name_lock(org, repo_name):
                        if by_curator:
                            await pool_featured.require_curator_permission(caller, org)
                        elif access is not caller and not await _can_admin_presets(caller, fresh=True):
                            raise HTTPException(status_code=403, detail="需要平台管理员权限")
                        await access.client.delete_repo(org, repo_name, token=access.token)
                        await _forget_stats(session, org, skill_name)
            except Exception as exc:  # noqa: BLE001
                await skill_audit.record(
                    "skill.delete", session=session, actor=access.user.id, repo=repo, on_behalf=by_curator,
                    result=skill_audit.DENIED if isinstance(exc, HTTPException) and exc.status_code < 500 else skill_audit.FAILED,
                    error=str(getattr(exc, "detail", exc))[:200],
                )
                raise
            await skill_audit.record(
                "skill.archive" if archiving else "skill.delete", session=session, actor=access.user.id, repo=repo,
                on_behalf=by_curator, **({"days": int(settings.skill_archive_days)} if archiving else {}),
            )
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    except GiteaError as exc:
        if exc.status_code == 403:
            raise HTTPException(status_code=403, detail="无权删除该 skill")
        if exc.status_code == 503:  # 归档区不可用（被抢注 / 建不了）：什么都没动
            raise HTTPException(status_code=503, detail="删除功能暂不可用")
        logger.exception("删除 repo 失败 %s/%s", org, skill_name)
        raise HTTPException(status_code=500, detail="后端调用失败")

    if not archiving:
        # 真删了：登记按刚删的那个仓库 id 清（删除和清理之间有人同名重建，那是新仓库的记录，不能动）；
        # 老点对点分享按名字清，否则同名 repo 重建会继承旧分享。预装登记（preset_installs）按 id 记，不用清。
        # 归档的不清：恢复时要原样回来，到期真删时再清
        await skill_archive.forget_records(session, repo.id, org, skill_name)
        # 调用量 / 最近使用已在删除的名字锁里清过（_forget_stats）
    logger.info("Deleted skill: %s/%s by %s", org, skill_name, access.user.id if access.user else "?")


class CategoryRequest(BaseModel):
    category: str  # 中文自由文本；传空串 = 清除分类


@router.put("/{org}/{skill_name}/category", status_code=204)
async def set_category(
    org: str,
    skill_name: str,
    body: CategoryRequest,
    access: SkillsAccess = Depends(require_skills_write),
):
    """设/改 skill 分类——写权限由 Gitea 判（非 push 权限 PATCH 会 403）。

    分类挪用 repo website 字段存储；规整/校验集中在 service.normalize_category_input。
    """
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    access = await _elevate_featured(access, org)  # 渠道管理员改本渠道精选的分类：update_repo 要 owner 级

    try:
        website_value = gitea_service.normalize_category_input(body.category)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    repo_name = gitea_service.to_gitea_repo(skill_name)
    try:
        await access.client.update_repo(
            org, repo_name, token=access.token, website=website_value
        )
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    except GiteaError as exc:
        if exc.status_code == 403:
            raise HTTPException(status_code=403, detail="无权修改该 skill 的分类")
        if exc.status_code in (400, 422):
            raise HTTPException(status_code=400, detail="分类值非法")
        logger.exception("设分类失败 %s/%s", org, skill_name)
        raise HTTPException(status_code=500, detail="后端调用失败")
    logger.info(
        "Set category: %s/%s -> %r by %s",
        org, skill_name, body.category, access.user.id if access.user else "?",
    )


class PreinstalledRequest(BaseModel):
    preinstalled: bool


@router.put("/{org}/{skill_name}/preinstalled", status_code=204)
async def set_preinstalled(
    org: str,
    skill_name: str,
    body: PreinstalledRequest,
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """平台管理员 / 渠道管理员开/关精选 skill 的「预装」= 增删 repo 的 ``preset`` topic。
    渠道精选上的这个开关就是**渠道预装**（公司预装另有 company_presets 表，见 routers/featured）。

    开 = 所有用户下次访问时自动安装（每人每 skill 只装一次，用户之后卸载不重装，
    见 _maybe_install_presets）；继承渠道的公司也同步减法，只收回来源明确的自动安装。
    """
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    if not _is_skill_preset_org(org) and not gitea_service.is_pool_org(org):
        raise HTTPException(status_code=400, detail="只有精选组织下的 skill 才能设置预装")
    writer = await _elevate_featured(access, org)
    if writer is access:
        raise HTTPException(status_code=403, detail="仅平台管理员或本渠道的渠道管理员可设置预装")

    repo_name = gitea_service.to_gitea_repo(skill_name)
    # 只动 preset 这一个 topic（Gitea 单 topic PUT/DELETE 端点）：整份读-改-写会和
    # 发布路径写 has-flow（_sync_flow_topic）撞车，后写的一方把对方的改动盖掉。
    try:
        # get_repo_topics 把 404 吞成 []，存在性得单独问——否则对不存在的 skill「关预装」会静默 204
        if await access.client.get_repo(org, repo_name, token=writer.token) is None:
            raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
        topics = {t.lower() for t in await access.client.get_repo_topics(org, repo_name, token=writer.token)}
        # locked = 前端恒显「已安装」且禁卸载；不预装的话新用户实际没 star，
        # 就成了「显示已装、其实没装、还装不了」。
        if not body.preinstalled and gitea_service.TOPIC_LOCKED in topics:
            raise HTTPException(status_code=400, detail="锁定（禁止卸载）的 skill 必须保持预装")
        if (gitea_service.TOPIC_PRESET in topics) != body.preinstalled:
            if body.preinstalled:
                await access.client.add_repo_topic(org, repo_name, gitea_service.TOPIC_PRESET, token=writer.token)
                # 所有人下一个请求就补装，不等预装同步的十分钟节流
                invalidate_preset_sync()
            else:
                try:
                    await access.client.remove_repo_topic(org, repo_name, gitea_service.TOPIC_PRESET, token=writer.token)
                except GiteaNotFound:
                    pass  # 另一个管理员刚关掉:目标状态已达成,不是 skill 不存在
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    except GiteaError:
        logger.exception("设预装失败 %s/%s", org, skill_name)
        raise HTTPException(status_code=500, detail="后端调用失败")
    invalidate_preset_sync()  # 继承渠道的公司也要及时同步渠道的减法
    assert access.user is not None
    await skill_audit.record(
        "featured.preinstall", session=session, actor=access.user.id, org=org, skill_name=skill_name,
        on_behalf=_by_curator(access, writer, org), preinstalled=body.preinstalled,
    )


class ReleaseRequest(BaseModel):
    version: str  # 要设为正式版的 tag


@router.put("/{org}/{skill_name}/release", status_code=204)
async def set_release(
    org: str,
    skill_name: str,
    body: ReleaseRequest,
    access: SkillsAccess = Depends(require_skills_write),
):
    """把某个版本（tag）标记为正式发布 = 在该 tag 上建 Gitea release。

    Gitea 自动把最新的非 prerelease release 当作 latest。写权限由 Gitea 判。
    """
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    access = await _elevate_content(access, org)
    _validate_version(body.version)

    repo_name = gitea_service.to_gitea_repo(skill_name)
    # 先确认 tag 存在——否则 create_release 会从 default branch 自动建一个同名 tag，
    # 把"非已上传版本"凭空铸成正式版（Codex P1 反馈）。
    tags = await _list_all_tags(access, org, repo_name)
    if not any(t.get("name") == body.version for t in tags):
        raise HTTPException(status_code=404, detail=f"版本 {body.version} 不存在")
    try:
        await access.client.create_release(
            org, repo_name, tag_name=body.version, name=body.version, token=access.token,
        )
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    except GiteaError as exc:
        if exc.status_code == 403:
            raise HTTPException(status_code=403, detail="无权发布该 skill")
        if exc.status_code == 409:
            # 该 tag 已有 release = 已是正式版，幂等当成功（重复点「设正式版」不报错）。
            # 注：把更老的版本重新顶成 latest 目前不支持——Gitea 按发布时间算 latest，
            # 已记为 follow-up（见 docs §11）。
            return
        if exc.status_code in (400, 422):
            raise HTTPException(status_code=400, detail=f"版本 {body.version} 不存在或非法")
        logger.exception("设 release 失败 %s/%s@%s", org, skill_name, body.version)
        raise HTTPException(status_code=500, detail="后端调用失败")
    logger.info("Set release: %s/%s -> %s", org, skill_name, body.version)


class ForkRequest(BaseModel):
    """Gitea fork API 不支持 rename——fork 总是同名进入目标 namespace。

    target_org 缺省 → fork 到当前用户的 personal namespace（原行为）。
    指定 target_org → fork 到该 org（须对其有 can_create_repository 权限）。
    若目标 namespace 已有同名 repo，先删旧的再 fork，或在 Gitea Web 里手动 rename。
    """

    target_org: str | None = None


class ForkResponse(BaseModel):
    id: str
    org: str
    name: str


@router.post("/{org}/{skill_name}/fork", response_model=ForkResponse, status_code=201)
async def fork_skill(
    org: str,
    skill_name: str,
    body: ForkRequest = ForkRequest(),
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """Fork Skill。缺省进当前用户的 personal namespace；指定 target_org 且对其有
    建 repo 权限时，fork 进该 org。Gitea 原生 fork 自动维护 parent 关系。"""
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")

    assert access.gitea_username is not None  # require_skills_write 已保证

    # 目标 namespace：缺省（或 target_org == 自己用户名）= 个人空间；否则按 org 处理。
    # 约定跟 create_skill 一致：org 选择器里「我的」传的是自己的 gitea 用户名。
    target_org = (body.target_org or "").strip()
    in_org = bool(target_org) and target_org != access.gitea_username
    if in_org:
        _validate_path_component(target_org, "target_org")
        # preset org 由运维铺设，不让普通用户往里 fork（与 create_skill 一致）
        if is_reserved_org(target_org):
            raise HTTPException(status_code=403, detail="不能 fork 到预置组织")
        # 先验「能否在该 org 建 repo」——维护者 write team 不含建 repo 权，仅 owner 默认有
        try:
            perms = await access.client.get_org_permissions(
                target_org, access.gitea_username, token=access.token
            )
        except GiteaNotFound:
            raise HTTPException(status_code=404, detail=f"组织不存在：{target_org}")
        except GiteaError as exc:
            # Gitea 对该 endpoint 也会用 403 表示"无权查看此 org 的权限"——
            # 等同无权在此 org fork，按 403 处理而非笼统 500。
            if exc.status_code == 403:
                raise HTTPException(
                    status_code=403,
                    detail=f"你在组织「{target_org}」没有创建 Skill 的权限",
                )
            logger.exception("查询 org 权限失败 org=%s user=%s", target_org, access.gitea_username)
            raise HTTPException(status_code=500, detail="后端调用失败")
        if not perms.get("can_create_repository"):
            raise HTTPException(
                status_code=403,
                detail=f"你在组织「{target_org}」没有创建 Skill 的权限",
            )
    organization = target_org if in_org else None
    dest_label = f"组织「{target_org}」" if in_org else "你的空间"

    repo_name = gitea_service.to_gitea_repo(skill_name)
    try:
        forked = await access.client.fork_repo(
            org, repo_name, token=access.token, organization=organization
        )
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"Source skill not found: {org}/{skill_name}")
    except GiteaError as exc:
        if exc.status_code == 409:
            raise HTTPException(
                status_code=409,
                detail=f"{dest_label}里已经有同名 Skill：{skill_name}（fork 不支持改名）",
            )
        # 预检查只是事前快照——真正的写入门是 Gitea。撤权 / TOCTOU / scope 不足时
        # fork 本身仍可能 403，按无权处理而非笼统 500。
        if exc.status_code == 403:
            raise HTTPException(
                status_code=403,
                detail=f"你没有 fork 到{dest_label}的权限",
            )
        logger.exception("fork repo 失败 %s/%s → %s", org, skill_name, organization or "personal")
        raise HTTPException(status_code=500, detail="后端调用失败")

    # forked.name 带 skill-- 前缀，对外剥掉。fork 源是 skill repo，结果必然也带
    # 前缀；剥不出来说明 Gitea 行为异常，报 502 而非把带前缀的脏名返回出去。
    out_name = gitea_service.from_gitea_repo(forked.name)
    if out_name is None:
        logger.error("fork 结果非 skill repo: %s", forked.full_name)
        raise HTTPException(status_code=502, detail="fork 返回了非预期的名称")
    # 用 Gitea 返回的真实 owner（target_org 时即该 org），别假定个人空间。
    dest_owner = forked.owner_login
    with contextlib.suppress(Exception):  # 同 create：新仓库不能被旧别名遮住
        await skill_aliases.forget_old(session, dest_owner, out_name)
    return ForkResponse(
        id=f"{dest_owner}/{out_name}",
        org=dest_owner,
        name=out_name,
    )


# ---------------------------------------------------------------------------
# 点对点分享（BH 记录 + Gitea read 协作者）
#
# 把单个 skill 定向分享给某个用户：
#   1) 给 skill repo 加一个 read 协作者 —— 保证对方真能读/拉取（私有 skill 必需）。
#   2) 在 BH 的 skill_shares 表记一条 —— **驱动可见性**：被分享方的列表/搜索会按本表
#      主动把分享来的 skill 拼进去。Gitea 的 /user/repos 不返回协作者 repo（实测），
#      所以可见性不能靠它，必须 BH 自己记。
#
# 谁能分享：仅对 repo 有 **admin** 权的人——个人空间 owner、org owner。org 维护者
# 只有 push（可编辑/发版）没有 admin，不能分享/查看/撤销。三个路由都先用
# _require_skill_admin 显式判 admin（fail-closed，给清楚报错）。分享名单从 BH 表读，
# 不读 Gitea 协作者，故不会把后台手加的外部/机器人协作者混进来，也无枚举泄漏。
# ---------------------------------------------------------------------------

# bh 用户名允许中文，沿用 org 成员一致的 Unicode 规则（非 Gitea ASCII slug）
_SHARE_USERNAME_RE = re.compile(r"^\w[\w.\-]*$", re.UNICODE)


def _validate_share_username(name: str) -> str:
    name = (name or "").strip()
    if not name or len(name) > 40 or not _SHARE_USERNAME_RE.match(name):
        raise HTTPException(status_code=400, detail="无效的用户名")
    return name


def _resolve_recipient(bh_username: str) -> tuple[str, str]:
    """被分享方 bh 用户名 → (user_id, gitea_username)。用户不存在→404；
    没登录过本系统（无 Gitea 账号）→409。"""
    udb = get_user_db()
    uid = udb.find_user_id_by_username(bh_username)
    if uid is None:
        raise HTTPException(status_code=404, detail=f"用户不存在: {bh_username}")
    gitea_username = udb.get_gitea_username(uid)
    if gitea_username is None:
        raise HTTPException(
            status_code=409,
            detail=f"用户 {bh_username} 尚未登录过本系统，无法分享（需对方先登录一次）",
        )
    return uid, gitea_username


async def _require_skill_admin(
    access: SkillsAccess, session: AsyncSession, org: str, skill_name: str, *, action: str, fresh: bool
) -> tuple[GiteaRepo, skill_authz.Grant | None]:
    """确认当前用户能管理该 skill 的点对点分享。返回放行的那个仓库和判定依据（公司 skill 才有）。
    无 repo→404；无权→403。

    个人空间：对 repo 有 admin 权。公司名下：以 skill_owners 登记的 owner 为准，且此刻仍在
    这家公司（skill_authz）——转让、代行之后 admin 位不再等于 owner。
    """
    repo_name = gitea_service.to_gitea_repo(skill_name)
    try:
        repo = await access.client.get_repo(org, repo_name, token=access.token)
    except GiteaError:
        logger.exception("拉 repo 权限失败 %s/%s", org, skill_name)
        raise HTTPException(status_code=500, detail="后端调用失败")
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
    if gitea_service.is_company_org(repo.owner_login):
        grant = await skill_authz.require_company_owner(
            access, session, repo, fresh=fresh, to="管理分享", action=action
        )
        return repo, grant
    perms = repo.permissions
    if not (perms and perms.admin):
        raise HTTPException(status_code=403, detail="无权管理该 skill 的分享（仅 owner 可分享）")
    return repo, None


async def _remove_collaborator_elevated(
    access: SkillsAccess, session: AsyncSession, org: str, repo: GiteaRepo, username: str,
    recipient_uid: str, still_shared, grant: skill_authz.Grant | None,
) -> bool:
    """用 admin token 移除刚按 owner 表放行的那个仓库（``repo``）的协作者。返回动没动 Gitea。

    按名字寻址：进锁后核对名字下还是同一个仓库，不是就 409。排队期间 skill 可能转让给了
    被分享方本人（转让会顺手清掉他的分享行）：锁里再看一次分享行还在不在、他是不是已经成了
    owner——否则这次撤销会把新 owner 的协作者位整个拿掉。admin token 被拒 → 503。
    """
    if not settings.gitea_admin_token:
        raise HTTPException(status_code=503, detail="撤销功能暂不可用")
    token = settings.gitea_admin_token
    async with skill_scopes.name_lock(org, repo.name):
        if not await still_shared():
            return False  # 转让已经把这条分享清掉了：没东西可撤
        # 权限是在锁外判的：排队期间 skill 转让给了别人（含被分享方本人），原 owner 就不能再撤了
        if grant is not None and not await skill_authz.still_allowed(session, access, grant, repo):
            raise HTTPException(status_code=409, detail="这个 skill 刚刚发生了变化，请刷新后重试")
        if await skill_owners.owner_of(session, repo.id) == recipient_uid:
            # 被分享方就是现在的 owner（转让后清老分享行没成功留下的）：这条分享已经没意义，
            # 只销账，绝不能动他的协作者位——那是 owner 的 admin 位
            return True
        try:
            now = await access.client.get_repo(org, repo.name, token=token)
            if now is None:
                raise GiteaNotFound(404, "repo gone")
            if now.id != repo.id:
                raise HTTPException(status_code=409, detail="这个 skill 刚刚发生了变化，请刷新后重试")
            await access.client.remove_collaborator(org, repo.name, username, token=token)
        except GiteaNotFound:
            raise
        except GiteaError as exc:
            _admin_token_refused(exc, org, repo.name, "撤销")
            raise
    return True


class ShareRequest(BaseModel):
    username: str  # 被分享者的 bh 用户名


class ShareInfo(BaseModel):
    username: str  # bh 用户名（对外不暴露 Gitea 用户名）


class ShareListResponse(BaseModel):
    shares: list[ShareInfo]


@router.post("/{org}/{skill_name}/share", status_code=204)
async def share_skill(
    org: str,
    skill_name: str,
    body: ShareRequest,
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """点对点分享 skill 给某用户（被分享方获 read 权，可查看 / 安装 / 使用）。仅
    repo admin（owner）可分享。按 bh 用户名指定，对方须已登录过本系统。幂等。"""
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    # 公司名下的 skill 不走点对点：这条路不看公司边界，能把它分享给别家公司的人。
    # 公司 skill 分享到 Team / 公司（skill_sharing）。存量的点对点分享照常生效、可撤。
    if gitea_service.is_company_org(org):
        raise HTTPException(status_code=400, detail="公司的 skill 请分享到 Team 或全公司")
    bh_username = _validate_share_username(body.username)

    recipient_uid, target_gitea = _resolve_recipient(bh_username)
    assert access.user is not None  # require_skills_write 已保证
    if recipient_uid == access.user.id:
        raise HTTPException(status_code=400, detail="不能分享给自己")

    # 个人名下的 skill 可能正在被迁进公司（skill_migrate）：和迁移拿同一把按名字的锁，
    # 否则这里加的协作者 / 记的行会落在一个已经搬走的路径上
    async with skill_scopes.name_lock(org, gitea_service.to_gitea_repo(skill_name)):
        repo_name = (await _require_skill_admin(access, session, org, skill_name, action="p2p_share", fresh=True))[0].name
        # 1) 给 Gitea repo 加 read 协作者（保证对方真能读，私有 skill 必需）。先查是否
        #    已是协作者：是 → 不重复 PUT，避免把运维/外部手加的 write/admin 降级成 read，
        #    且撤销时不会误删（created_collaborator=False）。
        try:
            already = await access.client.is_collaborator(
                org, repo_name, target_gitea, token=access.token
            )
        except GiteaNotFound:
            raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
        except GiteaError:
            logger.exception("查协作者失败 %s/%s → %s", org, skill_name, bh_username)
            raise HTTPException(status_code=500, detail="后端调用失败")

        created_collab = False
        if not already:
            try:
                await access.client.add_collaborator(
                    org, repo_name, target_gitea, permission="read", token=access.token
                )
                created_collab = True
            except GiteaNotFound:
                raise HTTPException(status_code=404, detail=f"Skill not found: {org}/{skill_name}")
            except GiteaError as exc:
                if exc.status_code == 403:
                    raise HTTPException(status_code=403, detail="无权分享该 skill（仅 owner 可分享）")
                if exc.status_code == 422:
                    # Gitea 对"目标是 repo owner 本人 / org repo 加自身"等的兜底
                    raise HTTPException(status_code=400, detail="无法分享给该用户")
                logger.exception("分享 skill 失败 %s/%s → %s", org, skill_name, bh_username)
                raise HTTPException(status_code=500, detail="后端调用失败")

        # 2) 记录分享关系（驱动可见性）。已存在则幂等跳过；DB 写失败时补偿撤回刚加的
        #    协作者，避免「返回失败但已授予读权限」的孤儿状态。
        existing = (
            await session.exec(
                select(SkillShare).where(
                    SkillShare.skill_org == org,
                    SkillShare.skill_name == skill_name,
                    SkillShare.recipient_user_id == recipient_uid,
                )
            )
        ).first()
        if existing is None:
            session.add(
                SkillShare(
                    skill_org=org,
                    skill_name=skill_name,
                    recipient_user_id=recipient_uid,
                    sharer_user_id=access.user.id,
                    created_collaborator=created_collab,
                )
            )
            try:
                await session.commit()
            except IntegrityError:
                # 并发下另一请求已插入同一 (skill, recipient) → 唯一约束撞了，幂等成功
                await session.rollback()
            except Exception:
                await session.rollback()
                if created_collab:
                    # 补偿：DB 没记上，撤回刚加的协作者，别留下不可见/不可撤的读权限
                    try:
                        await access.client.remove_collaborator(
                            org, repo_name, target_gitea, token=access.token
                        )
                    except GiteaError:
                        logger.exception(
                            "分享 DB 写失败后补偿移除协作者也失败 %s/%s → %s",
                            org, skill_name, bh_username,
                        )
                logger.exception("分享写库失败 %s/%s → %s", org, skill_name, bh_username)
                raise HTTPException(status_code=500, detail="后端调用失败")
        elif created_collab and not existing.created_collaborator:
            # 行已存在但标记为「非本功能建协作者」，而本次又确实新建了协作者（如：之前
            # 对方是外部协作者→存了 False，后被移除，现重新分享）。把标记升为 True，否则
            # 撤销时只删行不移协作者，留下不可撤的孤儿读权限。只升不降。
            existing.created_collaborator = True
            await session.commit()
        logger.info(
            "Shared skill %s/%s with %s by %s",
            org, skill_name, bh_username, access.user.id,
        )


@router.get("/{org}/{skill_name}/shares", response_model=ShareListResponse)
async def list_skill_shares(
    org: str,
    skill_name: str,
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """列出该 skill 被点对点分享给了哪些用户（从 BH skill_shares 表读）。仅 repo
    admin（owner）可查看——否则只读被分享方也能枚举名单。"""
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    await _require_skill_admin(access, session, org, skill_name, action="p2p_list", fresh=False)
    rows = (
        await session.exec(
            select(SkillShare).where(
                SkillShare.skill_org == org,
                SkillShare.skill_name == skill_name,
            )
        )
    ).all()
    udb = get_user_db()
    shares: list[ShareInfo] = []
    for row in rows:
        user = udb.get_by_id(row.recipient_user_id)
        if user is None:
            continue  # 用户已注销，跳过
        shares.append(ShareInfo(username=user.username))
    return ShareListResponse(shares=shares)


@router.delete("/{org}/{skill_name}/shares/{username}", status_code=204)
async def revoke_skill_share(
    org: str,
    skill_name: str,
    username: str,
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    """撤销点对点分享：以 BH 表为准。没有这条分享记录 → 不动 Gitea（幂等返回，
    避免误删运维/外部手加的协作者）。有记录且协作者是本功能加的 → 一并移除 Gitea
    协作者。仅 repo admin 可撤销。"""
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    bh_username = _validate_share_username(username)
    recipient_uid, target_gitea = _resolve_recipient(bh_username)
    async with contextlib.AsyncExitStack() as held:
        if not gitea_service.is_company_org(org):
            # 同 share_skill：和迁移串行。公司名下的在 _remove_collaborator_elevated 里拿锁
            await held.enter_async_context(skill_scopes.name_lock(org, gitea_service.to_gitea_repo(skill_name)))
        repo, grant = await _require_skill_admin(access, session, org, skill_name, action="p2p_revoke", fresh=True)
        repo_name = repo.name

        # 1) 以表为真源：没有分享记录就不碰 Gitea（不误删非本功能建立的协作者）。
        share_row = select(SkillShare).where(
            SkillShare.skill_org == org,
            SkillShare.skill_name == skill_name,
            SkillShare.recipient_user_id == recipient_uid,
        )
        row = (await session.exec(share_row)).first()
        if row is None:
            return  # 没这条分享，幂等

        # 2) 仅移除「本功能加的」协作者；分享前对方已是协作者的不动 Gitea。先移除再删行
        #    （移除失败则保留行，可重试；不会出现已失权但仍显示已分享之外的更糟态）。
        if row.created_collaborator:
            try:
                if gitea_service.is_company_org(org):
                    # 公司 skill 刚按 owner 表放行：登记的 owner 未必还有 admin 位（转让之后），
                    # 用 admin token 代撤。按名字寻址，进锁并核对还是同一个仓库、分享行还在

                    async def _still_shared() -> bool:
                        return (await session.exec(share_row)).first() is not None

                    if not await _remove_collaborator_elevated(
                        access, session, org, repo, target_gitea, recipient_uid, _still_shared, grant
                    ):
                        return
                else:
                    await access.client.remove_collaborator(
                        org, repo_name, target_gitea, token=access.token
                    )
            except GiteaNotFound:
                pass  # repo/协作者已不在 → 视作已撤
            except GiteaError as exc:
                if exc.status_code == 403:
                    raise HTTPException(status_code=403, detail="无权撤销该 skill 的分享")
                logger.exception("撤销分享 %s/%s → %s 失败", org, skill_name, bh_username)
                raise HTTPException(status_code=500, detail="后端调用失败")

        await session.delete(row)
        await session.commit()
        logger.info(
            "Revoked share of skill %s/%s from %s by %s",
            org, skill_name, bh_username, access.user.id if access.user else "?",
        )


@router.get("/{org}/{skill_name}/tree", response_model=DirListResponse)
async def list_skill_dir(
    org: str,
    skill_name: str,
    path: str = Query("", description="目录路径；空=仓库根。非递归，只列这一层（懒加载文件树）"),
    ref: str | None = Query(None, description="tag / branch；缺省取默认分支"),
    access: SkillsAccess = Depends(get_skills_access),
):
    """列单层目录——文件树懒加载用，点开哪层拉哪层。

    替代递归全量 /files：后者对含上万文件的 repo 要逐目录串行调 gitea contents，
    动辄数十秒且会被 2000 文件上限截断。本接口一次 contents 调用只取一层（毫秒级）。
    """
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    _enforce_anonymous_org_allowlist(org, access)
    dir_path = _validate_repo_dir_path(path)

    repo_name = gitea_service.to_gitea_repo(skill_name)
    repo, token = await _resolve_readable(access, org, skill_name)

    effective_ref = ref or repo.default_branch
    items = await access.client.list_dir(
        org, repo_name, dir_path, ref=effective_ref, token=token
    )
    return DirListResponse(entries=gitea_service.dir_entries_from_contents(items))


@router.get("/{org}/{skill_name}/files", response_model=FileListResponse)
async def list_skill_files(
    org: str,
    skill_name: str,
    ref: str | None = Query(None, description="tag / branch；缺省取默认分支"),
    access: SkillsAccess = Depends(get_skills_access),
):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    _enforce_anonymous_org_allowlist(org, access)

    repo_name = gitea_service.to_gitea_repo(skill_name)
    repo, token = await _resolve_readable(access, org, skill_name)

    effective_ref = ref or repo.default_branch
    listing = await gitea_service.list_repo_files_recursive(
        access.client,
        owner=org,
        repo=repo_name,
        token=token,
        ref=effective_ref,
    )
    # 同下载/单文件接口——挡 .env/凭据等敏感名（Codex P1：单文件接口绕过下载过滤）
    safe_files = [f for f in listing.files if not gitea_service.is_sensitive_archive_path(f.path)]
    return FileListResponse(files=safe_files, truncated=listing.truncated)


@router.get("/{org}/{skill_name}/files/{file_path:path}", response_model=FileContentResponse)
async def get_file_content(
    org: str,
    skill_name: str,
    file_path: str,
    ref: str | None = Query(None),
    access: SkillsAccess = Depends(get_skills_access),
):
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    _enforce_anonymous_org_allowlist(org, access)
    file_path = _validate_repo_file_path(file_path)
    if gitea_service.is_sensitive_archive_path(file_path):
        raise HTTPException(status_code=404, detail=f"File not found: {file_path}")

    if gitea_service.is_binary_path(file_path):
        raise HTTPException(status_code=400, detail="Binary file cannot be displayed")

    repo_name = gitea_service.to_gitea_repo(skill_name)
    repo, token = await _resolve_readable(access, org, skill_name)

    effective_ref = ref or repo.default_branch
    file = await access.client.get_file(
        org, repo_name, file_path, ref=effective_ref, token=token
    )
    if file is None:
        raise HTTPException(status_code=404, detail=f"File not found: {file_path}")
    if file.size > settings.max_file_read_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File too large ({file.size} bytes). Max: {settings.max_file_read_bytes} bytes",
        )

    content = gitea_service.decode_file_text(file)
    if content is None:
        raise HTTPException(status_code=400, detail="File is not valid UTF-8 text")

    return FileContentResponse(
        path=file_path,
        content=content,
        language=gitea_service.file_language(file_path),
    )


@router.get("/{org}/{skill_name}/download")
async def download_skill(
    org: str,
    skill_name: str,
    ref: str | None = Query(None),
    installed_only: bool = Query(
        False,
        description="为 true 时，未安装（未 star）则返回只含提示 SKILL.md 的 zip 而非真内容",
    ),
    access: SkillsAccess = Depends(get_skills_access),
    session: AsyncSession = Depends(get_session),
):
    """后端代理流式下载——不要把 Gitea token 放进 redirect URL 让浏览器/代理日志看到。

    存在性 + 权限校验过后，向 Gitea archive 端点发请求，把响应字节流原样
    转给客户端。token 仅在 Authorization header 里。
    """
    _validate_path_component(org, "org")
    _validate_path_component(skill_name, "skill_name")
    _enforce_anonymous_org_allowlist(org, access)

    repo_name = gitea_service.to_gitea_repo(skill_name)
    repo, token = await _resolve_readable(access, org, skill_name)

    # installed_only：没安装就返回只含提示 SKILL.md 的 zip（匿名无 star→视为没装）。
    # Gitea 拉 star 失败（哨兵）→ fail-open 放行，照常下发真 zip。
    if installed_only:
        starred_ids = await _maybe_starred_ids(access)
        if starred_ids is not _STARS_ERROR and not (starred_ids and repo.id in starred_ids):
            return Response(
                content=_not_installed_zip(f"{org}/{skill_name}", skill_name),
                media_type="application/zip",
                headers={
                    "Content-Disposition": f'attachment; filename="{skill_name}-not-installed.zip"',
                    # 让消费方（BA download）能识别这是「未安装」占位，不当真 skill 落盘。
                    "X-Skill-Installed": "false",
                },
            )

    effective_ref = ref or repo.default_branch
    # 下载要过滤掉 .env/凭据等敏感文件——直接代理 Gitea 归档会把这些原样发出去
    # （Codex P1 反馈）。这里 download → 内存重打包 → 返回过滤后的 zip。
    filtered = await _download_filtered_archive(access, org, repo_name, effective_ref, token=token)
    filename = f"{skill_name}-{effective_ref}.zip"

    # 取真内容也算一次调用量——agent（BA）取 skill 走的就是这个 download 端点（不走详情）。
    # skill_id/category 与详情端点同源，合并进同一行计数；占位 zip 已在上面 return、不到这。
    # 统计失败绝不影响下载（zip 已生成）：吞掉 + rollback。
    try:
        skill_id = f"{repo.owner_login}/{gitea_service.public_skill_name(repo.name)}"
        await skill_stats.record_call(session, skill_id, gitea_service.repo_category(repo) or "", repo_id=repo.id)
        # 登录用户（含 BA 用其 PAT 代取）→ 记一次「最近使用」
        if access.user is not None:
            display, _ = gitea_service.split_repo_description(
                repo.description, fallback=skill_name
            )
            await skill_stats.record_recent(
                session, access.user.id, skill_id, display, repo.owner_display_name, repo_id=repo.id
            )
    except Exception:  # noqa: BLE001
        await session.rollback()
    return Response(
        content=filtered,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


async def _download_filtered_archive(
    access: SkillsAccess, owner: str, repo_name: str, ref: str, *, token: str | None = None
) -> bytes:
    """从 Gitea 拉归档 → 解压 → 剔除 _DOWNLOAD_SENSITIVE_GLOBS 命中的条目 →
    重打包后返回。Gitea 归档默认带顶层目录 \`<repo>/\`，过滤前剥掉以便匹配。
    """
    import io
    import zipfile

    archive_url = access.client.archive_url(owner, repo_name, ref)
    upstream = httpx.AsyncClient(timeout=settings.gitea_http_timeout, trust_env=False)
    try:
        try:
            resp = await upstream.get(
                archive_url, headers={"Authorization": f"token {token or access.token}"}
            )
        except httpx.HTTPError as exc:
            logger.exception("download proxy 上游连接失败 %s/%s", owner, repo_name)
            raise HTTPException(status_code=502, detail="下载源不可达") from exc
        if resp.status_code >= 400:
            raise HTTPException(
                status_code=502, detail=f"下载源响应 {resp.status_code}"
            )
        raw = resp.content
    finally:
        await upstream.aclose()

    try:
        zin = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        logger.exception("Gitea 归档不是合法 zip %s/%s", owner, repo_name)
        raise HTTPException(status_code=502, detail="归档解析失败") from exc

    # 找单顶层目录（Gitea 归档约定：顶层是 repo 名 `skill--<slug>`）
    names = [n for n in zin.namelist() if not n.endswith("/")]
    tops = {n.split("/", 1)[0] for n in names if "/" in n}
    top = (next(iter(tops)) + "/") if len(tops) == 1 else ""

    # 重写顶层目录为对外 slug（去 `skill--` 前缀）。前缀只活在 Gitea 一侧、不该泄漏
    # 对外——下游（ba）按对外 skill_id 的 slug 找目录解压，带前缀会导致解压失败。
    public_top = gitea_service.public_skill_name(repo_name)

    out_buf = io.BytesIO()
    with zipfile.ZipFile(out_buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            if info.is_dir():
                continue
            name = info.filename
            rel = name[len(top):] if top and name.startswith(top) else name
            if not rel or gitea_service.is_sensitive_archive_path(rel):
                continue
            data = zin.read(info)
            info.filename = f"{public_top}/{rel}"  # 保留 mode 等元数据，仅换路径
            zout.writestr(info, data)
    return out_buf.getvalue()

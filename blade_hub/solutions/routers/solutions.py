"""Solutions REST 路由——架构对照 routers/skills.py（同样靠 Gitea 当存储后端）。

端点：
- GET    /api/solutions                              列表
- GET    /api/solutions/orgs                         org 清单（含中文 display_name）
- GET    /api/solutions/{org}/{name}                 详情
- POST   /api/solutions/{org}/{name}?overwrite=...   首传/覆写（上传 zip）
- DELETE /api/solutions/{org}/{name}                 删 repo
- GET    /api/solutions/{org}/{name}/files           列文件
- GET    /api/solutions/{org}/{name}/files/{path}    单文件
- GET    /api/solutions/{org}/{name}/download        归档下载

界面尽量显示中文：建 solution 的入口接受 display_name → pinyin slug；
solution.yaml 里的 name/description 由 parser 直接读出来供详情/卡片展示。
"""

from __future__ import annotations

import base64
import logging
import re
from typing import Any

import httpx
import yaml
from fastapi import (
    APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Request, Response, UploadFile,
)

from ...auth import bo_authz
from ...config import settings
from ...endpoints import ServiceNotConfigured, public_service_url, service_url
from ...gitea import service as gitea_service
from ...reserved_orgs import is_reserved_org
from ...gitea.errors import GiteaError, GiteaNotFound
from ...models import FileContentResponse, FileEntry, FileListResponse
from ...auth.db import get_user_db
from ...routers.skills import SkillsAccess, get_skills_access, require_skills_write
from .. import (
    SOLUTION_REPO_PREFIX,
    blade_os,
    from_gitea_solution_repo,
    is_solution_repo,
    to_gitea_solution_repo,
)
from ..installs import starred_solution_full_ids
from ..models import (
    SolutionDeploymentStatus,
    SolutionDetail,
    SolutionListResponse,
    SolutionSummary,
    SolutionUploadResponse,
)
from ..validate import validate_solution_files
from ..parser import (
    SolutionReader,
    load_solution_logo,
    normalize_solution_type,
    parse_deploy_meta,
    parse_solution,
    parse_summary_only,
    pick_logo,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/solutions", tags=["solutions"])

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][\w.-]*$")
_MAX_LIST_PAGES = 40
_LIST_PAGE_SIZE = 50
# solution 比 skill 一般更大（含多个 role + 内嵌 skill）；上传上限放宽
_MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB
_MAX_UPLOAD_FILES = 1000


def _validate_path_component(value: str, param_name: str) -> None:
    if not _SAFE_NAME_RE.match(value or ""):
        raise HTTPException(status_code=400, detail=f"Invalid {param_name}")
    if param_name == "solution_name" and value.startswith(SOLUTION_REPO_PREFIX):
        raise HTTPException(status_code=400, detail=f"name must not start with {SOLUTION_REPO_PREFIX}")


def _validate_repo_file_path(file_path: str) -> str:
    if not file_path:
        raise HTTPException(status_code=400, detail="file_path is required")
    if file_path.startswith("/") or "\\" in file_path:
        raise HTTPException(status_code=400, detail="file_path must be relative")
    for seg in file_path.split("/"):
        if seg in ("", ".", ".."):
            raise HTTPException(status_code=400, detail="Invalid file_path segment")
        if any(ord(c) < 0x20 for c in seg):
            raise HTTPException(status_code=400, detail="Invalid file_path characters")
    return file_path


def _info_to_summary(
    info, *, org: str, org_display_name: str | None = None, install_count: int = 0
) -> SolutionSummary:
    return SolutionSummary(
        id=info.id,
        name=info.name,
        description=info.description,
        org=org,
        org_display_name=org_display_name,
        version=info.version,
        layout_type=info.layout_type,
        role_count=len(info.roles),
        builtin_skill_count=len(info.builtin_skill_ids),
        install_required=bool(info.deploy and info.deploy.install_required),
        install_count=install_count,
        type=info.type,
        logo_path=info.logo_path,
    )


def _deployment_status_from_row(row: dict | None) -> SolutionDeploymentStatus:
    """blade-os ManagedServiceOut → SolutionDeploymentStatus;None=尚未部署(draft)。"""
    if row is None:
        return SolutionDeploymentStatus(status="draft")
    raw = str(row.get("status") or "draft")
    # blade-os 的 `removed`(已拆除)在 BH 语义上等同「未部署」,归一成**干净** draft:
    # 否则前端 TERMINAL 集合不含 removed → 永久卡「部署中…」且轮询不停。
    # 必须连 service_url/last_error/blade_os_id 一起清空——blade-os 拆除后不清
    # service_url,若透传,前端按 draft 显示「未上线」却仍渲染指向已拆除服务的死链接。
    if raw == "removed":
        return SolutionDeploymentStatus(status="draft")
    return SolutionDeploymentStatus(
        status=raw,
        service_url=row.get("service_url"),
        last_error=row.get("last_error"),
        blade_os_id=row.get("id"),
    )


def _info_to_detail(
    info, *, org: str, org_display_name: str | None = None, install_count: int = 0
) -> SolutionDetail:
    return SolutionDetail(
        id=info.id,
        name=info.name,
        description=info.description,
        org=org,
        org_display_name=org_display_name,
        install_count=install_count,
        version=info.version,
        manifest_version=info.manifest_version,
        layout_type=info.layout_type,
        initial_mode=info.initial_mode,
        initial_message=info.initial_message,
        skill_tools_enabled=info.skill_tools_enabled,
        roles=info.roles,
        data=info.data,
        builtin_skill_ids=info.builtin_skill_ids,
        builtin_skills=info.builtin_skills,
        deploy=info.deploy,
        type=info.type,
        logo_path=info.logo_path,
    )


def _admin_token() -> str:
    return settings.gitea_admin_token or ""


async def _solution_read_token(access: SkillsAccess) -> str:
    admin_token = _admin_token()
    if admin_token and await bo_authz.platform_decision(access, fresh=False):
        return admin_token
    return access.token


async def _admin_all_solution_repos(access: SkillsAccess, *, token: str) -> list[Any]:
    """管理员全量：用 gitea admin token 搜全实例的 solution-- repo（跨所有用户 / org）。
    这样管理员才能看到别人个人空间里上传的 solution 并选择上线。"""
    out: list[Any] = []
    page = 1
    while page <= _MAX_LIST_PAGES:
        # 用 "solution" 关键词而非整前缀 "solution--"：Gitea 会按 "--" 分词，搜整前缀可能命中 0。
        # 末尾统一的 is_solution_repo(前缀) 过滤保证只留真正的 solution repo。
        batch = await access.client.search_repos(
            token=token, q="solution", page=page, limit=_LIST_PAGE_SIZE,
        )
        out.extend(batch)
        if len(batch) < _LIST_PAGE_SIZE:
            break
        page += 1
    if page > _MAX_LIST_PAGES:
        logger.warning(
            "管理员全量 solution 搜索达到分页上限 %d 页——可能有 solution 未列全",
            _MAX_LIST_PAGES,
        )
    return out


async def _deployed_solution_repos(access: SkillsAccess) -> list[Any]:
    """所有已上线（blade-os 上 origin=solution 的托管行）的 solution —— published，对所有人可见。
    用 admin token 取元数据：别人 namespace 的私有 repo，调用者自己的 PAT 读不到。"""
    token = _admin_token()
    if not token or not settings.blade_os_enabled():
        return []
    try:
        rows = await blade_os.list_services()
    except blade_os.BladeOsError:
        return []
    out: list[Any] = []
    for row in rows:
        if row.get("origin") != "solution":
            continue
        # 下线后 blade-os 会保留 status=removed 的托管行；那不算「已上线」——归一到 draft
        # 后跳过，否则已下线的方案仍出现在所有人的列表里、被发现/安装（Codex #193）。
        if _deployment_status_from_row(row).status == "draft":
            continue
        # blade-os 的托管行 name == deployment_name(org, name) == "org/name"
        sol_org, _, sol_name = (row.get("name") or "").partition("/")
        if not sol_org or not sol_name:
            continue
        try:
            repo = await access.client.get_repo(
                sol_org, to_gitea_solution_repo(sol_name), token=token,
            )
        except GiteaError:
            continue
        if repo is not None:
            out.append(repo)
    return out


async def _fetch_solution_repos(
    access: SkillsAccess, *, org: str | None, inventory_token: str
) -> list[Any]:
    """翻页拉 repo 并过滤出带 solution-- 前缀的。

    可见性分层：
    - 管理员：全实例所有 solution（admin token 搜），跨 org、含所有人上传的（据此挑上线）。
    - 普通 / 匿名：preset org + 自己看得到的（个人 + 加入的 org）+ 所有**已上线**的（published）。
    """
    repos: list[Any] = []
    page = 1
    if org is None:
        if inventory_token:
            repos.extend(await _admin_all_solution_repos(access, token=inventory_token))
        else:
            # preset org + 用户自己看得到的（个人 + 加入的 org）。不带 preset 的话登录用户
            # 看不到种子 solutions，反而比匿名还少（Codex P2 反馈）。
            # solution 没有专属 preset org，散在通用那批里（靠 solution-- 前缀区分）。
            # 按 SOLUTION_REPO_PREFIX 过滤会返回空列表、让 solution 全消失。
            for preset in gitea_service.preset_org_names(gitea_service.SKILL_REPO_PREFIX):
                page = 1
                while page <= _MAX_LIST_PAGES:
                    batch = await access.client.list_repos_in_org(
                        preset, token=access.token, page=page, limit=_LIST_PAGE_SIZE,
                    )
                    repos.extend(batch)
                    if len(batch) < _LIST_PAGE_SIZE:
                        break
                    page += 1
            if access.is_authenticated:
                page = 1
                while page <= _MAX_LIST_PAGES:
                    batch = await access.client.list_my_repos(
                        token=access.token, page=page, limit=_LIST_PAGE_SIZE,
                    )
                    repos.extend(batch)
                    if len(batch) < _LIST_PAGE_SIZE:
                        break
                    page += 1
            # 已上线的 solution 对**登录用户**可见（含别人上传的）——据此发现可安装的方案。
            # 匿名不加：匿名的 detail/files/logo 仍走 preset 白名单，加了会「看得到卡片、点不开」。
            if access.is_authenticated:
                repos.extend(await _deployed_solution_repos(access))
    else:
        # 指定 org：管理员用 admin token 看任意 org，否则走调用者 PAT（受 Gitea 成员关系限制）。
        tok = inventory_token or access.token
        while page <= _MAX_LIST_PAGES:
            batch = await access.client.list_repos_in_org(
                org, token=tok, page=page, limit=_LIST_PAGE_SIZE,
            )
            repos.extend(batch)
            if len(batch) < _LIST_PAGE_SIZE:
                break
            page += 1
    # 去重 + 过滤 solution-- 前缀
    seen: set[int] = set()
    out = []
    for r in repos:
        if r.id in seen or not is_solution_repo(r.name):
            continue
        seen.add(r.id)
        out.append(r)
    return out


def _enforce_anonymous_org_allowlist(org: str, access: SkillsAccess) -> None:
    """匿名只放行通用预置 org（solution 与 skill 同住那批）。

    不能用「任意预置 org」：模板的预置 org 里可能有私有的 solution-- 仓库，放行后
    匿名走 admin token 就读得到。
    """
    if access.is_authenticated:
        return
    if org in gitea_service.preset_org_names(gitea_service.SKILL_REPO_PREFIX):
        return
    raise HTTPException(status_code=404, detail=f"Org not found: {org}")


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.get("/orgs")
async def list_solution_orgs(access: SkillsAccess = Depends(get_skills_access)):
    """solution 的可见 org——和 skill 那侧同源（preset + 用户加入的 + 自己 namespace）。
    前端 SolutionListPage / SolutionUploadPage 用它做归属选项。
    """
    # 排除集 = 平台保留 org（presets.yaml 的 preset org、模板 org、bo 投影的 pool-* / org-*），
    # 与上传路由的 is_reserved_org 判据同源：选择器给出的选项必须都是真能传的。
    display_by_slug: dict[str, str] = {}
    user_orgs_names: list[str] = []
    if access.is_authenticated:
        try:
            my_orgs = await access.client.list_my_orgs(token=access.token)
            user_orgs_names = [o.username for o in my_orgs if not is_reserved_org(o.username)]
            for o in my_orgs:
                if o.full_name:
                    display_by_slug[o.username] = o.full_name
        except GiteaError:
            logger.exception("list_my_orgs 失败 user=%s", access.user.id if access.user else "?")
    # solution 没有「精选」概念：presets 只铺 skill，featured/preset org 里没有任何
    # solution，列出来就是个空的只读 tab（误导）。故 solution 归属只列用户可写空间
    # （个人 namespace + 已加入的非 preset org），不含 preset。
    orgs = list(user_orgs_names)
    if access.gitea_username and access.gitea_username not in orgs:
        orgs.append(access.gitea_username)
    options = [
        {
            "id": o,
            "display_name": "我的" if o == access.gitea_username else display_by_slug.get(o, o),
            # preset org 上传会被拒(403),个人 namespace / 加入的 org 才可写 —— 前端据此
            # 默认选第一个可写项,避免默认落到只读 preset 让首次上传失败。
            # 个人 namespace 永远可写（上传路由同样只对 org != 自己 做保留判定），
            # 存量里恰好叫 pool-x 的个人账号不能被自己的名字挡在外面。
            "writable": o == access.gitea_username or not is_reserved_org(o),
        }
        for o in orgs
    ]
    return {"orgs": orgs, "org_options": options}


@router.get("", response_model=SolutionListResponse)
async def list_solutions(
    org: str | None = Query(None),
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    access: SkillsAccess = Depends(get_skills_access),
):
    """列出可见 solution。每个 solution 都要读 solution.yaml 才能拼出名/描述
    /role 数/builtin 数——和 skill list 类似有 N 次调用，规模上来后再优化。"""
    if org is not None:
        _validate_path_component(org, "org")
        _enforce_anonymous_org_allowlist(org, access)

    decision = await bo_authz.platform_decision(access, fresh=False)
    platform_admin = access.is_admin if decision is None else decision
    inventory_token = _admin_token() if platform_admin else ""
    manifest_token = (inventory_token if decision else "") or access.token
    repos = await _fetch_solution_repos(access, org=org, inventory_token=inventory_token)
    total = len(repos)
    page_repos = repos[offset : offset + limit]
    summaries: list[SolutionSummary] = []
    for repo in page_repos:
        sol_name = from_gitea_solution_repo(repo.name) or repo.name
        owner = repo.owner_login
        reader = SolutionReader(
            access.client, owner, repo.name, ref=repo.default_branch or "main",
            token=manifest_token,
        )
        try:
            info = await parse_summary_only(reader, org=owner, solution_id=sol_name)
        except GiteaError:
            logger.exception("读 solution.yaml 失败 %s/%s", owner, repo.name)
            continue
        if info is None:
            continue
        # org 展示名跟 skill 列表同源：个人 namespace 显示「我的」，否则 org 全名/slug。
        org_display = gitea_service._org_display(
            owner, access.gitea_username, repo.owner_display_name
        )
        summaries.append(
            _info_to_summary(
                info,
                org=owner,
                org_display_name=org_display,
                install_count=repo.stars_count,
            )
        )

    await _enrich_summaries(summaries, access)
    return SolutionListResponse(solutions=summaries, total=total, offset=offset, limit=limit)


async def _enrich_summaries(
    summaries: list[SolutionSummary], access: SkillsAccess
) -> None:
    """给列表卡片补 installed(已 star) + deploy_status/service_url(blade-os 实时)。

    两者都是 best-effort:star 列表或 blade-os 不可达时不让整张列表挂,只是少标几个状态。
    """
    if access.is_authenticated:
        try:
            starred = await starred_solution_full_ids(access.client, token=access.token)
            for s in summaries:
                if s.id in starred:
                    s.installed = True
        except GiteaError:
            logger.exception("拉 starred solutions 失败 user=%s", access.user.id if access.user else "?")
    await enrich_deploy_status(summaries)


async def enrich_deploy_status(summaries: list[SolutionSummary]) -> None:
    """给摘要补 deploy_status/service_url(blade-os 实时)。best-effort。

    服务型(compose)与界面+skill(external 假上线)都可能有托管行,按 name 匹配;
    必须只认 ``origin==solution`` 行,避免同名的非方案服务被当成本方案的部署态。
    """
    if not settings.blade_os_enabled():
        return
    try:
        rows = await blade_os.list_services()
    except blade_os.BladeOsError:
        logger.warning("enrich 部署状态失败(blade-os 不可达)")
        return
    by_name = {r.get("name"): r for r in rows if r.get("origin") == "solution"}
    for s in summaries:
        row = by_name.get(s.id)
        if row is None:
            continue
        st = _deployment_status_from_row(row)
        s.deploy_status = st.status
        s.service_url = st.service_url


@router.get("/{org}/{solution_name}", response_model=SolutionDetail)
async def get_solution(
    org: str, solution_name: str,
    access: SkillsAccess = Depends(get_skills_access),
):
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    _enforce_anonymous_org_allowlist(org, access)

    repo_name = to_gitea_solution_repo(solution_name)
    read_token = await _solution_read_token(access)
    repo = await access.client.get_repo(org, repo_name, token=read_token)
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")

    reader = SolutionReader(
        access.client, org, repo_name, ref=repo.default_branch or "main",
        token=read_token,
    )
    info = await parse_solution(reader, org=org, solution_id=solution_name)
    if info is None:
        raise HTTPException(status_code=404, detail="solution.yaml 不存在或非法")
    org_display = gitea_service._org_display(
        org, access.gitea_username, repo.owner_display_name
    )
    detail = _info_to_detail(
        info, org=org, org_display_name=org_display, install_count=repo.stars_count
    )
    # 详情可能用站点 admin token 读取，属主权限仍以该用户的 PAT 为准。
    caller_repo = repo
    if read_token != access.token:
        try:
            caller_repo = await access.client.get_repo(org, repo_name, token=access.token)
        except GiteaError:
            caller_repo = None
    detail.is_owner = bool(
        access.gitea_username and caller_repo and caller_repo.id == repo.id
        and caller_repo.permissions and caller_repo.permissions.admin
    )

    # installed:当前用户是否已收藏(star)。
    if access.is_authenticated:
        try:
            starred = await starred_solution_full_ids(access.client, token=access.token)
            detail.installed = f"{org}/{solution_name}" in starred
        except GiteaError:
            logger.exception("详情页拉 starred 失败 %s/%s", org, solution_name)
    # deployment:查 blade-os 实时状态(best-effort)。服务型(compose)与界面+skill
    # (external 假上线)都可能有托管记录,故不再按 install_required 过滤。
    if settings.blade_os_enabled():
        try:
            row = await blade_os.find_deployment(org, solution_name)
            detail.deployment = _deployment_status_from_row(row)
        except blade_os.BladeOsError:
            logger.warning("详情页查部署状态失败(blade-os 不可达)%s/%s", org, solution_name)
            detail.deployment = SolutionDeploymentStatus(status="draft")
    return detail


@router.post("/{org}/{solution_name}", response_model=SolutionUploadResponse, status_code=201)
async def upload_solution(
    org: str, solution_name: str,
    file: UploadFile = File(...),
    overwrite: bool = Query(False),
    access: SkillsAccess = Depends(require_skills_write),
):
    """上传 zip：首传新建 repo + 推内容；overwrite=true 时把 main 内容覆盖成新 zip。

    版本上 1a 方案——不打 tag、不发 release，main 即正式版（solution.yaml 里的
    `version:` 字段纯展示）。
    """
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    repo_name = to_gitea_solution_repo(solution_name)
    zip_bytes = await file.read()
    if len(zip_bytes) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="上传文件过大")

    # 解 zip → 完整校验:一次性收集所有问题,中文自然语言整批返回(不是改一个报一个)。
    try:
        files = _unpack_solution_zip(zip_bytes)
    except _UnpackError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    problems = validate_solution_files(files)
    if problems:
        raise HTTPException(
            status_code=400,
            detail="解决方案校验未通过,请修正以下问题:\n" + "\n".join(f"· {p}" for p in problems),
        )

    in_org = org != access.gitea_username
    if in_org:
        # 写侧用与资源类型无关的「平台保留」判据
        if is_reserved_org(org):
            raise HTTPException(status_code=403, detail="不能在预置组织下新建 solution")

    existing = await access.client.get_repo(org, repo_name, token=access.token)
    if existing is not None and not overwrite:
        raise HTTPException(status_code=409, detail=f"{org}/{solution_name} 已存在；带 overwrite=true 覆盖")

    if existing is None:
        # 首传：建 repo
        try:
            if in_org:
                await access.client.create_repo_in_org(
                    org, repo_name, token=access.token,
                    description=_repo_description_from_yaml(files[SOLUTION_FILENAME]),
                    auto_init=True,
                )
            else:
                await access.client.create_user_repo(
                    repo_name, token=access.token,
                    description=_repo_description_from_yaml(files[SOLUTION_FILENAME]),
                    auto_init=True,
                )
        except GiteaError as exc:
            if exc.status_code in (409, 422):
                raise HTTPException(status_code=409, detail="同名 solution 已存在")
            if exc.status_code == 403:
                raise HTTPException(status_code=403, detail="无权在该组织下新建 solution")
            logger.exception("建 solution repo 失败 %s/%s", org, repo_name)
            raise HTTPException(status_code=500, detail="后端调用失败")

    # 同步到 main（首传含 README→被 delete；覆写整体替换）
    branch = (existing.default_branch if existing else "main") or "main"
    try:
        current_tree = await access.client.get_tree(org, repo_name, branch, token=access.token)
        ops = gitea_service.build_sync_operations(current_tree, files)
        if ops:
            await access.client.batch_contents(
                org, repo_name, files=ops,
                message="upload solution", branch=branch, token=access.token,
            )
    except GiteaError as exc:
        # 首传失败回滚——和 skill create 同款兜底。org 下「能建」未必「能删」，
        # 用户 PAT 删失败时退回 admin token（Codex P2 反馈：原写法 admin 兜底
        # 错放在 else 里，永远跑不到正确的失败分支）。
        if existing is None:
            user_delete_failed = False
            try:
                await access.client.delete_repo(org, repo_name, token=access.token)
            except GiteaError:
                user_delete_failed = True
                logger.warning("用户 PAT 回滚删 solution repo 失败 %s/%s", org, repo_name)
            if user_delete_failed and settings.gitea_admin_token:
                try:
                    await access.client.delete_repo(
                        org, repo_name, token=settings.gitea_admin_token
                    )
                except GiteaError:
                    logger.exception("admin 兜底回滚删 solution repo 也失败 %s/%s", org, repo_name)
        if exc.status_code == 403:
            raise HTTPException(status_code=403, detail="无权上传该 solution")
        logger.exception("批量写 solution 内容失败 %s/%s", org, repo_name)
        raise HTTPException(status_code=500, detail="内容写入失败")

    return SolutionUploadResponse(
        id=f"{org}/{solution_name}",
        message="created" if existing is None else "updated",
    )


@router.delete("/{org}/{solution_name}", status_code=204)
async def delete_solution(
    org: str, solution_name: str,
    access: SkillsAccess = Depends(require_skills_write),
):
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    repo_name = to_gitea_solution_repo(solution_name)

    # 查当前上线状态（删除守卫 + 管理员删前下线用）。blade-os 不可达时 **fail-closed**：
    # 无法确认是否上线就不删，避免误删已上线方案、坑掉已安装用户。
    deployed = None
    if settings.blade_os_enabled():
        try:
            row = await blade_os.find_deployment(org, solution_name)
        except blade_os.BladeOsError:
            raise HTTPException(
                status_code=503,
                detail="无法确认方案上线状态（blade-os 不可达），请稍后再试",
            )
        # status=removed（下线后残留的托管行）归一成「未部署」——否则属主下线后仍被
        # 409 挡住、永远删不了自己的仓，破坏「管理员下线后属主可删」（Codex #193）。
        if row is not None and _deployment_status_from_row(row).status != "draft":
            deployed = row

    # 已上线：非管理员不能删（embedded 属主可自行下线后再删；custom 须管理员下线）；
    # 管理员先下线再删，避免留下孤儿服务。
    platform_admin = await bo_authz.is_platform_admin(access, fresh=True)
    if deployed:
        if not platform_admin:
            raise HTTPException(
                status_code=409,
                detail="该方案已上线，请先下线后再删除（custom 方案须由平台管理员下线）",
            )
        if deployed.get("id"):
            try:
                await blade_os.teardown(deployed["id"])
            except blade_os.BladeOsError:
                raise HTTPException(
                    status_code=502,
                    detail="下线该方案失败，未执行删除；请重试或手动下线后再删",
                )

    # 管理员用 admin token 删（越过 Gitea 属主限制，可删任意人上传的）；否则走调用者 PAT。
    if platform_admin and not _admin_token():
        logger.warning("管理员删除但未配置 gitea admin token，降级用用户 PAT（可能删不了别人的）")
    del_token = _admin_token() if (platform_admin and _admin_token()) else access.token
    try:
        await access.client.delete_repo(org, repo_name, token=del_token)
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    except GiteaError as exc:
        if exc.status_code == 403:
            raise HTTPException(status_code=403, detail="无权删除该 solution")
        logger.exception("删 solution repo 失败 %s/%s", org, repo_name)
        raise HTTPException(status_code=500, detail="后端调用失败")


@router.get("/{org}/{solution_name}/files", response_model=FileListResponse)
async def list_solution_files(
    org: str, solution_name: str,
    access: SkillsAccess = Depends(get_skills_access),
):
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    _enforce_anonymous_org_allowlist(org, access)

    repo_name = to_gitea_solution_repo(solution_name)
    read_token = await _solution_read_token(access)
    repo = await access.client.get_repo(org, repo_name, token=read_token)
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    try:
        tree = await access.client.get_tree(
            org, repo_name, repo.default_branch or "main", token=read_token,
        )
    except GiteaError:
        logger.exception("读 tree 失败 %s/%s", org, repo_name)
        raise HTTPException(status_code=500, detail="后端调用失败")
    # 同下载过滤——单文件接口也得挡 .env/凭据等敏感名，否则浏览器直接拼路径
    # 就能绕过下载的过滤（Codex P1 反馈）。
    entries = [
        FileEntry(
            path=e["path"],
            size=int(e.get("size") or 0),
            is_binary=gitea_service.is_binary_path(e["path"]),
        )
        for e in tree
        if e.get("path") and e.get("type") != "tree"
        and not gitea_service.is_sensitive_archive_path(e["path"])
    ]
    return FileListResponse(files=entries)


@router.get("/{org}/{solution_name}/files/{file_path:path}", response_model=FileContentResponse)
async def get_solution_file(
    org: str, solution_name: str, file_path: str,
    access: SkillsAccess = Depends(get_skills_access),
):
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    _enforce_anonymous_org_allowlist(org, access)
    file_path = _validate_repo_file_path(file_path)
    # 单文件接口和下载用同一份敏感名过滤——否则直接拼 `.env` 路径就绕过去了。
    if gitea_service.is_sensitive_archive_path(file_path):
        raise HTTPException(status_code=404, detail="File not found")
    if gitea_service.is_binary_path(file_path):
        raise HTTPException(status_code=400, detail="Binary file cannot be displayed")

    repo_name = to_gitea_solution_repo(solution_name)
    read_token = await _solution_read_token(access)
    repo = await access.client.get_repo(org, repo_name, token=read_token)
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    f = await access.client.get_file(
        org, repo_name, file_path, ref=repo.default_branch, token=read_token,
    )
    if f is None:
        raise HTTPException(status_code=404, detail="File not found")
    if f.size > settings.max_file_read_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"File too large ({f.size} bytes). Max: {settings.max_file_read_bytes} bytes",
        )
    text = gitea_service.decode_file_text(f)
    if text is None:
        # 二进制 / 非 UTF-8 → 与 skill 单文件接口一致 400，别把 None 静默吞成空文件
        # （Codex P2 反馈）。
        raise HTTPException(status_code=400, detail="File is not valid UTF-8 text")
    return FileContentResponse(
        path=file_path,
        content=text,
        language=gitea_service.file_language(file_path),
    )


@router.get("/{org}/{solution_name}/download")
async def download_solution(
    org: str, solution_name: str, request: Request,
    access: SkillsAccess = Depends(get_skills_access),
):
    """下载 solution 归档（zip）。和 skill 同款——先把 Gitea 归档拉回来重打包，
    剔除 .env / 凭据等敏感文件后再返回（不直接代理上游）。"""
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")

    # 鉴权:① blade-os 部署回拉归档(服务级)——凭共享 service token 走独立头
    # X-Service-Token(不能用 Authorization,否则会被 OAuth 校验当成非法 JWT 拒掉);
    # ② 否则仅 owner(对仓库有 admin 权限的真实登录用户)。
    # 服务级识别必须**先于**匿名 org allowlist:否则非 preset org / 用户态方案会被
    # allowlist 直接 404,blade-os 回拉不到归档、部署失败。
    svc_tok = settings.blade_os_service_token.strip()
    is_service = bool(svc_tok) and request.headers.get("x-service-token", "") == svc_tok
    if not is_service:
        _enforce_anonymous_org_allowlist(org, access)

    repo_name = to_gitea_solution_repo(solution_name)
    # 服务级请求时 access 为匿名 → access.token 已是 gitea admin token,可读任意(含私有/
    # 非 preset)仓,blade-os 才能拉到用户上传的方案归档。
    repo = await access.client.get_repo(org, repo_name, token=access.token)
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    if not is_service and not (access.gitea_username and repo.permissions and repo.permissions.admin):
        raise HTTPException(status_code=403, detail="仅方案 owner 可下载")
    ref = repo.default_branch or "main"

    archive_url = access.client.archive_url(org, repo_name, ref)
    client = httpx.AsyncClient(trust_env=False, timeout=settings.gitea_http_timeout)
    try:
        try:
            upstream = await client.get(
                archive_url, headers={"Authorization": f"token {access.token}"}
            )
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail="下载源不可达") from exc
        if upstream.status_code != 200:
            raise HTTPException(status_code=502, detail=f"下载源响应 {upstream.status_code}")
        raw = upstream.content
    finally:
        await client.aclose()

    import io
    import zipfile
    try:
        zin = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise HTTPException(status_code=502, detail="归档解析失败") from exc
    names = [n for n in zin.namelist() if not n.endswith("/")]
    tops = {n.split("/", 1)[0] for n in names if "/" in n}
    top = (next(iter(tops)) + "/") if len(tops) == 1 else ""
    out_buf = io.BytesIO()
    with zipfile.ZipFile(out_buf, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            if info.is_dir():
                continue
            name = info.filename
            rel = name[len(top):] if top and name.startswith(top) else name
            if not rel or gitea_service.is_sensitive_archive_path(rel):
                continue
            zout.writestr(info, zin.read(info))

    fname = f"{solution_name}.zip"
    return Response(
        content=out_buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


_LOGO_CONTENT_TYPES = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


@router.get("/{org}/{solution_name}/logo")
async def get_solution_logo(
    org: str, solution_name: str,
    access: SkillsAccess = Depends(get_skills_access),
):
    """出方案 logo 图(根 logo.* 或 logo/ 目录,见 schema §logo)。无 logo → 404。"""
    import yaml as _yaml

    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    _enforce_anonymous_org_allowlist(org, access)

    repo_name = to_gitea_solution_repo(solution_name)
    read_token = await _solution_read_token(access)
    repo = await access.client.get_repo(org, repo_name, token=read_token)
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    reader = SolutionReader(
        access.client, org, repo_name, ref=repo.default_branch or "main", token=read_token,
    )
    # solution.yaml 的显式 logo 字段 + tree 扫描挑代表
    raw: dict = {}
    yaml_text = await reader.get_text(SOLUTION_FILENAME)
    if yaml_text:
        try:
            loaded = _yaml.safe_load(yaml_text)
            raw = loaded if isinstance(loaded, dict) else {}
        except _yaml.YAMLError:
            raw = {}
    try:
        tree = await access.client.get_tree(
            org, repo_name, repo.default_branch or "main", token=read_token,
        )
    except GiteaError:
        raise HTTPException(status_code=502, detail="读取仓库失败")
    logo_path = pick_logo({e.get("path") for e in tree if e.get("path")}, raw)
    if not logo_path:
        raise HTTPException(status_code=404, detail="该方案未提供 logo")

    f = await reader.get_file(logo_path)
    if f is None or f.content is None:
        raise HTTPException(status_code=404, detail="logo 文件不存在")
    # 限大小:上传允许到 100MB,这里在 decode 前先按 base64 长度挡掉超大 logo(约 2MB 原图)。
    if len(f.content) > 2_800_000:
        raise HTTPException(status_code=413, detail="logo 文件过大")
    try:
        data = base64.b64decode(f.content)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=500, detail="logo 解码失败") from exc
    ext = "." + logo_path.lower().rsplit(".", 1)[-1]
    headers = {
        # 非 preset org / 私有仓 logo 走用户鉴权,标 private 不让中间层/CDN 公共缓存。
        "Cache-Control": (
            # 只有通用预置 org 的 logo 才是真正公开可缓存的；模板 org 不是
            "public, max-age=300"
            if org in gitea_service.preset_org_names(gitea_service.SKILL_REPO_PREFIX)
            else "private, max-age=60"
        ),
        "X-Content-Type-Options": "nosniff",
    }
    if ext == ".svg":
        # SVG 用户可控、可内嵌脚本;在 blade-hub 源上加严 CSP + sandbox 防 XSS。
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return Response(
        content=data,
        media_type=_LOGO_CONTENT_TYPES.get(ext, "application/octet-stream"),
        headers=headers,
    )


# ---------------------------------------------------------------------------
# 部署（上线/下线）—— 调 blade-os 统一服务上线接口
# ---------------------------------------------------------------------------


def _registry_base() -> str:
    """blade-os 回拉本服务归档的基址——内部投影的 hub(服务端互调,不走反代)。

    不再回退 ``request.base_url``:那是按请求推导地址,浏览器访问的 host 未必是
    blade-os 能回连的地址,推错了表现为部署静默拉不到归档。"""
    return service_url("hub")


def _blade_agent_base() -> str:
    """浏览器可达的 blade-agent 基址(界面+skill 假上线外链用)——公开投影。

    这个地址会写进 solution 的外链给用户点,必须查公开表,绝不能拿内部地址顶。"""
    return public_service_url("agent") or ""


def _open_solution_url(base: str, org: str, solution_name: str) -> str:
    """把 /open-solution?id=org/name 叠到 BA base 上,保留 base 自带的反代子路径/查询串
    (与前端 buildBaSkillEditUrl 同语义),避免裸字符串拼接污染——base 形如
    https://ba/agent?tenant=acme 时,直接 f-string 会拼成 .../agent?tenant=acme/open-solution
    这种坏链。"""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit(base)
    path = f"{parts.path.rstrip('/')}/open-solution"
    query = dict(parse_qsl(parts.query))
    query["id"] = f"{org}/{solution_name}"
    return urlunsplit((parts.scheme, parts.netloc, path, urlencode(query, safe="/"), ""))


async def _fanout_solution_desktop_icon(
    access: SkillsAccess, org: str, solution_name: str, *,
    action: str,  # "install" | "remove"
    title: str = "",
    service_url: str | None = None,
) -> None:
    """给**所有已安装(star)该方案**的用户在其 blade-os 桌面推/撤图标。

    桌面图标 = (用户已安装) ∧ (方案已上线)：上线时给所有安装者补图标，下线时撤。
    拿不到各安装者的 blade-oauth token，故走 service token 代指定用户（bos 支持 username 代理）。
    best-effort：枚举失败/单用户失败只记日志，不阻断上线/下线整体。
    """
    if not settings.blade_os_enabled():
        return
    repo_name = to_gitea_solution_repo(solution_name)
    # 枚举 stargazers（repo 为 public，管理员 PAT 可读）
    users: list[Any] = []
    page = 1
    while page <= _MAX_LIST_PAGES:
        try:
            batch = await access.client.list_stargazers(
                org, repo_name, token=access.token, page=page, limit=_LIST_PAGE_SIZE,
            )
        except GiteaError:
            logger.warning("枚举 stargazers 失败 %s/%s，跳过桌面 fan-out", org, solution_name)
            return
        users.extend(batch)
        if len(batch) < _LIST_PAGE_SIZE:
            break
        page += 1
    if page > _MAX_LIST_PAGES:
        logger.warning(
            "stargazers 超过分页上限 %d，%s/%s 尾部安装者可能漏推/漏撤图标",
            _MAX_LIST_PAGES, org, solution_name,
        )
    if not users:
        return

    logo = None
    if action == "install":
        try:
            repo = await access.client.get_repo(org, repo_name, token=access.token)
            if repo is not None:
                logo = await load_solution_logo(
                    access.client, org, repo_name,
                    ref=repo.default_branch or "main", token=access.token,
                )
        except GiteaError:
            pass

    udb = get_user_db()
    for u in users:
        gitea_login = getattr(u, "login", None)
        if not gitea_login:
            continue
        uid = udb.find_gitea_username_owner(gitea_login)  # gitea 用户名 → bh user_id
        if not uid:
            continue  # 该 gitea 用户未关联 bh 用户，跳过
        bh_user = udb.get_by_id(uid)
        if bh_user is None:
            continue
        # app_id 必须与 install 时一致（user_key=bh user_id），撤销才能命中
        app_id = blade_os.app_id_for(org, solution_name, user_key=uid)
        try:
            if action == "install":
                if not service_url:
                    continue
                await blade_os.install_app_for_target_user(
                    username=bh_user.username, app_id=app_id,
                    title=title or solution_name, external_url=service_url, logo=logo,
                )
            else:
                await blade_os.uninstall_app_for_target_user(
                    username=bh_user.username, app_id=app_id,
                )
        except blade_os.BladeOsError as exc:
            logger.warning(
                "桌面 fan-out %s 失败 user=%s %s/%s: %s",
                action, bh_user.username, org, solution_name, exc,
            )


@router.post(
    "/{org}/{solution_name}/deploy",
    response_model=SolutionDeploymentStatus,
    status_code=202,
)
async def deploy_solution(
    org: str, solution_name: str, request: Request,
    background: BackgroundTasks,
    access: SkillsAccess = Depends(require_skills_write),
):
    """上线:校验 deploy/meta.install_required=true → 调 blade-os 部署。

    权限:custom(自带前端/服务,占平台资源)仅平台管理员;embedded(界面+skill,
    假上线无容器)放行方案属主——见 sol_type 算出后的判权。

    blade-os 据 solution_id + registry_base 回拉本服务归档、起 compose、探活。
    立即 202 返回当前管理态,前端轮询 GET .../deployment 看流转。
    """
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    if not settings.blade_os_enabled():
        raise HTTPException(status_code=503, detail="部署能力未配置(blade-os)")

    decision = await bo_authz.platform_decision(access, fresh=True)
    platform_admin = access.is_admin if decision is None else decision
    read_token = (_admin_token() if decision else "") or access.token
    repo_name = to_gitea_solution_repo(solution_name)
    repo = await access.client.get_repo(org, repo_name, token=read_token)
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    reader = SolutionReader(
        access.client, org, repo_name, ref=repo.default_branch or "main", token=read_token,
    )
    # 上线前要求有效 manifest:无 solution.yaml / 非 mapping 的仓不是合法方案,直接拒,
    # 不能落到 normalize_solution_type 的 embedded 默认分支而被当界面+skill 假上线。
    raw = yaml.safe_load(await reader.get_text(SOLUTION_FILENAME) or "")
    if not isinstance(raw, dict) or not raw:
        raise HTTPException(
            status_code=400,
            detail=f"{org}/{solution_name} 缺少有效 solution.yaml,无法上线",
        )
    meta = await parse_deploy_meta(reader)
    sol_type = normalize_solution_type(
        raw, install_required=bool(meta and meta.install_required)
    )
    # 没有平台权限时，仅 embedded 方案的属主可以使用个人 PAT 上线。
    if not platform_admin:
        if sol_type == "custom":
            raise HTTPException(
                status_code=403, detail="custom(自定义)方案上线需平台管理员权限"
            )
        if not (repo.permissions and repo.permissions.admin):
            raise HTTPException(
                status_code=403, detail="上线仅限方案属主或平台管理员"
            )
        # embedded 假上线不得顶替已存在的 custom 托管行:防止属主把 running 的 custom
        # manifest 改成 embedded 后重新上线,在旧行旁登记 external 行、绕过 admin-only
        # 生命周期(与 teardown 同口径,按托管行 kind 判,Codex PR #199 P1)。
        try:
            existing = await blade_os.find_deployment(org, solution_name)
        except blade_os.BladeOsError as exc:
            raise HTTPException(status_code=502, detail=f"上线调用失败: {exc}") from exc
        if existing is not None and existing.get("kind") != "external":
            raise HTTPException(
                status_code=409,
                detail="该方案已有 custom 托管记录,请先由平台管理员下线",
            )
    title = (repo.description or "").strip() or solution_name

    # 「整体类型」决定能否/如何上线 + 链接怎么渲染:
    #   custom(自定义,自带前端/服务)→ 必须有 deploy/(compose)才能真部署上线;
    #   embedded(内嵌,复用平台页面)  → 假上线,链接指向 blade-agent 对话页。
    if sol_type == "custom" and not (meta and meta.install_required):
        raise HTTPException(
            status_code=400,
            detail="custom(自定义)方案需在 deploy/meta.yaml 配置 install_required: true"
            "(自带前端/服务)才能上线",
        )
    deploy_link: str | None = None
    try:
        if sol_type == "custom":
            # 服务型:compose 上线,blade-os 回拉归档起容器,链接 = service_url。
            row = await blade_os.deploy(
                org, solution_name, registry_base=_registry_base(), title=title,
            )
            # custom 异步部署：起来后由 status.service_url 决定是否推图标（见下方 fan-out）。
        else:
            # 内嵌(界面+skill):假上线——登记指向 blade-agent 对话页的外链,立即 running。
            agent_base = _blade_agent_base()
            if not agent_base:
                raise HTTPException(
                    status_code=503,
                    detail="未配置 blade-agent 的公开地址(endpoints.json 的 services.agent)",
                )
            # /open-solution?id=<org>/<name>:blade-agent 深链。带上 org/name 让 blade-agent
            # 本地没有该 solution 时,凭 X-Service-Token 从本服务下载并热加载注册后再进对话页
            # (见 OpenSolutionRoute + ensure-from-registry)。builtin/已注册的则直接进。
            agent_url = _open_solution_url(agent_base, org, solution_name)
            row = await blade_os.deploy_external(
                org, solution_name, external_url=agent_url, title=title,
            )
            deploy_link = agent_url
    except blade_os.BladeOsNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ServiceNotConfigured as exc:
        # 本服务的内部地址没配 → blade-os 回拉不到归档。明确失败，不猜地址。
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except blade_os.BladeOsError as exc:
        logger.exception("调 blade-os 上线失败 %s/%s", org, solution_name)
        raise HTTPException(status_code=502, detail=f"上线调用失败: {exc}") from exc

    status = _deployment_status_from_row(row)
    # 上线成功 → 给所有已安装该方案的用户补桌面图标（fan-out）。
    #   embedded：deploy_external 立即 running、链接=agent 深链，直接推。
    #   custom：仅当 status 真的 running 时才推（与 me.py 安装流一致：running + service_url）。
    #           deploying/probing/error 阶段即使已带 service_url 也不推，避免图标点开的是
    #           未就绪/失败的服务（Codex #194）。custom 异步「起来之后」补图标暂无 hook，属已知限制。
    if sol_type == "custom":
        icon_url = status.service_url if status.status == "running" else None
    else:
        icon_url = deploy_link
    if icon_url:
        # 后台跑 fan-out：deploy 立即 202 返回，不被「给 N 个安装者逐个写桌面」拖住
        # （单个 blade-os 慢/超时不该让上线看似失败）——best-effort（Codex #194）。
        background.add_task(
            _fanout_solution_desktop_icon,
            access, org, solution_name, action="install", title=title, service_url=icon_url,
        )
    return status


@router.get(
    "/{org}/{solution_name}/deployment",
    response_model=SolutionDeploymentStatus,
)
async def get_solution_deployment(
    org: str, solution_name: str,
    access: SkillsAccess = Depends(get_skills_access),
):
    """查实时部署状态(轮询用)。未配置 blade-os 或未部署过 → draft。"""
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    _enforce_anonymous_org_allowlist(org, access)
    # 校验调用方确实能读该仓——否则按名猜测就能拿到他人/私有方案的部署态与 service_url
    # (detail/files/download 同样先 get_repo)。
    repo = await access.client.get_repo(
        org, to_gitea_solution_repo(solution_name), token=await _solution_read_token(access)
    )
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    if not settings.blade_os_enabled():
        return SolutionDeploymentStatus(status="draft")
    try:
        row = await blade_os.find_deployment(org, solution_name)
    except blade_os.BladeOsError as exc:
        raise HTTPException(status_code=502, detail=f"查询部署状态失败: {exc}") from exc
    return _deployment_status_from_row(row)


@router.delete("/{org}/{solution_name}/deployment", status_code=202)
async def teardown_solution_deployment(
    org: str, solution_name: str,
    background: BackgroundTasks,
    access: SkillsAccess = Depends(require_skills_write),
):
    """下线/拆除:在 blade-os 上拆掉该方案的托管服务。

    权限与上线对称:custom 仅平台管理员;embedded 放行方案属主。判类型用托管行
    的 kind(部署时固化)而非重读 manifest——属主可把 running 的 custom 方案的
    solution.yaml 改成 embedded 来绕过 admin-only 下线(Codex PR #199 P1)。
    """
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    if not settings.blade_os_enabled():
        raise HTTPException(status_code=503, detail="部署能力未配置(blade-os)")
    try:
        row = await blade_os.find_deployment(org, solution_name)
    except blade_os.BladeOsError as exc:
        logger.exception("调 blade-os 下线失败 %s/%s", org, solution_name)
        raise HTTPException(status_code=502, detail=f"下线调用失败: {exc}") from exc
    if not await bo_authz.is_platform_admin(access, fresh=True):
        # kind=external 才是 embedded 假上线;deployment/缺失 一律按 custom fail-closed。
        if row is not None and row.get("kind") != "external":
            raise HTTPException(
                status_code=403, detail="custom(自定义)方案下线需平台管理员权限"
            )
        repo = await access.client.get_repo(
            org, to_gitea_solution_repo(solution_name), token=access.token
        )
        if repo is None:
            raise HTTPException(
                status_code=404, detail=f"Solution not found: {org}/{solution_name}"
            )
        if not (repo.permissions and repo.permissions.admin):
            raise HTTPException(
                status_code=403, detail="下线仅限方案属主或平台管理员"
            )
    try:
        if row and row.get("id"):
            await blade_os.teardown(row["id"])
    except blade_os.BladeOsError as exc:
        logger.exception("调 blade-os 下线失败 %s/%s", org, solution_name)
        raise HTTPException(status_code=502, detail=f"下线调用失败: {exc}") from exc

    # 下线成功 → 后台撤掉所有已安装用户桌面上的该方案图标（图标 = 已安装 ∧ 已上线）。
    # 后台跑：立即 202 返回，不被逐个撤图标拖住（Codex #194）。stargazer 记录在 gitea
    # repo 上（下线只拆 blade-os 服务、repo 还在），故 fan-out 时仍可枚举。
    background.add_task(
        _fanout_solution_desktop_icon, access, org, solution_name, action="remove",
    )
    return Response(status_code=202)


# ---------------------------------------------------------------------------
# zip 解包 / 元数据辅助
# ---------------------------------------------------------------------------

SOLUTION_FILENAME = "solution.yaml"


class _UnpackError(ValueError):
    pass


def _unpack_solution_zip(data: bytes) -> dict[str, bytes]:
    """与 skill 的 unpack_skill_zip 同款，只是上限放宽到 _MAX_UPLOAD_FILES/_MAX_UPLOAD_BYTES。
    返回 {相对路径: 内容}，剥单顶层目录、拒 ..、跳常见 noise。"""
    import io
    import zipfile

    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise _UnpackError("不是合法的 zip 文件") from exc

    ignore = {".git", "__pycache__", "node_modules", ".venv", ".DS_Store"}
    names = [n for n in zf.namelist() if not n.endswith("/")]
    # 单顶层目录剥离
    tops = {n.split("/", 1)[0] for n in names if "/" in n}
    no_slash = any("/" not in n for n in names)
    top = (next(iter(tops)) + "/") if (len(tops) == 1 and not no_slash) else ""

    out: dict[str, bytes] = {}
    total = 0
    for info in zf.infolist():
        if info.is_dir():
            continue
        name = info.filename
        rel = name[len(top):] if top and name.startswith(top) else name
        rel = rel.lstrip("/")
        if not rel:
            continue
        parts = rel.split("/")
        if any(p in ("", ".", "..") for p in parts):
            raise _UnpackError(f"非法路径: {name}")
        if any(p in ignore for p in parts):
            continue
        if info.file_size > _MAX_UPLOAD_BYTES:
            raise _UnpackError(f"文件过大: {rel}")
        total += info.file_size
        if total > _MAX_UPLOAD_BYTES:
            raise _UnpackError("解压总大小超限")
        if len(out) >= _MAX_UPLOAD_FILES:
            raise _UnpackError(f"文件数超过 {_MAX_UPLOAD_FILES}")
        out[rel] = zf.read(info)
    if not out:
        raise _UnpackError("zip 为空")
    return out


def _repo_description_from_yaml(yaml_bytes: bytes) -> str:
    """从 solution.yaml 抽 name 作为 repo.description（中文展示名约定的首行）。
    parser 会再读完整 yaml，repo.description 这一份只是给 Gitea 仓库列表上展示。"""
    import yaml as _yaml

    try:
        data = _yaml.safe_load(yaml_bytes.decode("utf-8", errors="replace"))
    except Exception:
        return ""
    if isinstance(data, dict):
        name = data.get("name")
        if name:
            return str(name).strip()
    return ""

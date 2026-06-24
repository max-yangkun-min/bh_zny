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
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse

from ...config import settings
from ...gitea import service as gitea_service
from ...gitea.errors import GiteaError, GiteaNotFound
from ...models import FileContentResponse, FileEntry, FileListResponse
from ...routers.skills import SkillsAccess, get_skills_access, require_skills_write
from .. import (
    SOLUTION_REPO_PREFIX,
    from_gitea_solution_repo,
    is_solution_repo,
    to_gitea_solution_repo,
)
from ..models import (
    SolutionDetail,
    SolutionListResponse,
    SolutionRoleInfo,
    SolutionSummary,
    SolutionUploadResponse,
)
from ..parser import SolutionReader, parse_solution, parse_summary_only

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


def _info_to_summary(info, *, org: str, org_display_name: str | None = None) -> SolutionSummary:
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
    )


def _info_to_detail(info, *, org: str, org_display_name: str | None = None) -> SolutionDetail:
    return SolutionDetail(
        id=info.id,
        name=info.name,
        description=info.description,
        org=org,
        org_display_name=org_display_name,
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
    )


async def _fetch_solution_repos(
    access: SkillsAccess, *, org: str | None = None
) -> list[Any]:
    """翻页拉 repo 并过滤出带 solution-- 前缀的——非登录用户限制到 preset org。"""
    repos: list[Any] = []
    page = 1
    if org is None:
        # 不分 org 的"全部"视图：preset org + 用户自己看得到的（个人 + 加入的 org）。
        # 不带 preset 的话登录用户看不到种子的 solutions，反而比匿名状态少东西
        # （Codex P2 反馈）。
        for preset in gitea_service.preset_org_names():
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
    else:
        while page <= _MAX_LIST_PAGES:
            batch = await access.client.list_repos_in_org(
                org, token=access.token, page=page, limit=_LIST_PAGE_SIZE,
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
    if access.is_authenticated:
        return
    if gitea_service.is_preset_org(org):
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
    preset = list(gitea_service.preset_org_names())
    display_by_slug: dict[str, str] = {}
    user_orgs_names: list[str] = []
    if access.is_authenticated:
        try:
            my_orgs = await access.client.list_my_orgs(token=access.token)
            user_orgs_names = [o.username for o in my_orgs if o.username not in preset]
            for o in my_orgs:
                if o.full_name:
                    display_by_slug[o.username] = o.full_name
        except GiteaError:
            logger.exception("list_my_orgs 失败 user=%s", access.user.id if access.user else "?")
    for p in preset:
        try:
            info = await access.client.get_org(p, token=access.token)
            if info and info.full_name:
                display_by_slug[p] = info.full_name
        except GiteaError:
            pass
    orgs = preset + user_orgs_names
    if access.gitea_username and access.gitea_username not in orgs:
        orgs.append(access.gitea_username)
    options = [
        {
            "id": o,
            "display_name": "我的" if o == access.gitea_username else display_by_slug.get(o, o),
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

    repos = await _fetch_solution_repos(access, org=org)
    total = len(repos)
    page_repos = repos[offset : offset + limit]
    summaries: list[SolutionSummary] = []
    for repo in page_repos:
        sol_name = from_gitea_solution_repo(repo.name) or repo.name
        owner = repo.owner_login
        reader = SolutionReader(
            access.client, owner, repo.name, ref=repo.default_branch or "main",
            token=access.token,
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
        summaries.append(_info_to_summary(info, org=owner, org_display_name=org_display))
    return SolutionListResponse(solutions=summaries, total=total, offset=offset, limit=limit)


@router.get("/{org}/{solution_name}", response_model=SolutionDetail)
async def get_solution(
    org: str, solution_name: str,
    access: SkillsAccess = Depends(get_skills_access),
):
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    _enforce_anonymous_org_allowlist(org, access)

    repo_name = to_gitea_solution_repo(solution_name)
    repo = await access.client.get_repo(org, repo_name, token=access.token)
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")

    reader = SolutionReader(
        access.client, org, repo_name, ref=repo.default_branch or "main",
        token=access.token,
    )
    info = await parse_solution(reader, org=org, solution_id=solution_name)
    if info is None:
        raise HTTPException(status_code=404, detail="solution.yaml 不存在或非法")
    org_display = gitea_service._org_display(
        org, access.gitea_username, repo.owner_display_name
    )
    return _info_to_detail(info, org=org, org_display_name=org_display)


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

    # 解 zip → 校验内容（含 solution.yaml）
    try:
        files = _unpack_solution_zip(zip_bytes)
    except _UnpackError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if SOLUTION_FILENAME not in files:
        raise HTTPException(status_code=400, detail="zip 里缺 solution.yaml")

    in_org = org != access.gitea_username
    if in_org:
        if gitea_service.is_preset_org(org):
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
    try:
        await access.client.delete_repo(org, repo_name, token=access.token)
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
    repo = await access.client.get_repo(org, repo_name, token=access.token)
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    try:
        tree = await access.client.get_tree(
            org, repo_name, repo.default_branch or "main", token=access.token,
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
    repo = await access.client.get_repo(org, repo_name, token=access.token)
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
    f = await access.client.get_file(
        org, repo_name, file_path, ref=repo.default_branch, token=access.token,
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
    org: str, solution_name: str,
    access: SkillsAccess = Depends(get_skills_access),
):
    """下载 solution 归档（zip）。和 skill 同款——先把 Gitea 归档拉回来重打包，
    剔除 .env / 凭据等敏感文件后再返回（不直接代理上游）。"""
    _validate_path_component(org, "org")
    _validate_path_component(solution_name, "solution_name")
    _enforce_anonymous_org_allowlist(org, access)

    repo_name = to_gitea_solution_repo(solution_name)
    repo = await access.client.get_repo(org, repo_name, token=access.token)
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Solution not found: {org}/{solution_name}")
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

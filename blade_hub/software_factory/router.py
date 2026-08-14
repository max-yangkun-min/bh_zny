"""软件工厂模板路由。

对外 id 是 `<owner>/<slug>`，与 skill 同形。可见性由 ../gitea/access.py 提供：登录
用户带自己的 PAT（Gitea 真实判权），匿名带 admin token 但只放行模板的 preset org。

没有分享端点——「给别人用」走组织（上传时选归属）。见包 docstring。
"""

from __future__ import annotations

import logging
import re
from urllib.parse import quote

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from fastapi.responses import StreamingResponse

from ..config import settings
from ..gitea import service as gitea_service
from ..gitea import transfer
from ..gitea.access import (
    SkillsAccess,
    fetch_repos_for_listing,
    get_skills_access,
    require_skills_write,
    rollback_repo,
    sync_files_to_branch,
)
from ..gitea.errors import GiteaError, GiteaNotFound
from ..models import FileContentResponse, FileListResponse, UploadResponse
from . import TEMPLATE_REPO_PREFIX, is_template_repo, to_repo_name
from . import reader
from .manifest import ManifestError, TemplateDetail, TemplateListResponse, parse_upload

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/software-factory", tags=["software-factory"])

# owner / slug 合法性：跟 Gitea 一致（字母数字 . _ -）
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][\w.-]*$")

# 模板要带演示素材（封面/截图/视频），比 skill 的 50MB 宽。
# ponytail: 100MB 是拍的天花板——内容是一次性 base64 塞进单个 JSON POST 给 gitea 的
# （sync_files_to_branch → batch_contents），再往上多半是超时或 OOM 而不是成功。
# 真要更大就得把 batch_contents 按累计字节切片、分多次 commit。
MAX_UPLOAD_BYTES = 100 * 1024 * 1024

_warned_legacy_org = False


def _preset_orgs() -> list[str]:
    """模板的预置 org。

    presets.yaml 里声明 ``repo_prefix: template--`` 的那些。一个都没声明时回退到
    `settings.software_factory_org`——这个改动之前模板固定住在那个 org 里，若运维
    升级时没同步改配置，存量目录会对匿名与非成员**静默消失**（列表空、详情 404、
    日志无线索）。**兜底必须读配置值而不是写死默认名**，否则自定义过该配置的环境
    照样全丢。运维显式声明后兜底自动失效。
    """
    global _warned_legacy_org
    orgs = gitea_service.preset_org_names(TEMPLATE_REPO_PREFIX)
    if orgs:
        return orgs
    legacy = (settings.software_factory_org or "").strip()
    if not legacy:
        return []
    if not _warned_legacy_org:
        _warned_legacy_org = True
        logger.warning(
            "presets.yaml 未声明任何 repo_prefix: %s 的 org，暂回退到 %r。"
            "请在 presets.yaml 里显式声明模板 org。",
            TEMPLATE_REPO_PREFIX, legacy,
        )
    return [legacy]


def _check_ref(owner: str, slug: str, access: SkillsAccess) -> None:
    """校验 owner/slug 形状，并对匿名请求做 preset org 白名单。

    匿名走的是 admin token——不加这层，未登录的人就能靠猜 owner/slug 读到别人个人
    空间下的模板。白名单必须与列表用同一份 org 集合，否则会出现「列表里有、点进去
    404」。
    """
    if not _SAFE_NAME_RE.match(owner or ""):
        raise HTTPException(status_code=400, detail="Invalid owner")
    if not _SAFE_NAME_RE.match(slug or ""):
        raise HTTPException(status_code=400, detail="Invalid template slug")
    # slug 是对外名，不该带前缀；否则 to_repo_name 会 alias 到别的仓库
    if slug.startswith(TEMPLATE_REPO_PREFIX):
        raise HTTPException(
            status_code=400, detail=f"slug must not start with {TEMPLATE_REPO_PREFIX}"
        )
    if not access.is_authenticated and owner not in _preset_orgs():
        raise HTTPException(status_code=404, detail=f"Template not found: {owner}/{slug}")


# ---------------------------------------------------------------------------
# 读
# ---------------------------------------------------------------------------


@router.get("", response_model=TemplateListResponse)
async def list_templates(
    response: Response,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    access: SkillsAccess = Depends(get_skills_access),
):
    """当前身份可见的模板：预置精选 + 自己的 + 所在组织的。

    这三项正好是 Gitea 用调用者 PAT 直接能回答的，BH 不往结果里注入任何东西。
    """
    if access.is_authenticated:
        response.headers["Cache-Control"] = "private, no-store"

    visible = await fetch_repos_for_listing(access, org=None, preset_orgs=_preset_orgs())
    items = await reader.summaries(access, [r for r in visible if is_template_repo(r.name)])
    return TemplateListResponse(
        templates=items[offset : offset + limit], total=len(items), offset=offset, limit=limit
    )


@router.get("/{owner}/{slug}", response_model=TemplateDetail)
async def get_template(owner: str, slug: str, access: SkillsAccess = Depends(get_skills_access)):
    _check_ref(owner, slug, access)
    detail = await reader.detail(access, owner, slug)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Template not found: {owner}/{slug}")
    return detail


@router.get("/{owner}/{slug}/files", response_model=FileListResponse)
async def list_template_files(
    owner: str, slug: str, access: SkillsAccess = Depends(get_skills_access)
):
    _check_ref(owner, slug, access)
    res = await reader.list_files(access, owner, slug)
    if res is None:
        raise HTTPException(status_code=404, detail=f"Template not found: {owner}/{slug}")
    return res


@router.get("/{owner}/{slug}/files/{file_path:path}", response_model=FileContentResponse)
async def get_template_file(
    owner: str, slug: str, file_path: str, access: SkillsAccess = Depends(get_skills_access)
):
    _check_ref(owner, slug, access)
    safe = reader.safe_rel_path(file_path)
    if safe is None:
        raise HTTPException(status_code=404, detail="File not found")
    if gitea_service.is_binary_path(safe):
        raise HTTPException(status_code=400, detail="Binary file cannot be displayed")
    repo = await reader._repo(access, owner, slug)
    if repo is None:
        raise HTTPException(status_code=404, detail="File not found")
    try:
        raw = await reader.read_file_bounded(
            access, owner, repo.name, repo.default_branch or "main", safe,
            max_bytes=settings.max_file_read_bytes,
        )
    except GiteaError:
        raise HTTPException(status_code=404, detail="File not found")
    if raw is None:
        # 不存在与超限都落在这里。超限时给 413 更准，但那需要先知道大小——而
        # 「先知道大小」正是要避免的那次全量读。宁可信息少一点。
        raise HTTPException(status_code=404, detail="File not found or too large")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="File is not valid UTF-8 text")
    return FileContentResponse(path=safe, content=text, language=gitea_service.file_language(safe))


@router.get("/{owner}/{slug}/media/{media_path:path}")
async def get_template_media(
    owner: str,
    slug: str,
    media_path: str,
    range_header: str | None = Header(None, alias="Range"),
    access: SkillsAccess = Depends(get_skills_access),
):
    """流式透传素材，带 Range（视频可拖动）。

    模板内容用户可控且能绕过上传上限直接 git push，所以必须流式——把整个响应体读进
    内存再吐出去，几个并发的大视频就能吃干一个 worker。
    """
    _check_ref(owner, slug, access)
    url = await reader.media_url(access, owner, slug, media_path)
    if url is None:
        raise HTTPException(status_code=404, detail="Media not found")
    try:
        upstream = await transfer.open_stream(
            url,
            token=access.token,
            max_bytes=reader.MAX_MEDIA_BYTES,
            extra_headers={"Range": range_header} if range_header else None,
        )
    except transfer.UpstreamUnavailable:
        raise HTTPException(status_code=502, detail="Media fetch failed")
    if upstream.status not in (200, 206):
        await upstream.close()
        raise HTTPException(status_code=404, detail="Media not found")

    passthru = {"X-Content-Type-Options": "nosniff"}
    for k in ("content-range", "accept-ranges", "content-length"):
        if k in upstream.headers:
            passthru[k] = upstream.headers[k]
    return StreamingResponse(
        upstream.body(),
        status_code=upstream.status,
        media_type=upstream.headers.get("content-type"),
        headers=passthru,
    )


@router.get("/{owner}/{slug}/download")
async def download_template(
    owner: str, slug: str, access: SkillsAccess = Depends(get_skills_access)
):
    _check_ref(owner, slug, access)
    blob = await reader.archive(access, owner, slug)
    if blob is None:
        raise HTTPException(status_code=404, detail=f"Template not found: {owner}/{slug}")
    return Response(
        content=blob,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(slug + '.zip')}"},
    )


# ---------------------------------------------------------------------------
# 写
# ---------------------------------------------------------------------------


def _slug_for(manifest: dict) -> str:
    """manifest → gitea 合法 slug。显式 id 是 ascii slug 就用它，否则 title 转拼音。"""
    explicit = str(manifest.get("id") or "").strip()
    if _SAFE_NAME_RE.match(explicit) and not explicit.startswith(TEMPLATE_REPO_PREFIX):
        return explicit
    return gitea_service.pinyin_slug(str(manifest["title"]))


@router.post("", response_model=UploadResponse, status_code=201)
async def create_template(
    org: str = Form("", description="归属 org slug；空=个人空间"),
    file: UploadFile = File(..., description="模板 zip，根目录须有 manifest.json"),
    access: SkillsAccess = Depends(require_skills_write),
):
    """新建模板 = 建 repo + 首次上传内容。

    归属：org 空 / 等于个人 namespace → 个人空间；给了 org → 建在该 org（用户须有
    建仓权限，否则 Gitea 403）。预置 org 不让普通用户往里建。
    """
    assert access.gitea_username is not None
    # 只读到「上限 + 1」字节：`await file.read()` 会把整个上传体一次性 materialize
    # 进内存，之后再判大小就晚了——几个超大请求就能吃干一个 worker。多读的那 1 字节
    # 用来区分「正好等于上限」和「超了」。
    zip_bytes = await file.read(MAX_UPLOAD_BYTES + 1)
    limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
    if len(zip_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail=f"上传文件过大（上限 {limit_mb}MB）")

    # 内容全部校验通过才建仓——否则会在用户空间里留下一个既列不出也打不开、还占着
    # slug 的僵尸仓库，而用户拿到的是 201。
    try:
        files = gitea_service.unpack_skill_zip(zip_bytes, max_bytes=MAX_UPLOAD_BYTES)
    except gitea_service.UploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    try:
        manifest = parse_upload(files)
    except ManifestError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    slug = _slug_for(manifest)
    repo_name = to_repo_name(slug)
    target_org = org.strip()
    in_org = bool(target_org) and target_org != access.gitea_username
    if in_org:
        if not _SAFE_NAME_RE.match(target_org):
            raise HTTPException(status_code=400, detail="Invalid org")
        # 兜底 org 也要算进来：它对匿名可见（走 admin token），而 v2 不再在启动期
        # 建它——不挡的话，谁都能先通过 /api/orgs 抢注这个名字、往里传私有模板，
        # 内容就会以「官方预置」的身份出现在所有未登录访客面前。
        if gitea_service.is_preset_org(target_org) or target_org in _preset_orgs():
            raise HTTPException(status_code=403, detail="不能在预置组织下新建模板")
    owner = target_org if in_org else access.gitea_username

    title = str(manifest["title"]).strip()
    blurb = " ".join(str(manifest.get("summary") or "").split())
    description = f"{title}\n{blurb}" if blurb else title

    # private=True 是必须的：client 的默认是 False，建成公开仓库的话任何登录用户猜到
    # owner/slug 就能读（_check_ref 只挡匿名），组织可见性形同虚设。私有之后才真由
    # Gitea 判：本人 / org 成员。
    try:
        if in_org:
            await access.client.create_repo_in_org(
                target_org, repo_name, token=access.token,
                description=description, private=True, auto_init=True,
            )
        else:
            await access.client.create_user_repo(
                repo_name, token=access.token,
                description=description, private=True, auto_init=True,
            )
    except GiteaError as exc:
        if exc.status_code in (409, 422):
            raise HTTPException(status_code=409, detail=f"该空间已有同名模板：{slug}")
        if exc.status_code == 403:
            raise HTTPException(status_code=403, detail="无权在该组织下新建模板")
        if exc.status_code == 404:
            raise HTTPException(status_code=404, detail=f"组织不存在: {target_org}")
        logger.exception("建模板仓库失败 %s/%s", owner, repo_name)
        raise HTTPException(status_code=500, detail="后端调用失败")

    try:
        await sync_files_to_branch(
            access, owner=owner, repo_name=repo_name, files=files,
            branch="main", message="publish template content",
        )
    except Exception:
        # 首次上传失败 → 删掉刚建的仓库，否则 slug 被占且用户无法从 bh 清理
        await rollback_repo(access, owner, repo_name)
        raise
    reader.reset_caches()
    return UploadResponse(id=f"{owner}/{slug}", version="main", message="created")


@router.delete("/{owner}/{slug}", status_code=204)
async def delete_template(
    owner: str, slug: str, access: SkillsAccess = Depends(require_skills_write)
):
    """删除模板仓库。权限交给 Gitea 判（非 owner/admin → 403）。"""
    _check_ref(owner, slug, access)
    try:
        await access.client.delete_repo(owner, to_repo_name(slug), token=access.token)
    except GiteaNotFound:
        raise HTTPException(status_code=404, detail=f"Template not found: {owner}/{slug}")
    except GiteaError as exc:
        if exc.status_code == 403:
            raise HTTPException(status_code=403, detail="无权删除该模板")
        logger.exception("删除模板失败 %s/%s", owner, slug)
        raise HTTPException(status_code=500, detail="后端调用失败")
    reader.reset_caches()
    logger.info("Deleted template %s/%s by %s", owner, slug, access.user.id if access.user else "?")

"""软件工厂模板路由。

对外 id 是 `<owner>/<slug>`，与 skill 同形。可见性由 ../gitea/access.py 提供：登录
用户带自己的 PAT（Gitea 真实判权），匿名带 admin token 但只放行模板的 preset org。

没有分享端点——「给别人用」走组织（上传时选归属）。见包 docstring。
"""

from __future__ import annotations

import asyncio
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
from ..gitea.models import GiteaRepo
from ..models import FileContentResponse, FileListResponse, UploadResponse
from ..reserved_orgs import is_reserved_org
from . import (
    TEMPLATE_REPO_PREFIX,
    is_template_repo,
    is_valid_slug,
    preset_orgs as _preset_orgs,
    to_repo_name,
)
from . import reader
from .manifest import ManifestError, TemplateDetail, TemplateListResponse, parse_upload

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/software-factory", tags=["software-factory"])

# owner 合法性：跟 Gitea 的 AlphaDashDot 一致（ASCII 字母数字 . _ -）。
# re.ASCII 不能省——默认 `\w` 认 Unicode，会放过 `a模板` 这种 Gitea 建不出来的名字。
# slug 用包级的 is_valid_slug()（同一套规则，列表准入也用它）。
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][\w.-]*$", re.ASCII)

# 模板要带演示素材（封面/截图/视频），比 skill 的 50MB 宽。
#
# ⚠️ 这个数是**产品定的，不是实现能轻松兑现的**。内容一次性 base64 塞进单个 JSON
# POST 给 gitea（sync_files_to_branch → batch_contents），一次满额上传的内存峰值
# 大致是：
#
#     解压后的 files dict   ≤100MB
#     build_sync_operations 生成的 base64   ~133MB
#     httpx 序列化请求体      ~133MB
#     ------------------------------------------
#     合计                   350MB+（原始 zip 已在解包后 del 掉）
#
# 也就是说：**小内存 worker 上一次满额上传就可能 OOM，并发几个更容易触发。**
# 已知并接受——模板上传是低频操作，且当前部署是单机。真撞上了，升级路径是把
# batch_contents 按累计字节切片、分多次 commit（代价：一次上传变多个 commit、
# 不再原子），见 issue #234。不要靠「把这个数调大」来解决问题。
MAX_UPLOAD_BYTES = 100 * 1024 * 1024

def _no_store(access: SkillsAccess) -> dict[str, str]:
    """登录态读到的可能是私有模板——必须挡住共享代理/CDN 把它缓存给下一个访客。

    匿名请求只可能读到预置 org 下的公开内容，可以照常缓存。
    """
    return {"Cache-Control": "private, no-store"} if access.is_authenticated else {}


def _check_ref(owner: str, slug: str, access: SkillsAccess) -> None:
    """校验 owner/slug 形状，并对匿名请求做 preset org 白名单。

    匿名走的是 admin token——不加这层，未登录的人就能靠猜 owner/slug 读到别人个人
    空间下的模板。白名单必须与列表用同一份 org 集合，否则会出现「列表里有、点进去
    404」。
    """
    if not _SAFE_NAME_RE.match(owner or ""):
        raise HTTPException(status_code=400, detail="Invalid owner")
    if not is_valid_slug(slug or ""):
        raise HTTPException(status_code=400, detail="Invalid template slug")
    # slug 是对外名，不该带前缀；否则 to_repo_name 会 alias 到别的仓库
    if slug.startswith(TEMPLATE_REPO_PREFIX):
        raise HTTPException(
            status_code=400, detail=f"slug must not start with {TEMPLATE_REPO_PREFIX}"
        )
    # 与 is_reserved_org 一样按 casefold 比：Gitea 解析 org 名不区分大小写。
    folded = owner.casefold()
    if not access.is_authenticated and not any(
        p.casefold() == folded for p in _preset_orgs()
    ):
        raise HTTPException(status_code=404, detail=f"Template not found: {owner}/{slug}")


# ---------------------------------------------------------------------------
# 读
# ---------------------------------------------------------------------------


def _page(
    repos: list[GiteaRepo], *, offset: int, limit: int, presets: set[str]
) -> tuple[list[GiteaRepo], int]:
    """筛出模板仓库并切出本页——**必须在读取内容之前**。

    每个模板的摘要都要回源读一次 manifest 再读一次文件树。先全量读、再对结果切片的话，
    `limit=1` 也会把当前身份可见的仓库全读一遍（仓库列表本身允许到 2000 个），而
    manifest 缓存只有 64 条，下一次请求还得从头再来一遍。

    代价：真正的排序键（manifest 里的 `order`）在读之前不可知，只能按仓库属性排。预置
    组织整体排在前面，保证精选模板落在第一页；页内仍按 `order` 排（见 reader.summaries）。
    """
    candidates = [r for r in repos if is_template_repo(r.name)]
    candidates.sort(
        key=lambda r: (
            r.owner_login.casefold() not in presets,
            r.owner_login.casefold(),
            r.name.casefold(),
        )
    )
    return candidates[offset : offset + limit], len(candidates)


@router.get("", response_model=TemplateListResponse)
async def list_templates(
    response: Response,
    offset: int = Query(0, ge=0),
    # 上限不是分页习惯问题：limit 直接决定本次请求要回源读多少个仓库。
    limit: int = Query(100, ge=1, le=200),
    access: SkillsAccess = Depends(get_skills_access),
):
    """当前身份可见的模板：预置精选 + 自己的 + 所在组织的。

    这三项正好是 Gitea 用调用者 PAT 直接能回答的，BH 不往结果里注入任何东西。
    """
    response.headers.update(_no_store(access))

    presets = _preset_orgs()
    visible = await fetch_repos_for_listing(access, org=None, preset_orgs=presets)
    page, total = _page(
        visible, offset=offset, limit=limit, presets={p.casefold() for p in presets}
    )
    # total 数的是候选仓库，不是最终能展示的条数——manifest 缺失/不合格的会在读取时被
    # 静默跳过，所以某一页返回的条数可能少于 limit。这是先分页换来的：要精确到"能展示
    # 的条数"就得把所有仓库都读一遍，正是上面要避免的事。
    return TemplateListResponse(
        templates=await reader.summaries(access, page), total=total, offset=offset, limit=limit
    )


@router.get("/{owner}/{slug}", response_model=TemplateDetail)
async def get_template(
    response: Response,
    owner: str,
    slug: str,
    access: SkillsAccess = Depends(get_skills_access),
):
    _check_ref(owner, slug, access)
    response.headers.update(_no_store(access))
    detail = await reader.detail(access, owner, slug)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Template not found: {owner}/{slug}")
    return detail


@router.get("/{owner}/{slug}/files", response_model=FileListResponse)
async def list_template_files(
    response: Response,
    owner: str,
    slug: str,
    access: SkillsAccess = Depends(get_skills_access),
):
    _check_ref(owner, slug, access)
    response.headers.update(_no_store(access))
    res = await reader.list_files(access, owner, slug)
    if res is None:
        raise HTTPException(status_code=404, detail=f"Template not found: {owner}/{slug}")
    return res


@router.get("/{owner}/{slug}/files/{file_path:path}", response_model=FileContentResponse)
async def get_template_file(
    response: Response,
    owner: str,
    slug: str,
    file_path: str,
    access: SkillsAccess = Depends(get_skills_access),
):
    _check_ref(owner, slug, access)
    response.headers.update(_no_store(access))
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

    # 上游声明的长度超过上限就直接拒，别开流。body() 到上限会停，但那时响应头里
    # 的 Content-Length 已经发出去了——客户端拿到一个「成功但提前结束」的响应，
    # 表现是视频播到一半坏掉或浏览器报网络错误，比明确的 413 难查得多。
    declared = upstream.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > reader.MAX_MEDIA_BYTES:
        await upstream.close()
        raise HTTPException(status_code=413, detail="Media too large")

    passthru = {"X-Content-Type-Options": "nosniff", **_no_store(access)}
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
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(slug + '.zip')}",
            **_no_store(access),
        },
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

    # 原始 zip 到这里就没用了。它和解压后的 files、以及后面 build_sync_operations
    # 生成的 base64 会同时活着——不放手的话一次 100MB 上传的内存峰值是它的三倍多。
    del zip_bytes

    slug = _slug_for(manifest)
    repo_name = to_repo_name(slug)
    target_org = org.strip()
    in_org = bool(target_org) and target_org != access.gitea_username
    if in_org:
        if not _SAFE_NAME_RE.match(target_org):
            raise HTTPException(status_code=400, detail="Invalid org")
        # 保留命名空间统一由 reserved_orgs 回答——建 org、上传、归属选择器三处
        # 必须是同一个答案，分开写已经错过三次。
        if is_reserved_org(target_org):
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
    except BaseException:
        # 必须是 BaseException：客户端断开会让这个任务收到 CancelledError，而它不是
        # Exception 的子类——只 catch Exception 的话，取消会绕过回滚，留下一个空仓库。
        # 那个仓库对 reader 不可见（没有 manifest），用户再传同名 slug 只会撞 409。
        # 回滚本身要 shield 起来，否则它自己也会被同一个取消打断。
        await asyncio.shield(rollback_repo(access, owner, repo_name))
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

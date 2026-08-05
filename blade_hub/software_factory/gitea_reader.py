"""软件工厂模板的 gitea 读取层——对标 solutions 的 SolutionReader/parser。

模板 = 专用 org 下的 `template--<slug>` repo。读取一律用 admin token（所有用户只读可见，
不做 org 成员校验）。列表/详情从 manifest.json 构建 DTO，media 按 repo 内文件真实存在裁剪，
文件树/文本内容/下载归档复用 gitea/service 的敏感过滤与解码。

唯一的写操作是 `ensure_org()`——启动期幂等建好模板 org（作者往里推 repo 就能上架）。
放这儿是为了复用同一套 client/token/org 解析；模板 repo 本身 BH 不写。
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import time
import zipfile
from typing import Callable

import httpx
from fastapi import HTTPException

from ..config import settings
from ..gitea import service as gitea_service
from ..gitea.errors import GiteaError, GiteaNotFound
from ..gitea.runtime import get_gitea_client
from ..local.scanner import is_safe_id
from ..models import FileContentResponse, FileEntry, FileListResponse
from . import (
    MANIFEST_FILENAME,
    ORG_DISPLAY_NAME,
    from_gitea_template_repo,
    is_template_repo,
    to_gitea_template_repo,
)
from .models import TemplateDetail, TemplateSummary

logger = logging.getLogger(__name__)

# /media 只服务图片 / 视频 / 音频——白名单扩展名，挡掉 .svg / .html / .js 等可在
# 同源执行脚本的类型（防存储型 XSS）；其它文件走 /files（文本）或 /download（整包）。
_MEDIA_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico",
    ".mp4", ".webm", ".mov", ".ogg", ".mp3", ".wav",
}
# 下载归档的输入字节上限——模板包不大，100MB 足够且能兜住异常大包。
_MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
# 列表并发度 / TTL：模板是运维推的低频数据，60s 陈旧完全可接受，换掉每次请求 2N 次
# gitea 往返。detail / files / download 不缓存（按 slug 请求，本来就只 1~2 次调用）。
_LIST_CONCURRENCY = 8
_LIST_TTL_SECONDS = 60.0
_list_cache: tuple[float, str, list[TemplateSummary]] | None = None
# 冷缓存时只让一个请求去扫 gitea，其余等它——否则 N 个并发请求各扫一遍，
# 每个还各带一个 Semaphore(8)，并发上限直接变成 N*16。
_refresh_lock = asyncio.Lock()


def _cache_get() -> list[TemplateSummary] | None:
    if _list_cache is None:
        return None
    ts, org, items = _list_cache
    if org != _org() or time.monotonic() - ts > _LIST_TTL_SECONDS:
        return None
    return items


def _cache_put(items: list[TemplateSummary]) -> None:
    global _list_cache
    _list_cache = (time.monotonic(), _org(), items)


def reset_list_cache() -> None:
    """测试 / 手工刷新用。"""
    global _list_cache
    _list_cache = None


def _client_token() -> tuple[object | None, str]:
    client = get_gitea_client()
    token = settings.gitea_admin_token
    if client is None or not token:
        return None, ""
    return client, token


def _org() -> str:
    return settings.software_factory_org


async def ensure_org() -> None:
    """启动期建好模板 org（幂等）——作者往里推 template--<slug> repo 即可上架。"""
    client, token = _client_token()
    if client is None:
        return
    if await client.get_org(_org(), token=token) is not None:
        return
    await client.create_org(
        _org(), token=token, description="官方软件工厂模板", visibility="public",
        full_name=ORG_DISPLAY_NAME,
    )
    logger.info("已创建软件工厂模板 org: %s", _org())


async def _repo_ref(client, token: str, slug: str) -> tuple[str, str] | None:
    """(repo_name, ref) 或 None（模板不存在）。"""
    repo_name = to_gitea_template_repo(slug)
    try:
        repo = await client.get_repo(_org(), repo_name, token=token)
    except GiteaError:
        return None
    if repo is None:
        return None
    return repo_name, (repo.default_branch or "main")


async def _manifest(
    client, token: str, repo_name: str, ref: str, errors: list | None = None
) -> dict | None:
    try:
        f = await client.get_file(_org(), repo_name, MANIFEST_FILENAME, ref=ref, token=token)
    except GiteaError:
        # 读失败 ≠ 模板不存在。调用方传 errors 就记一笔，好让列表别把降级结果当权威缓存。
        if errors is not None:
            errors.append(repo_name)
            logger.warning("读模板 manifest 失败 %s——本轮结果不缓存", repo_name)
        return None
    if f is None:
        return None
    text = gitea_service.decode_file_text(f)
    if text is None:
        return None
    try:
        raw = json.loads(text)
    except Exception:
        logger.exception("模板 manifest.json 解析失败 %s", repo_name)
        return None
    return raw if isinstance(raw, dict) else None


async def _blob_paths(
    client, token: str, repo_name: str, ref: str, errors: list | None = None
) -> set[str]:
    try:
        tree = await client.get_tree(_org(), repo_name, ref, token=token)
    except GiteaError:
        if errors is not None:
            errors.append(repo_name)
            logger.warning("读模板文件树失败 %s——本轮结果不缓存", repo_name)
        return set()
    return {e.get("path") for e in tree if e.get("type") == "blob" and e.get("path")}


def _has_title(raw: dict | None) -> bool:
    return bool(raw and str(raw.get("title") or "").strip())


def _normalize_media(raw: dict, exists: Callable[[str], bool]) -> None:
    """按素材文件是否真实存在裁剪 media，并回填 summary 的 cover。"""
    media = raw.get("media")
    cover_path = None
    if isinstance(media, dict):
        cov = media.get("cover")
        if isinstance(cov, dict):
            p = cov.get("path")
            if isinstance(p, str) and exists(p):
                cover_path = p
            else:
                media.pop("cover", None)
        dv = media.get("demo_video")
        if isinstance(dv, dict):
            p = dv.get("path")
            if not (isinstance(p, str) and exists(p)):
                media.pop("demo_video", None)
            elif dv.get("poster") and not (isinstance(dv.get("poster"), str) and exists(dv["poster"])):
                dv.pop("poster", None)
        sc = media.get("screenshots")
        if isinstance(sc, list):
            media["screenshots"] = [
                s for s in sc
                if isinstance(s, dict) and isinstance(s.get("path"), str) and exists(s["path"])
            ]
    raw["cover"] = cover_path


async def _summary(
    client, token: str, sem: asyncio.Semaphore, repo, errors: list
) -> TemplateSummary | None:
    """一个模板 repo → summary。manifest 与文件树并发取（两次调用互不依赖）。"""
    slug = from_gitea_template_repo(repo.name)
    if not is_safe_id(slug):
        # 作者手推的 repo 名不受控：`template--` 之类的空/非法 slug 进了列表，
        # 详情路由反而会 400。列表阶段就挡掉，并留日志给作者排查。
        logger.warning("忽略非法模板 repo 名 %s", repo.name)
        return None
    ref = repo.default_branch or "main"
    async with sem:
        raw, paths = await asyncio.gather(
            _manifest(client, token, repo.name, ref, errors),
            _blob_paths(client, token, repo.name, ref, errors),
        )
    if not _has_title(raw):
        return None
    raw["slug"] = slug
    raw.setdefault("id", raw["slug"])
    _normalize_media(raw, paths.__contains__)
    try:
        return TemplateSummary.model_validate(raw)
    except Exception:
        logger.exception("模板摘要校验失败 %s", repo.name)
        return None


async def list_templates() -> list[TemplateSummary]:
    cached = _cache_get()
    if cached is not None:
        return cached
    async with _refresh_lock:
        # 双检——排队等锁的这段时间里，前一个请求多半已经把缓存刷好了。
        cached = _cache_get()
        return cached if cached is not None else await _refresh_templates()


async def _refresh_templates() -> list[TemplateSummary]:
    client, token = _client_token()
    if client is None:
        return []
    org = _org()
    repos = []
    page = 1
    while page <= 20:
        try:
            batch = await client.list_repos_in_org(org, token=token, page=page, limit=50)
        except GiteaNotFound:
            return []  # org 还在，但没建/没模板
        except GiteaError:
            logger.exception("列软件工厂 org repo 失败")
            return []
        repos.extend(batch)
        if len(batch) < 50:
            break
        page += 1

    # 每个模板 2 次 gitea 调用，串行的话 N 个模板 = 2N 次往返。并发跑，信号量挡住
    # 一次性打爆 gitea 的连接池。
    sem = asyncio.Semaphore(_LIST_CONCURRENCY)
    errors: list[str] = []
    results = await asyncio.gather(
        *(_summary(client, token, sem, r, errors) for r in repos if is_template_repo(r.name))
    )
    out = [t for t in results if t is not None]
    out.sort(key=lambda t: (t.order, t.title))
    if errors:
        # 有 repo 读失败——这份目录可能少模板/少封面，别把它缓存成 60s 的权威结果。
        logger.warning("模板列表有 %d 个 repo 读失败，本轮不缓存", len(errors))
    else:
        _cache_put(out)
    return out


async def get_detail(slug: str) -> TemplateDetail | None:
    client, token = _client_token()
    if client is None:
        return None
    rr = await _repo_ref(client, token, slug)
    if rr is None:
        return None
    repo_name, ref = rr
    raw = await _manifest(client, token, repo_name, ref)
    if not _has_title(raw):
        return None
    raw["slug"] = slug
    raw.setdefault("id", slug)
    paths = await _blob_paths(client, token, repo_name, ref)
    _normalize_media(raw, paths.__contains__)
    try:
        return TemplateDetail.model_validate(raw)
    except Exception:
        logger.exception("模板详情校验失败 %s", repo_name)
        return None


async def list_files(slug: str) -> FileListResponse | None:
    client, token = _client_token()
    if client is None:
        return None
    rr = await _repo_ref(client, token, slug)
    if rr is None:
        return None
    repo_name, ref = rr
    try:
        tree = await client.get_tree(_org(), repo_name, ref, token=token)
    except GiteaError:
        return None
    files: list[FileEntry] = []
    for e in tree:
        if e.get("type") != "blob":
            continue
        path = e.get("path")
        if not path or gitea_service.is_sensitive_archive_path(path):
            continue
        files.append(FileEntry(path=path, size=e.get("size") or 0, is_binary=gitea_service.is_binary_path(path)))
    files.sort(key=lambda f: f.path)
    return FileListResponse(files=files)


async def read_file(slug: str, rel: str) -> FileContentResponse | None:
    client, token = _client_token()
    if client is None:
        return None
    rr = await _repo_ref(client, token, slug)
    if rr is None:
        return None
    repo_name, ref = rr
    rel = (rel or "").strip().lstrip("/")
    if not rel:
        return None
    for seg in rel.split("/"):
        if seg in ("", ".", ".."):
            return None
    if gitea_service.is_sensitive_archive_path(rel):
        return None
    if gitea_service.is_binary_path(rel):
        raise HTTPException(status_code=400, detail="Binary file cannot be displayed")
    try:
        f = await client.get_file(_org(), repo_name, rel, ref=ref, token=token)
    except GiteaError:
        return None
    if f is None:
        return None
    if f.size and f.size > settings.max_file_read_bytes:
        raise HTTPException(status_code=413, detail=f"File too large ({f.size} bytes)")
    text = gitea_service.decode_file_text(f)
    if text is None:
        raise HTTPException(status_code=400, detail="File is not valid UTF-8 text")
    return FileContentResponse(path=rel, content=text, language=gitea_service.file_language(rel))


async def media_target(slug: str, rel: str) -> tuple[str, str] | None:
    """(media_url, token) 或 None——校验路径安全 + 敏感过滤；素材字节由 router 透传流式返回。"""
    client, token = _client_token()
    if client is None:
        return None
    rr = await _repo_ref(client, token, slug)
    if rr is None:
        return None
    repo_name, ref = rr
    rel = (rel or "").strip().lstrip("/")
    if not rel:
        return None
    for seg in rel.split("/"):
        if seg in ("", ".", ".."):
            return None
    if gitea_service.is_sensitive_archive_path(rel):
        return None
    ext = ("." + rel.rsplit(".", 1)[-1].lower()) if "." in rel else ""
    if ext not in _MEDIA_EXTS:
        return None
    return client.media_url(_org(), repo_name, rel, ref=ref), token


async def archive(slug: str) -> bytes | None:
    """下载模板 zip：拉 gitea 归档，剥顶层目录 + 敏感文件后重打包（对标 solution 下载）。"""
    client, token = _client_token()
    if client is None:
        return None
    rr = await _repo_ref(client, token, slug)
    if rr is None:
        return None
    repo_name, ref = rr
    url = client.archive_url(_org(), repo_name, ref)
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=settings.gitea_http_timeout) as h:
            resp = await h.get(url, headers={"Authorization": f"token {token}"})
    except httpx.HTTPError:
        return None
    if resp.status_code != 200 or len(resp.content) > _MAX_ARCHIVE_BYTES:
        return None
    try:
        zin = zipfile.ZipFile(io.BytesIO(resp.content))
    except zipfile.BadZipFile:
        return None
    names = zin.namelist()
    top = ""
    if names and "/" in names[0]:
        top = names[0].split("/", 1)[0] + "/"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            if info.is_dir():
                continue
            name = info.filename
            rel = name[len(top):] if top and name.startswith(top) else name
            rel = rel.replace("\\", "/")  # 归一化 Windows 分隔符，防解包端当成穿越
            if not rel or rel.startswith("/") or any(s in ("", ".", "..") for s in rel.split("/")):
                continue
            if gitea_service.is_sensitive_archive_path(rel):
                continue
            zout.writestr(rel, zin.read(info))
    return out.getvalue()

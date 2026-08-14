"""模板的 gitea 读取层。

三条规矩，都是踩出来的：

1. **不自己取凭证**。调用方把 `SkillsAccess` 传进来，可见性由 Gitea 用调用者自己的
   PAT 判定。这一层不认识"谁能看什么"。
2. **读用户内容一律走 gitea/transfer 的有界接口**。模板内容是用户可控的，而且能绕过
   应用的上传上限直接 git push 进 gitea——先取完整响应体再判大小等于没判。
3. **缓存只装仓库内容**。因人而异的字段（is_mine / can_admin）每次现算，绝不进缓存，
   否则甲的管理权会漏给乙。
"""

from __future__ import annotations

import asyncio
import io
import logging
import zipfile

from ..gitea import service as gitea_service
from ..gitea import transfer
from ..gitea.access import SkillsAccess
from ..gitea.errors import GiteaError
from ..gitea.models import GiteaRepo
from ..gitea.ttl_cache import TtlCache
from ..models import FileEntry, FileListResponse
from . import (
    MANIFEST_FILENAME,
    is_template_repo,
    is_valid_slug,
    to_repo_name,
    to_slug,
)
from .manifest import (
    MAX_MANIFEST_BYTES,
    TemplateDetail,
    TemplateSummary,
    loads,
    normalize_media,
)

logger = logging.getLogger(__name__)

# /media 只服务图片 / 视频 / 音频——白名单挡掉 .svg / .html / .js 等能在同源执行脚本
# 的类型（防存储型 XSS）。其它文件走 /files（文本）或 /download（整包）。
MEDIA_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico",
    ".mp4", ".webm", ".mov", ".ogg", ".mp3", ".wav",
}

# 归档下载：压缩输入与解压输出各有一道闸。只卡压缩尺寸挡不住高压缩比的 zip bomb；
# 只卡解压尺寸则在读入阶段就已经把内存吃掉了。
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_ARCHIVE_UNPACKED_BYTES = 200 * 1024 * 1024
# 单个素材的传输上限——流式，所以这只是防"无限传"，不是内存上限。
MAX_MEDIA_BYTES = 512 * 1024 * 1024

# 每个模板要 2 次 gitea 调用；进程级信号量（不是每请求一个，否则 N 个用户就是 N×8）。
_LIST_CONCURRENCY = 8
_list_sem: asyncio.Semaphore | None = None

# key = (owner, repo_name, ref)。ref 进 key 是为了内容变更后自然失效。
#
# 条目数上限要按**最坏内存**来定，不是拍个好看的数：manifest 单个上限 1MB，缓存里
# 存的又是解析后的 Python 对象（比 JSON 文本还占地方）。所以先把未知字段裁掉（见
# _load_content 末尾），再把条目数压到 64——否则一个用户推 256 个各带 1MB 未知字段
# 的模板，一次列表请求就能把几百 MB 钉在缓存里。
_MANIFEST_CACHE_ENTRIES = 64
_manifests: TtlCache[tuple[str, str, str], dict] = TtlCache(
    ttl_seconds=60.0, max_entries=_MANIFEST_CACHE_ENTRIES
)


def reset_caches() -> None:
    """测试 / 手工刷新用。"""
    global _list_sem
    _manifests.clear()
    _list_sem = None  # Semaphore 绑事件循环，测试间会换


def _semaphore() -> asyncio.Semaphore:
    global _list_sem
    if _list_sem is None:
        _list_sem = asyncio.Semaphore(_LIST_CONCURRENCY)
    return _list_sem


def viewer_fields(access: SkillsAccess, repo: GiteaRepo) -> dict:
    """「当前这个人」看到的字段。每请求现算，不进缓存。

    `can_admin` 必须与写守卫同源（access.can_write）：匿名和"已登录但 PAT 未配发"
    都降级走 admin token，而 Gitea 对 admin token 会把每个仓库的 permissions.admin
    报成 true。直接照抄那个位，这些人就会看到删除入口，点了必然 401。
    """
    perms = getattr(repo, "permissions", None)
    return {
        "is_mine": gitea_service.is_user_namespace(repo.owner_login, access.gitea_username),
        "can_admin": bool(access.can_write and perms and perms.admin),
    }


async def read_file_bounded(
    access: SkillsAccess, owner: str, repo: str, ref: str, path: str, *, max_bytes: int
) -> bytes | None:
    """读仓库内一个文件的原始字节，带上限。找不到返回 None，读失败抛 GiteaError。

    **不用 Contents API**：那条路会把整个文件 base64 内联进 JSON 响应，client 先把
    响应体收完、再 JSON 解码，之后才轮到我们检查大小——检查时内存早就吃进去了。
    仓库内容是用户可控的（还能绕过上传上限直接 git push），所以走 `/media/` 原始
    字节端点 + 有界流式读。
    """
    url = access.client.media_url(owner, repo, path, ref=ref)
    try:
        return await transfer.fetch_bounded(url, token=access.token, max_bytes=max_bytes)
    except transfer.UpstreamTooLarge:
        logger.warning("仓库文件超过 %d 字节，拒绝读取 %s/%s:%s", max_bytes, owner, repo, path)
        return None
    except transfer.UpstreamStatus as exc:
        if exc.status == 404:
            return None
        raise GiteaError(exc.status, f"读文件失败 {path}") from exc
    except transfer.UpstreamUnavailable as exc:
        raise GiteaError(502, f"读文件失败 {path}") from exc


async def _read_manifest(access: SkillsAccess, owner: str, repo: str, ref: str) -> dict | None:
    """manifest.json → dict。读失败抛 GiteaError；过大/非法/不存在返回 None。"""
    raw = await read_file_bounded(
        access, owner, repo, ref, MANIFEST_FILENAME, max_bytes=MAX_MANIFEST_BYTES
    )
    if raw is None:
        return None
    try:
        return loads(raw)
    except Exception as exc:
        logger.warning("模板 manifest 不可用 %s/%s: %s", owner, repo, exc)
        return None


async def _load_content(
    access: SkillsAccess, owner: str, repo: str, ref: str
) -> tuple[dict | None, bool]:
    """取 manifest + 文件树并裁剪 media。返回 ``(内容, 是否可缓存)``。

    任一路读失败都仍把降级结果交出去（本次请求照常展示，只是可能少了素材），但标记
    为不可缓存——一次网络抖动不该被当成 TTL 内的权威值。
    """
    degraded = False
    try:
        raw = await _read_manifest(access, owner, repo, ref)
    except GiteaError:
        logger.warning("读模板 manifest 失败 %s/%s——本轮不缓存", owner, repo)
        return None, False
    if raw is None or not str(raw.get("title") or "").strip():
        return None, True  # 没有可用 manifest 是稳定事实，可以缓存这个"没有"

    try:
        tree = await access.client.get_tree(owner, repo, ref, token=access.token)
        paths = {e.get("path") for e in tree if e.get("type") == "blob" and e.get("path")}
    except GiteaError:
        logger.warning("读模板文件树失败 %s/%s——本轮不缓存", owner, repo)
        paths, degraded = set(), True

    slug = to_slug(repo) or ""
    raw["owner"] = owner
    raw["slug"] = slug
    raw["id"] = f"{owner}/{slug}"
    normalize_media(raw, paths.__contains__)

    # 只留 schema 里有的字段再交出去。manifest 是用户可控的，`extra="ignore"` 只
    # 让响应模型忽略未知字段，**不影响这个 raw dict**——不裁的话，作者塞进来的大块
    # 无用字段会原样进缓存并长期驻留。裁完之后条目大小由 schema 形状定，可预期。
    try:
        trimmed = TemplateDetail.model_validate(raw).model_dump()
    except Exception:
        logger.exception("模板 manifest 不符合 schema %s/%s", owner, repo)
        return None, True  # 稳定事实：这份 manifest 用不了
    return trimmed, not degraded


async def _content(access: SkillsAccess, owner: str, repo: str, ref: str, *, cached: bool) -> dict | None:
    if not cached:
        raw, _ = await _load_content(access, owner, repo, ref)
        return raw
    return await _manifests.get_or_load(
        (owner, repo, ref), lambda: _load_content(access, owner, repo, ref)
    )


async def summaries(access: SkillsAccess, repos: list[GiteaRepo]) -> list[TemplateSummary]:
    """一批模板仓库 → 列表卡片。读不出内容 / 校验失败的静默跳过。"""
    sem = _semaphore()

    async def one(repo: GiteaRepo) -> TemplateSummary | None:
        slug = to_slug(repo.name)
        if not slug or not is_valid_slug(slug):
            # 作者手推的仓库名不受控。这里用的必须是**路由那一套**校验器：早先这里
            # 用的是更宽松的 is_safe_id，于是 `template--_demo` 能列出来、点进去却
            # 一律 400——列得出但打不开是最难查的一种不一致。
            logger.warning("忽略非法模板仓库名 %s/%s", repo.owner_login, repo.name)
            return None
        async with sem:
            raw = await _content(
                access, repo.owner_login, repo.name, repo.default_branch or "main", cached=True
            )
        if raw is None:
            return None
        try:
            return TemplateSummary.model_validate({**raw, **viewer_fields(access, repo)})
        except Exception:
            logger.exception("模板摘要校验失败 %s/%s", repo.owner_login, repo.name)
            return None

    found = [t for t in await asyncio.gather(*(one(r) for r in repos)) if t is not None]
    found.sort(key=lambda t: (t.order, t.title))
    return found


async def _repo(access: SkillsAccess, owner: str, slug: str) -> GiteaRepo | None:
    """按 owner/slug 取仓库；不存在或当前身份读不到都返回 None。"""
    try:
        repo = await access.client.get_repo(owner, to_repo_name(slug), token=access.token)
    except GiteaError:
        return None
    return repo if repo is not None and is_template_repo(repo.name) else None


async def detail(access: SkillsAccess, owner: str, slug: str) -> TemplateDetail | None:
    repo = await _repo(access, owner, slug)
    if repo is None:
        return None
    # 详情不吃缓存：进详情页的人就是要看最新内容，一次两跳可接受。
    raw = await _content(
        access, owner, repo.name, repo.default_branch or "main", cached=False
    )
    if raw is None:
        return None
    try:
        return TemplateDetail.model_validate({**raw, **viewer_fields(access, repo)})
    except Exception:
        logger.exception("模板详情校验失败 %s/%s", owner, repo.name)
        return None


async def list_files(access: SkillsAccess, owner: str, slug: str) -> FileListResponse | None:
    repo = await _repo(access, owner, slug)
    if repo is None:
        return None
    try:
        tree = await access.client.get_tree(
            owner, repo.name, repo.default_branch or "main", token=access.token
        )
    except GiteaError:
        return None
    files = [
        FileEntry(
            path=e["path"],
            size=e.get("size") or 0,
            is_binary=gitea_service.is_binary_path(e["path"]),
        )
        for e in tree
        if e.get("type") == "blob"
        and e.get("path")
        and not gitea_service.is_sensitive_archive_path(e["path"])
    ]
    files.sort(key=lambda f: f.path)
    return FileListResponse(files=files)


def safe_rel_path(rel: str) -> str | None:
    """规范化仓库内相对路径；非法（空 / 绝对 / 含 `..` 段 / 敏感文件）返回 None。"""
    rel = (rel or "").strip().lstrip("/")
    if not rel or any(seg in ("", ".", "..") for seg in rel.split("/")):
        return None
    return None if gitea_service.is_sensitive_archive_path(rel) else rel


async def media_url(access: SkillsAccess, owner: str, slug: str, rel: str) -> str | None:
    """素材的上游直链；路径非法 / 扩展名不在白名单 / 仓库不可见都返回 None。"""
    repo = await _repo(access, owner, slug)
    if repo is None:
        return None
    safe = safe_rel_path(rel)
    if safe is None:
        return None
    ext = ("." + safe.rsplit(".", 1)[-1].lower()) if "." in safe else ""
    if ext not in MEDIA_EXTS:
        return None
    return access.client.media_url(
        owner, repo.name, safe, ref=repo.default_branch or "main"
    )


async def archive(access: SkillsAccess, owner: str, slug: str) -> bytes | None:
    """下载 zip：拉 gitea 归档，剥顶层目录 + 敏感文件后重打包。

    两道闸：`fetch_bounded` 边读边计数挡住超大压缩包（不会先落进内存），重打包时按
    声明尺寸累计挡住高压缩比的 zip bomb。用声明尺寸而非 read 后再算——等 read 返回
    时内存已经吃进去了；声明值撒谎由 zipfile 的 CRC 校验兜底。
    """
    repo = await _repo(access, owner, slug)
    if repo is None:
        return None
    url = access.client.archive_url(owner, repo.name, repo.default_branch or "main")
    try:
        blob = await transfer.fetch_bounded(url, token=access.token, max_bytes=MAX_ARCHIVE_BYTES)
    except transfer.UpstreamTooLarge:
        logger.warning("模板归档过大，拒绝下载 %s/%s", owner, repo.name)
        return None
    except (transfer.UpstreamUnavailable, transfer.UpstreamStatus):
        return None

    try:
        zin = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        return None
    names = zin.namelist()
    top = names[0].split("/", 1)[0] + "/" if names and "/" in names[0] else ""

    out = io.BytesIO()
    unpacked = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            if info.is_dir():
                continue
            name = info.filename
            rel = (name[len(top):] if top and name.startswith(top) else name).replace("\\", "/")
            if safe_rel_path(rel) is None:
                continue
            unpacked += info.file_size
            if unpacked > MAX_ARCHIVE_UNPACKED_BYTES:
                logger.warning("模板归档解压后超限，拒绝下载 %s/%s", owner, repo.name)
                return None
            try:
                zout.writestr(rel, zin.read(info))
            except (zipfile.BadZipFile, OSError):
                logger.warning("模板归档条目损坏 %s/%s:%s", owner, repo.name, rel)
                return None
    return out.getvalue()

"""三类资源共用的路由工厂 + ba 同步用的全局 ``/api/registry/*``。

鉴权:auth 启用时必须登录(资源是私人的);local 模式用户为 ``local``。
错误映射:NotFound→404、Forbidden→403、Conflict→409、ArtifactError→422、超大请求→413。
磁盘 IO 与准入校验都在线程池里跑,不占事件循环。
"""

from __future__ import annotations

import asyncio
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartParser
from pydantic import BaseModel, Field
from sqlmodel.ext.asyncio.session import AsyncSession

from ..auth.deps import caller_is_superadmin, require_write_access
from ..database import get_session
from . import archive, storage
from .kinds import NAME_RE, RegistryKind
from .limits import LIMITS
from .validate import KINDS, PLUGIN, ArtifactError

LOCAL_USER = "local"
# 与固定路由段冲突的名字不允许作为资源名
RESERVED_NAMES = frozenset({"upload", "create", "installed", "new"})  # "new" 是前端建造器路由段
_JSON_BODY_MAX = LIMITS.json_create_files * LIMITS.file_bytes * 2  # JSON 转义放大留余量
_FILE_BODY_MAX = LIMITS.file_bytes * 2 + 64 * 1024  # 单文件更新:一个文件 + 转义放大 + 信封


async def current_user(request: Request) -> str:
    user = await require_write_access(request) or LOCAL_USER
    # auth 关闭时上面返回 None，此人恒为 local。只给 local 补安装记录，不给每次请求新造用户。
    # auth 开启时 user id 已在鉴权解析里补过，未登录请求到不了这里。
    if user == LOCAL_USER:
        await storage.ensure_builtin_plugins_for_user(LOCAL_USER)
    return user


def _owner_name(user_id: str) -> str:
    """注册表 owner 是 hub 用户 id。列表上给 superadmin 看用户名，查不到就留空。"""
    try:
        from ..auth.db import get_user_db

        user = get_user_db().get_by_id(user_id)
    except Exception:
        return ""
    if user is None:
        return ""
    return getattr(user, "username", "") or ""


def _name(name: str) -> str:
    if not NAME_RE.fullmatch(name) or name in RESERVED_NAMES:
        raise HTTPException(status_code=422, detail="资源名须为小写字母/数字开头,只含 a-z 0-9 _ -,≤64")
    return name


def _guard(exc: Exception) -> HTTPException:
    if isinstance(exc, storage.NotFound):
        return HTTPException(status_code=404, detail="资源不存在")
    if isinstance(exc, storage.Forbidden):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, storage.Conflict):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, ArtifactError):
        return HTTPException(status_code=422, detail=str(exc))
    raise exc


async def _bounded_body(request: Request, max_bytes: int) -> bytes:
    """边收边计数,超限即 413——不信 Content-Length(chunked 可绕过)。"""
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > max_bytes:
        raise HTTPException(status_code=413, detail=f"请求体超过 {max_bytes // 1024 // 1024} MB")
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail=f"请求体超过 {max_bytes // 1024 // 1024} MB")
        chunks.append(chunk)
    return b"".join(chunks)


class FilesCreate(BaseModel):
    files: dict[str, str] = Field(..., description="path → 文本内容")
    overwrite: bool = False


class FileUpdate(BaseModel):
    content: str


def build_router(kind: RegistryKind) -> APIRouter:
    router = APIRouter(prefix=f"/{kind.slug}", tags=[kind.slug])

    async def _publish(session: AsyncSession, user: str, name: str, files: dict[str, bytes], overwrite: bool) -> dict:
        try:
            row = await storage.publish(session, user, kind, _name(name), files, overwrite=overwrite)
        except (ArtifactError, storage.Conflict) as exc:
            raise _guard(exc)
        view = await storage.get_visible(session, user, kind, name)
        return storage.ResourceView(row, view.installed).summary()

    async def _visible(session: AsyncSession, user: str, name: str) -> storage.ResourceView:
        try:
            return await storage.get_visible(session, user, kind, _name(name))
        except storage.NotFound as exc:
            raise _guard(exc)

    @router.get("")
    async def list_items(
        request: Request,
        user: str = Depends(current_user),
        session: AsyncSession = Depends(get_session),
    ):
        views = await storage.list_visible(session, user, kind)
        payload: dict[str, object] = {
            "builtin": [v.summary() for v in views if v.builtin],
            "mine": [v.summary() for v in views if not v.builtin],
        }
        # 普通用户的列表仍只有「我的」和「内置」。superadmin 另外看到别人的普通插件，才能点「设为内置」。
        can_manage = kind.slug == PLUGIN.slug and caller_is_superadmin(request)
        if kind.slug == PLUGIN.slug:
            payload["can_manage_builtin"] = can_manage
        if can_manage:
            others = []
            for view in await storage.list_other_plugins(session, user):
                item = view.summary()
                owner_name = _owner_name(view.row.owner)
                if owner_name:
                    item["owner_name"] = owner_name
                others.append(item)
            payload["others"] = others
        return payload

    @router.post("/upload")
    async def upload(
        request: Request,
        name: str = Query(...),
        overwrite: bool = Query(False),
        user: str = Depends(current_user),
        session: AsyncSession = Depends(get_session),
    ):
        # 上限必须在接收阶段生效:声明 UploadFile 参数会让 Starlette 先把整个
        # multipart spool 到临时盘再进 handler,超大/并发上传能在拒绝前打爆磁盘。
        # 先边收边限流拿到有界字节,再手动解析 multipart。
        raw_body = await _bounded_body(request, LIMITS.upload_zip_bytes + 1024 * 1024)

        async def _chunks():
            yield raw_body

        try:
            form = await MultiPartParser(
                request.headers, _chunks(), max_part_size=LIMITS.upload_zip_bytes + 1024 * 1024
            ).parse()
        except Exception as exc:  # noqa: BLE001 — 畸形 multipart 一律 422
            raise HTTPException(status_code=422, detail=f"multipart 解析失败: {exc}") from exc
        upload_file = form.get("file")
        if not isinstance(upload_file, UploadFile):
            raise HTTPException(status_code=422, detail="缺少 file 字段")
        raw = await upload_file.read(LIMITS.upload_zip_bytes + 1)
        try:
            files = await asyncio.to_thread(archive.unpack, raw)
        except ArtifactError as exc:
            raise _guard(exc)
        return await _publish(session, user, name, files, overwrite)

    @router.post("/create")
    async def create(
        request: Request,
        name: str = Query(...),
        user: str = Depends(current_user),
        session: AsyncSession = Depends(get_session),
    ):
        raw = await _bounded_body(request, _JSON_BODY_MAX)
        try:
            body = FilesCreate.model_validate_json(raw)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"请求体不合法: {exc}") from exc
        if len(body.files) > LIMITS.json_create_files:
            raise HTTPException(status_code=422, detail=f"最多 {LIMITS.json_create_files} 个文件")
        try:
            files = {p: c.encode("utf-8") for p, c in body.files.items()}
        except UnicodeEncodeError as exc:
            raise HTTPException(status_code=422, detail="文件内容含非法 Unicode(孤代理)") from exc
        return await _publish(session, user, name, files, body.overwrite)

    @router.get("/{name}")
    async def detail(
        name: str,
        request: Request,
        user: str = Depends(current_user),
        session: AsyncSession = Depends(get_session),
    ):
        can_manage = kind.slug == PLUGIN.slug and caller_is_superadmin(request)
        if can_manage:
            try:
                view = await storage.get_plugin_any(session, user, _name(name))
            except (storage.NotFound, storage.Conflict) as exc:
                raise _guard(exc)
            editable = view.row.owner == user and not view.builtin
        else:
            view = await _visible(session, user, name)
            editable = not view.builtin
        payload = {**view.summary(full=True), "editable": editable}
        if kind.slug == PLUGIN.slug:
            payload["can_manage_builtin"] = can_manage
        return payload

    @router.get("/{name}/files")
    async def list_files(name: str, user: str = Depends(current_user), session: AsyncSession = Depends(get_session)):
        view = await _visible(session, user, name)
        try:
            files = await storage.read_locked(
                view.row.owner, kind, view.row.name,
                lambda: storage.list_package(view.row.owner, kind, view.row.name),
            )
        except storage.NotFound as exc:
            raise _guard(exc)
        return {"files": files}

    @router.get("/{name}/files/{path:path}")
    async def read_file(name: str, path: str, user: str = Depends(current_user), session: AsyncSession = Depends(get_session)):
        view = await _visible(session, user, name)
        try:
            # 同资源锁下读:覆盖发布换目录的间隙里 read_bytes 会抛裸 FileNotFoundError
            data = await storage.read_locked(
                view.row.owner, kind, view.row.name,
                lambda: storage.read_file(view.row.owner, kind, view.row.name, path),
            )
        except storage.NotFound:
            raise HTTPException(status_code=404, detail="文件不存在")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(status_code=400, detail="非 UTF-8 文本文件不可在线查看")
        if "\0" in text:
            raise HTTPException(status_code=400, detail="二进制文件不可在线查看")
        return {"path": path, "content": text}

    @router.put("/{name}/files/{path:path}")
    async def write_file(
        name: str, path: str, request: Request,
        user: str = Depends(current_user), session: AsyncSession = Depends(get_session),
    ):
        """替换一个文件后整包重跑准入;通过才落盘。"""
        # 与 create 同款边收边限流,但上限按"单文件"给:这个端点只更新一个 3 MiB
        # 文件,套 create 的整包上限(192 MiB)等于让一个请求平白吃几百 MiB 内存
        raw = await _bounded_body(request, _FILE_BODY_MAX)
        try:
            body = FileUpdate.model_validate_json(raw)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"请求体不合法: {exc}") from exc
        try:
            content = body.content.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise HTTPException(status_code=422, detail="文件内容含非法 Unicode(孤代理)") from exc
        # 读包→改文件→整包重发全程持同一把资源锁(storage.replace_file),
        # 否则两个并发编辑基于同一快照互相整包覆盖,后发布者静默丢掉先到的修改
        try:
            row = await storage.replace_file(session, user, kind, _name(name), path, content)
        except (storage.NotFound, storage.Forbidden, storage.Conflict, ArtifactError) as exc:
            raise _guard(exc)
        view = await storage.get_visible(session, user, kind, name)
        return storage.ResourceView(row, view.installed).summary()

    @router.post("/{name}/install", status_code=204)
    async def install(name: str, user: str = Depends(current_user), session: AsyncSession = Depends(get_session)):
        try:
            await storage.set_installed(session, user, kind, _name(name), True)
        except storage.NotFound as exc:
            raise _guard(exc)
        return Response(status_code=204)

    @router.delete("/{name}/install", status_code=204)
    async def uninstall(name: str, user: str = Depends(current_user), session: AsyncSession = Depends(get_session)):
        try:
            await storage.set_installed(session, user, kind, _name(name), False)
        except storage.NotFound as exc:
            raise _guard(exc)
        return Response(status_code=204)

    if kind.slug == PLUGIN.slug:

        @router.post("/{name}/builtin")
        async def make_builtin(
            name: str,
            request: Request,
            user: str = Depends(current_user),
            session: AsyncSession = Depends(get_session),
        ):
            """只有 superadmin 可以把插件设为内置，包括别人的普通插件。"""
            if not caller_is_superadmin(request):
                raise HTTPException(status_code=403, detail="只有超级管理员可以把插件设为内置")
            try:
                view = await storage.promote_to_builtin(
                    session, user, kind, _name(name), as_superadmin=True
                )
            except (storage.NotFound, storage.Forbidden, storage.Conflict) as exc:
                raise _guard(exc)
            return view.summary()

        @router.delete("/{name}/builtin")
        async def clear_builtin(
            name: str,
            request: Request,
            user: str = Depends(current_user),
            session: AsyncSession = Depends(get_session),
        ):
            """只有 superadmin 可以取消内置。插件留在库里，不再算 builtin。"""
            if not caller_is_superadmin(request):
                raise HTTPException(status_code=403, detail="只有超级管理员可以取消内置")
            try:
                view = await storage.demote_from_builtin(
                    session, user, kind, _name(name), as_superadmin=True
                )
            except (storage.NotFound, storage.Forbidden, storage.Conflict) as exc:
                raise _guard(exc)
            return view.summary()

    @router.get("/{name}/download")
    async def download(name: str, user: str = Depends(current_user), session: AsyncSession = Depends(get_session)):
        view = await _visible(session, user, name)
        row = view.row
        try:
            # zip 逐文件从磁盘直写 spool(超阈值落盘),锁内完成打包——之后怎么
            # swap 原目录都不影响;流式响应,不在内存持有整包+整 zip 两份
            spool = await storage.read_locked(
                row.owner, kind, row.name,
                lambda: storage.pack_spooled(kind, row),
            )
        except storage.NotFound as exc:
            raise _guard(exc)
        spool.seek(0, 2)
        size = spool.tell()
        spool.seek(0)

        def _chunks():
            try:
                while chunk := spool.read(64 * 1024):
                    yield chunk
            finally:
                spool.close()

        return StreamingResponse(
            _chunks(),
            media_type="application/zip",
            headers={
                "Content-Length": str(size),
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name + '.zip')}",
            },
        )

    @router.delete("/{name}", status_code=204)
    async def remove(name: str, user: str = Depends(current_user), session: AsyncSession = Depends(get_session)):
        try:
            await storage.delete(session, user, kind, _name(name))
        except (storage.NotFound, storage.Forbidden) as exc:
            raise _guard(exc)
        return Response(status_code=204)

    return router


registry_router = APIRouter(prefix="/registry", tags=["registry"])


@registry_router.get("/installed")
async def installed(user: str = Depends(current_user), session: AsyncSession = Depends(get_session)):
    """ba 账号同步入口:已安装资源一次返回(含 digest,内容不变不必重装)。"""
    rows = await storage.list_installed(session, user)
    out: dict[str, list[dict]] = {slug: [] for slug in KINDS}
    for row in rows:
        if row.kind in out:  # 已下线类型(v2 workflows)若启动清理没跑成,跳过而不是 500
            out[row.kind].append(storage.ResourceView(row, installed=True).summary())
    return out


@registry_router.get("/installed/skills")
async def installed_skills(user: str = Depends(current_user), session: AsyncSession = Depends(get_session)):
    """已安装插件里的 skill,供 ba 首页 / 菜单。"""
    rows = await storage.list_installed(session, user)
    skills = [
        {"plugin": row.name, "name": s}
        for row in rows
        if row.kind == PLUGIN.slug
        for s in storage.ResourceView(row, installed=True).summary()["extras"].get("skills", [])
    ]
    return {"skills": skills}


def build_all() -> list[APIRouter]:
    return [build_router(kind) for kind in KINDS.values()] + [registry_router]

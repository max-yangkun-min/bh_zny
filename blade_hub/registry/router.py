"""三类资源共用的路由工厂 + ba 同步用的全局 ``/api/registry/*``。

鉴权:auth 启用时必须登录(资源是私人的);local 模式用户为 ``local``。
所有错误映射:NotFound→404、Forbidden→403、Conflict→409、ArtifactError→422。
"""

from __future__ import annotations

import asyncio
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlmodel.ext.asyncio.session import AsyncSession

from ..auth.deps import require_write_access
from ..database import get_session
from . import archive, storage
from .kinds import NAME_RE, RegistryKind
from .limits import LIMITS
from .validate import KINDS, PLUGIN, ArtifactError

LOCAL_USER = "local"
# 与固定路由段冲突的名字不允许作为资源名
RESERVED_NAMES = frozenset({"upload", "create"})


async def current_user(request: Request) -> str:
    return await require_write_access(request) or LOCAL_USER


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


class FilesCreate(BaseModel):
    files: dict[str, str] = Field(..., description="path → 文本内容")
    overwrite: bool = False


class FileUpdate(BaseModel):
    content: str


def _is_binary(data: bytes) -> bool:
    return b"\0" in data[:8192]


def build_router(kind: RegistryKind) -> APIRouter:
    router = APIRouter(prefix=f"/{kind.slug}", tags=[kind.slug])

    async def _publish(session: AsyncSession, user: str, name: str, files: dict[str, bytes], overwrite: bool) -> dict:
        try:
            row = await storage.publish(session, user, kind, _name(name), files, overwrite=overwrite)
        except (ArtifactError, storage.Conflict) as exc:
            raise _guard(exc)
        return storage.ResourceView(row, installed=False).summary()

    @router.get("")
    async def list_items(user: str = Depends(current_user), session: AsyncSession = Depends(get_session)):
        views = await storage.list_visible(session, user, kind)
        return {
            "builtin": [v.summary() for v in views if v.builtin],
            "mine": [v.summary() for v in views if not v.builtin],
        }

    @router.post("/upload")
    async def upload(
        name: str = Query(...),
        overwrite: bool = Query(False),
        file: UploadFile = File(...),
        user: str = Depends(current_user),
        session: AsyncSession = Depends(get_session),
    ):
        raw = await file.read(LIMITS.upload_zip_bytes + 1)
        try:
            files = await asyncio.to_thread(archive.unpack, raw)
        except ArtifactError as exc:
            raise _guard(exc)
        return await _publish(session, user, name, files, overwrite)

    @router.post("/create")
    async def create(
        body: FilesCreate,
        name: str = Query(...),
        user: str = Depends(current_user),
        session: AsyncSession = Depends(get_session),
    ):
        if len(body.files) > LIMITS.json_create_files:
            raise HTTPException(status_code=422, detail=f"最多 {LIMITS.json_create_files} 个文件")
        files = {p: c.encode("utf-8") for p, c in body.files.items()}
        return await _publish(session, user, name, files, body.overwrite)

    @router.get("/{name}")
    async def detail(name: str, user: str = Depends(current_user), session: AsyncSession = Depends(get_session)):
        try:
            view = await storage.get_visible(session, user, kind, _name(name))
        except storage.NotFound as exc:
            raise _guard(exc)
        return {**view.summary(), "editable": not view.builtin}

    @router.get("/{name}/files")
    async def list_files(name: str, user: str = Depends(current_user), session: AsyncSession = Depends(get_session)):
        try:
            view = await storage.get_visible(session, user, kind, _name(name))
            files = storage.read_package(view.row.owner, kind, view.row.name)
        except storage.NotFound as exc:
            raise _guard(exc)
        return {"files": [{"path": p, "size": len(d), "binary": _is_binary(d)} for p, d in files.items()]}

    @router.get("/{name}/files/{path:path}")
    async def read_file(name: str, path: str, user: str = Depends(current_user), session: AsyncSession = Depends(get_session)):
        try:
            view = await storage.get_visible(session, user, kind, _name(name))
            files = storage.read_package(view.row.owner, kind, view.row.name)
        except storage.NotFound as exc:
            raise _guard(exc)
        data = files.get(path)
        if data is None:
            raise HTTPException(status_code=404, detail="文件不存在")
        if _is_binary(data):
            raise HTTPException(status_code=400, detail="二进制文件不可在线查看")
        return {"path": path, "content": data.decode("utf-8", errors="replace")}

    @router.put("/{name}/files/{path:path}")
    async def write_file(
        name: str, path: str, body: FileUpdate,
        user: str = Depends(current_user), session: AsyncSession = Depends(get_session),
    ):
        """替换一个文件后整包重跑准入;通过才落盘。"""
        try:
            row = await storage.get_owned(session, user, kind, _name(name))
            files = storage.read_package(row.owner, kind, row.name)
        except (storage.NotFound, storage.Forbidden) as exc:
            raise _guard(exc)
        files[path] = body.content.encode("utf-8")
        return await _publish(session, user, name, files, overwrite=True)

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

    @router.get("/{name}/download")
    async def download(name: str, user: str = Depends(current_user), session: AsyncSession = Depends(get_session)):
        try:
            view = await storage.get_visible(session, user, kind, _name(name))
            files = storage.package_with_derived(kind, view.row)
        except storage.NotFound as exc:
            raise _guard(exc)
        return Response(
            content=archive.pack(files),
            media_type="application/zip",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name + '.zip')}"},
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
    """ba 账号同步入口:三类已安装资源一次返回。"""
    rows = await storage.list_installed(session, user)
    out: dict[str, list[dict]] = {slug: [] for slug in KINDS}
    for row in rows:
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

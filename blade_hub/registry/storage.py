"""资源存储:PG/SQLite 一行元数据 + 数据目录一个文件包目录。

目录:``<registry_data_dir>/<owner>/<kind>/<name>/``。写入 = 临时目录 → 原子交换 →
更新行;失败只清临时目录,旧版原地不动。没有回滚体系(设计文档 §2.1)。
"""

from __future__ import annotations

import json
import os
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from ..config import settings
from .kinds import RegistryKind
from .limits import LIMITS
from .models import BUILTIN_OWNER, RegistryInstall, RegistryResource, utcnow_iso
from .validate import ArtifactError, Manifest, validate_artifact


class NotFound(LookupError):
    pass


class Conflict(ValueError):
    pass


class Forbidden(PermissionError):
    pass


# ------------------------------------------------------------ 文件包 ----


def _root() -> Path:
    return Path(settings.registry_data_dir)


def package_dir(owner: str, kind: RegistryKind, name: str) -> Path:
    return _root() / owner / kind.slug / name


def read_package(owner: str, kind: RegistryKind, name: str) -> dict[str, bytes]:
    base = package_dir(owner, kind, name)
    if not base.is_dir():
        raise NotFound(name)
    out: dict[str, bytes] = {}
    for p in sorted(base.rglob("*")):
        if p.is_file():
            out[p.relative_to(base).as_posix()] = p.read_bytes()
    return out


def _write_package(owner: str, kind: RegistryKind, name: str, files: dict[str, bytes]) -> None:
    target = package_dir(owner, kind, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{name}.{uuid.uuid4().hex}.tmp"
    try:
        for rel, data in files.items():
            dest = tmp / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        old = target.parent / f".{name}.{uuid.uuid4().hex}.old"
        if target.exists():
            os.replace(target, old)
        os.replace(tmp, target)
        shutil.rmtree(old, ignore_errors=True)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def _delete_package(owner: str, kind: RegistryKind, name: str) -> None:
    shutil.rmtree(package_dir(owner, kind, name), ignore_errors=True)


# ------------------------------------------------------------ 行 ----


@dataclass(frozen=True, slots=True)
class ResourceView:
    row: RegistryResource
    installed: bool

    @property
    def builtin(self) -> bool:
        return self.row.owner == BUILTIN_OWNER

    def summary(self) -> dict:
        r = self.row
        return {
            "name": r.name,
            "display_name": r.display_name,
            "version": r.version,
            "description": r.description,
            "keywords": json.loads(r.keywords_json),
            "extras": json.loads(r.extras_json),
            "builtin": self.builtin,
            "installed": self.installed,
            "updated_at": r.updated_at,
        }


async def _installed_ids(session: AsyncSession, user_id: str) -> set[int]:
    rows = await session.exec(select(RegistryInstall.resource_id).where(RegistryInstall.user_id == user_id))
    return set(rows.all())


async def list_visible(session: AsyncSession, user_id: str, kind: RegistryKind) -> list[ResourceView]:
    """builtin + 我的;同名时我的排前(ba 物化时同名目录 mine 覆盖 builtin)。"""
    rows = await session.exec(
        select(RegistryResource)
        .where(RegistryResource.kind == kind.slug)
        .where(RegistryResource.owner.in_([BUILTIN_OWNER, user_id]))
        .order_by(RegistryResource.name)
    )
    installed = await _installed_ids(session, user_id)
    views = [ResourceView(r, r.id in installed) for r in rows.all()]
    return sorted(views, key=lambda v: (v.row.name, v.builtin))


async def get_visible(session: AsyncSession, user_id: str, kind: RegistryKind, name: str) -> ResourceView:
    rows = await session.exec(
        select(RegistryResource)
        .where(RegistryResource.kind == kind.slug, RegistryResource.name == name)
        .where(RegistryResource.owner.in_([BUILTIN_OWNER, user_id]))
    )
    found = {r.owner: r for r in rows.all()}
    row = found.get(user_id) or found.get(BUILTIN_OWNER)
    if row is None:
        raise NotFound(name)
    return ResourceView(row, row.id in await _installed_ids(session, user_id))


async def get_owned(session: AsyncSession, user_id: str, kind: RegistryKind, name: str) -> RegistryResource:
    view = await get_visible(session, user_id, kind, name)
    if view.builtin:
        raise Forbidden("内置资源只读")
    return view.row


async def publish(
    session: AsyncSession,
    owner: str,
    kind: RegistryKind,
    name: str,
    files: dict[str, bytes],
    *,
    overwrite: bool,
) -> RegistryResource:
    """新建或覆盖 ``owner`` 的资源:准入 → 写文件包 → upsert 行(同一事务)。"""
    manifest = validate_artifact(kind, files, name=name)
    existing = (
        await session.exec(
            select(RegistryResource).where(
                RegistryResource.owner == owner,
                RegistryResource.kind == kind.slug,
                RegistryResource.name == name,
            )
        )
    ).first()
    if existing is not None and not overwrite:
        raise Conflict(f"{name} 已存在;带 overwrite=true 覆盖")
    if existing is None and owner != BUILTIN_OWNER:
        count = (
            await session.exec(
                select(sa.func.count()).select_from(RegistryResource).where(
                    RegistryResource.owner == owner, RegistryResource.kind == kind.slug
                )
            )
        ).one()
        if count >= LIMITS.resources_per_user_per_kind:
            raise Conflict(f"每人每类最多 {LIMITS.resources_per_user_per_kind} 个")

    _write_package(owner, kind, name, files)
    row = existing or RegistryResource(owner=owner, kind=kind.slug, name=name)
    _apply_manifest(row, manifest)
    session.add(row)
    try:
        await session.commit()
    except BaseException:
        await session.rollback()
        if existing is None:
            _delete_package(owner, kind, name)
        raise
    await session.refresh(row)
    return row


def _apply_manifest(row: RegistryResource, m: Manifest) -> None:
    row.display_name = m.display_name
    row.version = m.version
    row.description = m.description
    row.keywords_json = json.dumps(list(m.keywords), ensure_ascii=False)
    row.extras_json = json.dumps(m.extras, ensure_ascii=False)
    row.updated_at = utcnow_iso()


async def delete(session: AsyncSession, user_id: str, kind: RegistryKind, name: str) -> None:
    row = await get_owned(session, user_id, kind, name)
    await session.execute(sa.delete(RegistryInstall).where(RegistryInstall.resource_id == row.id))
    await session.delete(row)
    await session.commit()
    _delete_package(user_id, kind, name)


async def set_installed(session: AsyncSession, user_id: str, kind: RegistryKind, name: str, on: bool) -> ResourceView:
    view = await get_visible(session, user_id, kind, name)
    if on and not view.installed:
        session.add(RegistryInstall(user_id=user_id, resource_id=view.row.id))
    elif not on and view.installed:
        await session.execute(
            sa.delete(RegistryInstall).where(
                RegistryInstall.user_id == user_id, RegistryInstall.resource_id == view.row.id
            )
        )
    await session.commit()
    return ResourceView(view.row, on)


async def list_installed(session: AsyncSession, user_id: str) -> list[RegistryResource]:
    rows = await session.exec(
        select(RegistryResource)
        .join(RegistryInstall, RegistryInstall.resource_id == RegistryResource.id)
        .where(RegistryInstall.user_id == user_id)
        .order_by(RegistryResource.kind, RegistryResource.name)
    )
    return rows.all()


def package_with_derived(kind: RegistryKind, row: RegistryResource) -> dict[str, bytes]:
    """分发用文件包:原文件 + 派生文件(DSL 的 main.py)。"""
    files = read_package(row.owner, kind, row.name)
    if kind.derive_files is not None:
        manifest = json.loads(files[kind.manifest])
        files = {**files, **kind.derive_files(files, manifest)}
    return files


__all__ = [
    "ArtifactError", "Conflict", "Forbidden", "NotFound", "ResourceView",
    "delete", "get_owned", "get_visible", "list_installed", "list_visible",
    "package_with_derived", "publish", "read_package", "set_installed",
]

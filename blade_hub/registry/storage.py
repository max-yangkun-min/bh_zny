"""资源存储:PG/SQLite 一行元数据 + 数据目录一个文件包目录。

目录:``<registry_data_dir>/<owner>/<kind>/<name>/``。

发布顺序(设计文档 §2.1):准入 → 文件包写到临时目录 → 行 flush(唯一约束当锁,
撞上即 409)→ commit → 原子交换目录。任何一步失败只清临时目录,旧版原地不动。
同一 (user, kind, name) 视图下只允许一个资源:个人资源不得与 builtin 同名。
内容未变(digest 相同)的覆盖不 bump ``updated_at``——ba 靠它判断是否重装。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import shutil
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from ..config import settings
from .kinds import RegistryKind
from .limits import LIMITS
from .models import BUILTIN_OWNER, RegistryInstall, RegistryResource, utcnow_iso
from .validate import ArtifactError, Manifest, validate_artifact

logger = logging.getLogger(__name__)


_locks: dict[tuple[str, str, str], asyncio.Lock] = {}
_lock_refs: dict[tuple[str, str, str], int] = {}


@contextlib.asynccontextmanager
async def _lock(owner: str, kind: RegistryKind, name: str):
    # ponytail: 进程内锁——盒子单进程;多副本共享数据目录时改 PG advisory lock。
    # 引用计数 + 无人等待即回收:锁表按 (owner,kind,name) 增长,不回收的话
    # 认证用户拿唯一名字反复提交(哪怕全被准入拒掉)也能无限撑大堆。
    key = (owner, kind.slug, name)
    lock = _locks.setdefault(key, asyncio.Lock())
    _lock_refs[key] = _lock_refs.get(key, 0) + 1
    try:
        async with lock:
            yield
    finally:
        remaining = _lock_refs[key] - 1
        if remaining:
            _lock_refs[key] = remaining
        else:
            _lock_refs.pop(key, None)
            _locks.pop(key, None)


def _kind_lock(owner: str, kind: RegistryKind):
    # 每人每类配额检查的串行点:name 用空串哨兵(合法资源名不可能为空)。
    # 外部 PG 没有配额约束,不同名字的并发 create 各拿各的名字锁,
    # count 全都看到旧值就能集体冲破上限。
    return _lock(owner, kind, "")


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


def _walk(base: Path):
    for p in sorted(base.rglob("*")):
        if p.is_file() and not p.is_symlink():
            yield p.relative_to(base).as_posix(), p


def read_package(owner: str, kind: RegistryKind, name: str) -> dict[str, bytes]:
    base = package_dir(owner, kind, name)
    if not base.is_dir():
        raise NotFound(name)
    return {rel: p.read_bytes() for rel, p in _walk(base)}


def list_package(owner: str, kind: RegistryKind, name: str) -> list[dict]:
    """只 stat 不读内容;``binary`` 看文件头 8 KiB。"""
    base = package_dir(owner, kind, name)
    if not base.is_dir():
        raise NotFound(name)
    out = []
    for rel, p in _walk(base):
        with p.open("rb") as fh:
            head = fh.read(8192)
        out.append({"path": rel, "size": p.stat().st_size, "binary": b"\0" in head})
    return out


def read_file(owner: str, kind: RegistryKind, name: str, path: str) -> bytes:
    base = package_dir(owner, kind, name).resolve()
    if not base.is_dir():
        raise NotFound(name)
    parts = path.split("/")
    # 段白名单与准入一致:绝对路径(空首段)、..、. 都进不来;pathlib 的 base / "/abs" 会逃逸
    if any(p in ("", ".", "..") for p in parts):
        raise NotFound(path)
    target = (base / path).resolve()
    if not target.is_relative_to(base) or not target.is_file() or target.is_symlink():
        raise NotFound(path)
    return target.read_bytes()


def digest(files: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for path in sorted(files):
        h.update(path.encode("utf-8") + b"\0" + files[path] + b"\0")
    return h.hexdigest()


def _stage(owner: str, kind: RegistryKind, name: str, files: dict[str, bytes]) -> Path:
    target = package_dir(owner, kind, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{name}.{uuid.uuid4().hex}.tmp"
    try:
        for rel, data in files.items():
            dest = tmp / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return tmp


def _swap_in_keep_old(tmp: Path, owner: str, kind: RegistryKind, name: str) -> Path | None:
    """换入新目录但保留旧目录(供提交失败时换回);返回旧目录路径,没有则 None。

    调用方在 commit 成功后自行删除旧目录;若在那之前崩溃,启动清理看到
    ``.old`` 且正式目录仍在,会把 ``.old`` 删掉,状态收敛。
    """
    target = package_dir(owner, kind, name)
    old = target.parent / f".{name}.{uuid.uuid4().hex}.old"
    had_old = target.exists()
    if had_old:
        os.replace(target, old)
    os.replace(tmp, target)
    return old if had_old else None


def _restore_old(old: Path | None, owner: str, kind: RegistryKind, name: str) -> None:
    """提交失败:丢掉刚换入的新目录,把旧目录(如有)换回去。"""
    target = package_dir(owner, kind, name)
    shutil.rmtree(target, ignore_errors=True)
    if old is not None and old.exists():
        os.replace(old, target)


def _delete_package(owner: str, kind: RegistryKind, name: str) -> None:
    shutil.rmtree(package_dir(owner, kind, name), ignore_errors=True)


async def read_locked(owner: str, kind: RegistryKind, name: str, fn):
    """与 publish/delete 同一把资源锁下执行只读文件操作。

    整包读(下载打包/单文件改前重读/文件列表)与覆盖发布的换目录并发时,会读到
    两个版本混拼的文件集,或对换走的路径 read_bytes 抛未处理的 FileNotFoundError。
    """
    async with _lock(owner, kind, name):
        return await asyncio.to_thread(fn)


def cleanup_stray_dirs() -> int:
    """启动时处理上次崩溃留下的 ``.<name>.<hex>.tmp|.old``:tmp 删;old 若正式目录已不在则换回。

    正式目录还在时的 ``.old`` **不在这里删**:那可能是"换目录后、提交前"崩溃留下的
    唯一旧版本,该由 ``reconcile_packages``(有 DB 会话)比对 digest 决定恢复还是丢弃。
    """
    root = _root()
    if not root.is_dir():
        return 0
    n = 0
    for p in root.glob("*/*/.*"):
        if not p.is_dir():
            continue
        if p.name.endswith(".tmp"):
            shutil.rmtree(p, ignore_errors=True)
            n += 1
        elif p.name.endswith(".old"):
            name = p.name[1:].split(".", 1)[0]
            target = p.parent / name
            if not target.exists():
                os.replace(p, target)
                n += 1
    return n


async def reconcile_packages(session: AsyncSession, kinds: dict[str, RegistryKind]) -> int:
    """启动对账:磁盘包内容必须与已提交的元数据一致(换目录先于提交的代价)。

    "换目录后、提交前"崩溃会留下 磁盘=新内容 / DB=旧 digest,下载与 /installed
    自相矛盾且不会自愈——逐行比对 digest,不一致时若有 digest 命中的 ``.old``
    就换回旧版,否则告警;收尾丢弃所有多余的 ``.old``。
    """
    rows = (await session.exec(select(RegistryResource))).all()
    fixed = 0
    for row in rows:
        kind = kinds.get(row.kind)
        if kind is None:
            continue
        target = package_dir(row.owner, kind, row.name)
        olds = [p for p in target.parent.glob(f".{row.name}.*.old") if p.is_dir()] if target.parent.is_dir() else []
        try:
            on_disk = digest(await asyncio.to_thread(read_package, row.owner, kind, row.name))
        except NotFound:
            on_disk = None
        if on_disk != row.digest:
            restored = False
            for old in olds:
                if digest(await asyncio.to_thread(_read_dir_files, old)) == row.digest:
                    shutil.rmtree(target, ignore_errors=True)
                    os.replace(old, target)
                    olds.remove(old)
                    fixed += 1
                    restored = True
                    break
            if not restored:
                logger.warning(
                    "资源 %s/%s/%s 磁盘内容与元数据不一致且无可恢复旧版,保持现状",
                    row.owner, row.kind, row.name,
                )
        for old in olds:
            shutil.rmtree(old, ignore_errors=True)
    return fixed


def _read_dir_files(base: Path) -> dict[str, bytes]:
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}


# ------------------------------------------------------------ 行 ----


@dataclass(frozen=True, slots=True)
class ResourceView:
    row: RegistryResource
    installed: bool

    @property
    def builtin(self) -> bool:
        return self.row.owner == BUILTIN_OWNER

    def summary(self, *, full: bool = False) -> dict:
        r = self.row
        extras = json.loads(r.extras_json)
        if not full:
            # 列表/同步端点逐条返回 summary:hook 的完整规则集可逼近 3 MiB,
            # 200 个 × 3 MiB 一次请求就能吃干 worker——重字段只在详情页给
            extras = {k: v for k, v in extras.items() if k != "rules"}
        return {
            "name": r.name,
            "display_name": r.display_name,
            "version": r.version,
            "description": r.description,
            "keywords": json.loads(r.keywords_json),
            "extras": extras,
            "builtin": self.builtin,
            "installed": self.installed,
            "updated_at": r.updated_at,
            "digest": r.digest,
        }


async def _installed_ids(session: AsyncSession, user_id: str) -> set[int]:
    rows = await session.exec(select(RegistryInstall.resource_id).where(RegistryInstall.user_id == user_id))
    return set(rows.all())


def _resolve(rows: list[RegistryResource], user_id: str) -> dict[str, RegistryResource]:
    """同名时个人优先(只可能来自 builtin 在用户建名之后才新增的情况)。"""
    out: dict[str, RegistryResource] = {}
    for r in sorted(rows, key=lambda r: (r.name, r.owner != user_id)):
        out.setdefault(r.name, r)
    return out


async def list_visible(session: AsyncSession, user_id: str, kind: RegistryKind) -> list[ResourceView]:
    rows = await session.exec(
        select(RegistryResource)
        .where(RegistryResource.kind == kind.slug)
        .where(RegistryResource.owner.in_([BUILTIN_OWNER, user_id]))
    )
    installed = await _installed_ids(session, user_id)
    return [ResourceView(r, r.id in installed) for r in _resolve(rows.all(), user_id).values()]


async def get_visible(session: AsyncSession, user_id: str, kind: RegistryKind, name: str) -> ResourceView:
    rows = await session.exec(
        select(RegistryResource)
        .where(RegistryResource.kind == kind.slug, RegistryResource.name == name)
        .where(RegistryResource.owner.in_([BUILTIN_OWNER, user_id]))
    )
    row = _resolve(rows.all(), user_id).get(name)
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
    # 配额锁在外、名字锁在内(全局固定顺序,别处只拿名字锁,无环):
    # 配额 count 与 create 的提交必须对同 owner 同 kind 串行。
    async with _kind_lock(owner, kind):
        async with _lock(owner, kind, name):
            return await _publish_locked(session, owner, kind, name, files, overwrite=overwrite)


async def remove_builtins_absent_from(
    session: AsyncSession, kinds: dict[str, RegistryKind], seeded: set[tuple[str, str]]
) -> int:
    """删掉不再随镜像发布的 builtin 行、其安装记录与包目录(seed 收尾调用)。"""
    rows = (
        await session.exec(select(RegistryResource).where(RegistryResource.owner == BUILTIN_OWNER))
    ).all()
    doomed: list[tuple[RegistryKind, str]] = []
    for row in rows:
        if (row.kind, row.name) in seeded or row.kind not in kinds:
            continue
        await session.execute(sa.delete(RegistryInstall).where(RegistryInstall.resource_id == row.id))
        await session.delete(row)
        doomed.append((kinds[row.kind], row.name))
    if doomed:
        # 先提交再删文件:反过来的话 commit 失败回滚后行还在,包目录却没了,
        # 这个还在跑的进程会一直服务一个列表/下载全 404 的幽灵 builtin
        await session.commit()
        for kind, name in doomed:
            await asyncio.to_thread(_delete_package, BUILTIN_OWNER, kind, name)
    return len(doomed)


async def purge_retired_kind(session: AsyncSession, slug: str) -> int:
    """删掉已下线资源类型的全部行、安装记录与数据目录(所有 owner);幂等,启动时调用。

    v2 的 workflows 已并入 skill 的 flows/,KINDS 里没有它之后这些行既不能列也不能删,
    留着只是孤儿。用 ORM 删,SQLite / PG 同一条路径。
    """
    rows = (await session.exec(select(RegistryResource).where(RegistryResource.kind == slug))).all()
    if rows:
        ids = [row.id for row in rows]
        await session.execute(sa.delete(RegistryInstall).where(RegistryInstall.resource_id.in_(ids)))
        await session.execute(sa.delete(RegistryResource).where(RegistryResource.kind == slug))
        await session.commit()
    # 先提交再删目录(同 remove_builtins_absent_from);没有行也清一遍,兜住上次提交后、删目录前崩溃
    root = _root()
    if root.is_dir():
        for owner_dir in root.iterdir():
            target = owner_dir / slug
            if owner_dir.is_dir() and target.is_dir() and not target.is_symlink():
                await asyncio.to_thread(shutil.rmtree, target, True)
    return len(rows)


async def replace_file(
    session: AsyncSession, user_id: str, kind: RegistryKind, name: str, path: str, content: bytes
) -> RegistryResource:
    """单文件替换:读包、改文件、整包重发,全程持同一把资源锁。

    锁若在读与发之间松开,两个并发编辑会基于同一快照各自整包覆盖,后发布者
    静默丢掉先到的修改;并发 delete 也可能在间隙提交后被 stale 的 overwrite 复活。
    """
    async with _lock(user_id, kind, name):
        row = await get_owned(session, user_id, kind, name)
        files = await asyncio.to_thread(read_package, row.owner, kind, row.name)
        files[path] = content
        return await _publish_locked(session, user_id, kind, row.name, files, overwrite=True)


async def _publish_locked(
    session: AsyncSession, owner: str, kind: RegistryKind, name: str, files: dict[str, bytes], *, overwrite: bool
) -> RegistryResource:
    # 准入、摘要、落盘都是 CPU/IO 重活,不占事件循环
    manifest, new_digest = await asyncio.to_thread(lambda: (validate_artifact(kind, files, name=name), digest(files)))
    rows = (
        await session.exec(
            select(RegistryResource).where(
                RegistryResource.kind == kind.slug,
                RegistryResource.name == name,
                RegistryResource.owner.in_([BUILTIN_OWNER, owner]),
            )
        )
    ).all()
    existing = next((r for r in rows if r.owner == owner), None)
    if existing is None and owner != BUILTIN_OWNER and any(r.owner == BUILTIN_OWNER for r in rows):
        raise Conflict(f"{name} 与内置资源同名,请换一个名字")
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

    if existing is not None and existing.digest == new_digest:
        # 内容没变:不动文件、不 bump updated_at。但要验磁盘真实内容——启动对账
        # 遇到"digest 不符且无旧版可恢复"会保持现状,此时重发同样的字节必须能修复,
        # 只看目录存在会让已知好的重发(含每次启动的 builtin seed)静默跳过坏包。
        try:
            on_disk = digest(await asyncio.to_thread(read_package, owner, kind, name))
        except NotFound:
            on_disk = None
        if on_disk == new_digest:
            return existing

    tmp = await asyncio.to_thread(_stage, owner, kind, name, files)
    row = existing or RegistryResource(owner=owner, kind=kind.slug, name=name)
    _apply_manifest(row, manifest, new_digest)
    session.add(row)
    # 先换目录再提交元数据:反过来的话,commit 之后 swap 前崩溃会留下
    # "行已可见/新 digest 已广告,包目录却缺失/还是旧文件"的状态,而启动清理
    # 只会删掉残留 .tmp,不一致就永久化了。swap 先行的崩溃窗口(文件新、行旧)
    # 是自愈的:digest 不命中,下次 publish 会重新落盘。提交失败则把旧目录换回。
    old_keep = await asyncio.to_thread(_swap_in_keep_old, tmp, owner, kind, name)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        await asyncio.to_thread(_restore_old, old_keep, owner, kind, name)
        raise Conflict(f"{name} 已存在") from exc
    except BaseException:
        await session.rollback()
        await asyncio.to_thread(_restore_old, old_keep, owner, kind, name)
        raise
    if old_keep is not None:
        await asyncio.to_thread(shutil.rmtree, old_keep, ignore_errors=True)
    await session.refresh(row)
    return row


def _apply_manifest(row: RegistryResource, m: Manifest, content_digest: str) -> None:
    row.display_name = m.display_name
    row.version = m.version
    row.description = m.description
    row.keywords_json = json.dumps(list(m.keywords), ensure_ascii=False)
    row.extras_json = json.dumps(m.extras, ensure_ascii=False)
    row.digest = content_digest
    row.updated_at = utcnow_iso()


async def delete(session: AsyncSession, user_id: str, kind: RegistryKind, name: str) -> None:
    async with _lock(user_id, kind, name):
        row = await get_owned(session, user_id, kind, name)
        await session.execute(sa.delete(RegistryInstall).where(RegistryInstall.resource_id == row.id))
        await session.delete(row)
        await session.commit()
        await asyncio.to_thread(_delete_package, user_id, kind, name)


async def set_installed(session: AsyncSession, user_id: str, kind: RegistryKind, name: str, on: bool) -> ResourceView:
    # IntegrityError 有两种来源,语义相反:并发 install 撞唯一约束 = 幂等成功;
    # 并发 delete 抢先提交导致外键失败 = 资源已不存在(get_visible 抛 NotFound → 404)。
    # 不解析约束名(跨 sqlite/PG 不可移植):回滚后重读现状——已是目标状态直接返回,
    # 不是(如同名资源删后重建成新行)就再试一次变更,不能只回一个假 204。
    for _ in range(2):
        view = await get_visible(session, user_id, kind, name)
        if view.installed == on:
            return view
        if on:
            session.add(RegistryInstall(user_id=user_id, resource_id=view.row.id))
        else:
            await session.execute(
                sa.delete(RegistryInstall).where(
                    RegistryInstall.user_id == user_id, RegistryInstall.resource_id == view.row.id
                )
            )
        try:
            await session.commit()
            return ResourceView(view.row, on)
        except IntegrityError:
            await session.rollback()
    view = await get_visible(session, user_id, kind, name)
    return view


async def list_installed(session: AsyncSession, user_id: str) -> list[RegistryResource]:
    """已安装且仍是该用户视图里解析到的那一个(同名时个人优先,builtin 的安装被遮蔽)。"""
    rows = (
        await session.exec(
            select(RegistryResource)
            .join(RegistryInstall, RegistryInstall.resource_id == RegistryResource.id)
            .where(RegistryInstall.user_id == user_id)
        )
    ).all()
    by_kind: dict[str, list[RegistryResource]] = {}
    for r in rows:
        by_kind.setdefault(r.kind, []).append(r)
    out: list[RegistryResource] = []
    for kind_rows in by_kind.values():
        out.extend(_resolve(kind_rows, user_id).values())
    return sorted(out, key=lambda r: (r.kind, r.name))


def pack_spooled(kind: RegistryKind, row: RegistryResource):
    """打包到 SpooledTemporaryFile:zip 逐文件从磁盘直写,不在内存同时持有
    整包 dict + 整个 zip(200 MiB 包并发下载能把 worker 吃干)。超过阈值自动落盘。
    """
    base = package_dir(row.owner, kind, row.name)
    if not base.is_dir():
        raise NotFound(row.name)
    spool = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    with zipfile.ZipFile(spool, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, p in _walk(base):
            zf.write(p, arcname=rel)
    spool.seek(0)
    return spool


__all__ = [
    "ArtifactError", "Conflict", "Forbidden", "NotFound", "ResourceView",
    "cleanup_stray_dirs", "delete", "digest", "get_owned", "get_visible", "list_installed",
    "list_package", "list_visible", "publish", "purge_retired_kind", "read_file",
    "read_package", "set_installed",
]

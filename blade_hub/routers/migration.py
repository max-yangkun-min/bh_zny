"""旧版（V1）数据迁移 API——供前端「旧版数据迁移」面板调用。

新模型（2026-06-15 重构）:不再依赖部署期挂载 `/legacy`。改成——
  1. 用户在【还活着的】老盒子上跑 `scripts/backup_v1_bh.sh` 备份出 `bh-backup-*.tar.gz`;
  2. 在新版 BH 的「旧版数据迁移」面板把这个包**拖进来上传**;
  3. 后端解包 → 组装成 scanner 认得的 legacy 布局 → 扫描识别 skill/resource 让用户勾选迁移。

入口在 gitea 模式下**常驻**，无需任何配置（数据源完全来自页面上传）。所有写操作要求
已登录且 Gitea 凭证就绪（require_skills_write）。
"""

from __future__ import annotations

import logging
import shutil
import sqlite3
import tarfile
import uuid
import zipfile
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlmodel.ext.asyncio.session import AsyncSession

from ..config import settings
from ..database import get_session
from ..gitea import service as gitea_service
from ..migration import executor, generation, ledger
from ..migration.scanner import LegacyCatalog, LegacySkill, scan_legacy
from .skills import SkillsAccess, require_skills_write

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/migration", tags=["migration"])

_MAX_UPLOAD_BYTES = 1024 * 1024 * 1024  # 上传(压缩后)上限 1 GB
_MAX_EXTRACTED_BYTES = 5 * 1024 * 1024 * 1024  # 解压后上限 5 GB(挡压缩炸弹)
_MAX_EXTRACTED_FILES = 200_000  # 解压文件数上限(挡海量小文件炸弹)
_CHUNK = 1 << 20


def _auth_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(settings.auth_db_path, timeout=10)
    conn.execute("PRAGMA busy_timeout=5000")
    ledger.ensure_ledger_table(conn)
    return conn


def _uploads_base() -> Path:
    # 上传解包落在 data 目录下（与 auth.db 同级），按 user 隔离。
    return Path(settings.auth_db_path).resolve().parent / "migration_uploads"


def _user_dir(user_id: str, upload_id: str) -> Path:
    safe = "".join(c for c in upload_id if c.isalnum())  # 防路径穿越
    return _uploads_base() / user_id / safe


_UPLOAD_TTL_SECONDS = 2 * 60 * 60  # 解包目录含明文凭据,过期即清


def _sweep_stale_uploads() -> None:
    """删掉 mtime 超过 TTL 的上传解包目录(跨所有用户)。解包目录含 tool_registry.db /
    resources-api.json 的明文凭据,不能久留（Codex P2 r10）。"""
    base = _uploads_base()
    if not base.is_dir():
        return
    import time

    cutoff = time.time() - _UPLOAD_TTL_SECONDS
    for user_root in base.iterdir():
        if not user_root.is_dir():
            continue
        for up in user_root.iterdir():
            try:
                if up.is_dir() and up.stat().st_mtime < cutoff:
                    shutil.rmtree(up, ignore_errors=True)
            except OSError:
                pass


# --------------------------------------------------------------------------- #
# 响应模型
# --------------------------------------------------------------------------- #
class SkillItem(BaseModel):
    item_key: str
    skill_name: str
    display_name: str
    description: str
    source: str
    old_owner_id: str | None
    identified_by: str
    latest_version: str | None
    version_count: int
    size_bytes: int
    conflict: bool
    migrated: bool


class ResourceItem(BaseModel):
    item_key: str
    type: str
    subtype: str
    name: str
    description: str
    has_secret: bool
    migrated: bool


class ScanResponse(BaseModel):
    upload_id: str | None  # 本次上传的句柄；后续 scan/run 带回以定位解包目录
    skills: list[SkillItem]
    resources: list[ResourceItem]
    warnings: list[str]


class StatusResponse(BaseModel):
    data_generation: int | None
    done: int
    skipped: int
    failed: int


class RunRequest(BaseModel):
    upload_id: str | None = None
    skill_keys: list[str] = []
    resource_ids: list[int] = []


class RunResponse(BaseModel):
    results: list[dict]
    done: int
    skipped: int
    failed: int


# --------------------------------------------------------------------------- #
# 解包 + 组装 legacy 布局
# --------------------------------------------------------------------------- #
def _find_dir(root: Path, name: str) -> Path | None:
    """在 root 下浅查名为 name 的目录（备份包顶层通常是 bh-backup-xxx/）。"""
    if (root / name).is_dir():
        return root / name
    for d in sorted(root.glob(f"*/{name}")):
        if d.is_dir():
            return d
    # 兜底:深一点找
    for d in root.rglob(name):
        if d.is_dir():
            return d
    return None


def _assemble_legacy(extracted: Path, dest: Path) -> Path:
    """把 backup 的 app-data/ + data/ 合并成 scanner 认得的 legacy 根。

    scanner 期望根下有:{org}/skills、users/、auth.db、tool_registry.db、SHA256SUMS、
    skill_flags.json。backup 把它们分散在 app-data/(auth.db/tool_registry.db/users) 和
    data/(org 内容 + 清单)两处,这里合到一处。
    """
    dest.mkdir(parents=True, exist_ok=True)
    data_root = _find_dir(extracted, "data")
    app_data = _find_dir(extracted, "app-data")

    def _merge_non_db(src: Path | None) -> None:
        # 复制 src 下除 DB 家族外的一切(org skill 目录、users/、SHA256SUMS、清单…)。
        # DB 家族(auth.db/tool_registry.db 及其 -wal/-shm)单独 checkpoint 处理。
        if not src:
            return
        for child in sorted(src.iterdir()):
            if _is_db_family(child.name):
                continue
            target = dest / child.name
            if child.is_dir():
                shutil.copytree(child, target, dirs_exist_ok=True, symlinks=False)
            else:
                shutil.copy2(child, target)

    # data/ 打底,app-data/ 覆盖。两侧的 org skill 目录、users/ 都会被并进来——
    # 旧版 skill 内容可能落在 /data 或 /app/data,两处都收（Codex P2 r3）。
    _merge_non_db(data_root)
    _merge_non_db(app_data)

    # DB 家族:app-data 优先(默认位置),否则 data_root(AUTH_DB_PATH=/data 变体);
    # 两种来源都 checkpoint 折叠 WAL,免得 immutable 扫描漏读 -wal 里的已提交行（Codex P2 r3）。
    for name in ("auth.db", "tool_registry.db"):
        src = app_data if (app_data and (app_data / name).is_file()) else data_root
        if src and (src / name).is_file():
            _copy_db_with_wal(src, name, dest)

    # resources-api.json（备份根下，免鉴权 API 兜底导出）——DB 缺失/为空时的后备数据源
    for cand in (extracted / "resources-api.json", *extracted.glob("*/resources-api.json")):
        if cand.is_file():
            shutil.copy2(cand, dest / "resources-api.json")
            break

    return dest


def _is_db_family(name: str) -> bool:
    return name.startswith("auth.db") or name.startswith("tool_registry.db")


def _copy_db_with_wal(src_dir: Path, name: str, dest_dir: Path) -> None:
    """复制 sqlite 主库 + `-wal`/`-shm`，并把 WAL 折叠进主库。

    从运行中的旧容器备份时，已提交的行可能只在 `*-wal` 里；而扫描器以 `immutable=1`
    打开会忽略 sidecar。这里连 sidecar 一起复制，再 checkpoint(TRUNCATE) 把 WAL 落进
    主库，使主库自包含，扫描器即可读到全部数据（Codex P1）。
    """
    main = src_dir / name
    if not main.is_file():
        return
    for suffix in ("", "-wal", "-shm"):
        f = src_dir / (name + suffix)
        if f.is_file():
            shutil.copy2(f, dest_dir / (name + suffix))
    try:
        conn = sqlite3.connect(str(dest_dir / name))
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.commit()
        conn.close()
    except sqlite3.Error as exc:
        logger.warning("checkpoint %s 失败（主库可能已自包含）: %s", name, exc)


async def _save_upload(file: UploadFile, dest_archive: Path) -> None:
    size = 0
    with open(dest_archive, "wb") as out:
        while True:
            chunk = await file.read(_CHUNK)
            if not chunk:
                break
            size += len(chunk)
            if size > _MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="上传包过大（>1GB）")
            out.write(chunk)
    if size == 0:
        raise HTTPException(status_code=400, detail="上传为空")


def _check_extract_quota(total_bytes: int, file_count: int) -> None:
    """解包前按【解压后】体积/文件数设限,挡 tar/zip 炸弹(压缩包小、解开巨大)。"""
    if total_bytes > _MAX_EXTRACTED_BYTES:
        raise HTTPException(status_code=413, detail="解包后体积超限（疑似压缩炸弹）")
    if file_count > _MAX_EXTRACTED_FILES:
        raise HTTPException(status_code=413, detail="解包文件数超限（疑似压缩炸弹）")


def _extract(archive: Path, into: Path) -> None:
    into.mkdir(parents=True, exist_ok=True)
    # 按【内容】判别,不依赖文件名(上传已统一存成 upload.bin)。
    # tarfile.is_tarfile / open 自动识别 gz/bz2/xz/裸 tar。
    try:
        if tarfile.is_tarfile(archive):
            with tarfile.open(archive) as tf:
                members = tf.getmembers()  # 读 header 即得声明大小,不解压
                _check_extract_quota(
                    sum(m.size for m in members if m.isreg()), len(members)
                )
                tf.extractall(into, filter="data")  # data 过滤器挡路径穿越/特殊文件
            return
    except tarfile.TarError as exc:
        raise HTTPException(status_code=400, detail=f"tar 解包失败:{exc}")
    if zipfile.is_zipfile(archive):
        try:
            with zipfile.ZipFile(archive) as zf:
                infos = zf.infolist()
                _check_extract_quota(sum(i.file_size for i in infos), len(infos))
                for m in zf.namelist():
                    if m.startswith("/") or ".." in Path(m).parts:
                        raise HTTPException(status_code=400, detail="压缩包内路径非法")
                zf.extractall(into)
            return
        except zipfile.BadZipFile as exc:
            raise HTTPException(status_code=400, detail=f"zip 解包失败:{exc}")
    raise HTTPException(status_code=400, detail="无法识别的压缩包（支持 tar / tar.gz / tgz / zip）")


# --------------------------------------------------------------------------- #
# 扫描结果组装（上传源 / 挂载源共用）
# --------------------------------------------------------------------------- #
async def _build_scan(
    access: SkillsAccess, legacy_root: str | Path, upload_id: str | None
) -> ScanResponse:
    catalog: LegacyCatalog = scan_legacy(legacy_root)
    conn = _auth_conn()
    try:
        skill_items: list[SkillItem] = []
        for s in catalog.skills:
            skill_items.append(
                SkillItem(
                    item_key=s.item_key, skill_name=s.skill_name,
                    display_name=s.display_name, description=s.description,
                    source=s.source, old_owner_id=s.old_owner_id,
                    identified_by=s.identified_by, latest_version=s.latest_version,
                    version_count=s.version_count, size_bytes=s.size_bytes,
                    conflict=await _has_conflict(access, s),
                    migrated=ledger.is_done(
                        conn, generation_from=1, generation_to=2, item_kind="skill",
                        item_key=s.ledger_key, target_owner=access.gitea_username,  # 与 executor 一致
                    ),
                )
            )
        res_owner = access.user.id
        resource_items = [
            ResourceItem(
                item_key=r.item_key, type=r.type, subtype=r.subtype, name=r.name,
                description=r.description, has_secret=_has_secret(r.secrets_json),
                migrated=ledger.is_terminal(
                    conn, generation_from=1, generation_to=2, item_kind="resource",
                    item_key=r.ledger_key, target_owner=res_owner,  # done 或 skipped 都视为已处理
                ),
            )
            for r in catalog.resources
        ]
    finally:
        conn.close()
    return ScanResponse(
        upload_id=upload_id, skills=skill_items, resources=resource_items,
        warnings=catalog.warnings,
    )


def _resolve_legacy_root(upload_id: str | None, user_id: str) -> Path:
    """定位本次上传解包后的 legacy 根。没有 upload_id 或已过期 → 报错要求重新上传。"""
    if not upload_id:
        raise HTTPException(status_code=400, detail="请先上传旧版备份包（bh-backup-*.tar.gz）")
    root = _user_dir(user_id, upload_id) / "legacy"
    if not root.is_dir():
        raise HTTPException(status_code=404, detail="上传已过期或不存在,请重新上传备份包")
    return root


# --------------------------------------------------------------------------- #
# 端点
# --------------------------------------------------------------------------- #
@router.get("/status", response_model=StatusResponse)
async def migration_status():
    conn = _auth_conn()
    try:
        gen = generation.read_generation(conn)
        entries = ledger.list_entries(conn)
    finally:
        conn.close()
    return StatusResponse(
        data_generation=gen,
        done=sum(1 for e in entries if e.status == ledger.STATUS_DONE),
        skipped=sum(1 for e in entries if e.status == ledger.STATUS_SKIPPED),
        failed=sum(1 for e in entries if e.status == ledger.STATUS_FAILED),
    )


@router.post("/upload", response_model=ScanResponse)
async def migration_upload(
    file: UploadFile = File(...),
    access: SkillsAccess = Depends(require_skills_write),
):
    """接收 backup_v1_bh.sh 产出的 bh-backup-*.tar.gz,解包 + 组装 + 扫描,直接返回清单。"""
    _sweep_stale_uploads()  # 顺手清掉所有用户的过期上传(含明文凭据,别久留)
    upload_id = uuid.uuid4().hex[:12]
    base = _user_dir(access.user.id, upload_id)
    # 清掉该用户的旧上传,只留这次(省盘 + 防串)
    user_root = base.parent
    if user_root.is_dir():
        for old in user_root.iterdir():
            if old.is_dir():
                shutil.rmtree(old, ignore_errors=True)
    base.mkdir(parents=True, exist_ok=True)
    archive = base / "upload.bin"
    try:
        await _save_upload(file, archive)
        _extract(archive, base / "extracted")
        legacy = _assemble_legacy(base / "extracted", base / "legacy")
        archive.unlink(missing_ok=True)  # 原包占盘,解完即删
        shutil.rmtree(base / "extracted", ignore_errors=True)
        return await _build_scan(access, legacy, upload_id)
    except HTTPException:
        shutil.rmtree(base, ignore_errors=True)
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("上传处理失败")
        shutil.rmtree(base, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"上传处理失败:{exc}")


@router.get("/scan", response_model=ScanResponse)
async def migration_scan(
    upload_id: str | None = Query(None),
    access: SkillsAccess = Depends(require_skills_write),
):
    """重扫已上传的来源（迁移后刷新 migrated/conflict 标记）。"""
    root = _resolve_legacy_root(upload_id, access.user.id)
    return await _build_scan(access, root, upload_id)


@router.delete("/upload/{upload_id}", status_code=204)
async def migration_delete_upload(
    upload_id: str,
    access: SkillsAccess = Depends(require_skills_write),
):
    """删除本次上传的解包目录(含明文凭据)。前端关闭面板/换包时调,用完即清。"""
    shutil.rmtree(_user_dir(access.user.id, upload_id), ignore_errors=True)


@router.post("/run", response_model=RunResponse)
async def migration_run(
    body: RunRequest,
    access: SkillsAccess = Depends(require_skills_write),
    session: AsyncSession = Depends(get_session),
):
    root = _resolve_legacy_root(body.upload_id, access.user.id)
    catalog = scan_legacy(root)
    skills_by_key = {s.item_key: s for s in catalog.skills}
    res_by_id = {r.old_id: r for r in catalog.resources}

    conn = _auth_conn()
    results: list[executor.ItemResult] = []
    # 批内拼音 slug 撞车检测:两个不同中文名可能转出同一 slug → 同一目标 repo。
    claimed_slugs: dict[str, str] = {}
    try:
        for key in body.skill_keys:
            sk = skills_by_key.get(key)
            if sk is None:
                results.append(executor.ItemResult("skill", key, "failed", "扫描中未找到该条目"))
                continue
            slug = gitea_service.pinyin_slug(sk.display_name)
            if slug in claimed_slugs:
                results.append(executor.ItemResult(
                    "skill", key, "failed",
                    f"与本次所选的「{claimed_slugs[slug]}」拼音同名(slug={slug})，请改中文名后单独迁移",
                ))
                continue
            claimed_slugs[slug] = sk.display_name
            results.append(await executor.migrate_skill(access, sk, conn))
        for rid in body.resource_ids:
            r = res_by_id.get(rid)
            if r is None:
                results.append(executor.ItemResult("resource", f"resource:{rid}", "failed", "未找到"))
                continue
            results.append(await executor.migrate_resource(
                session, r, owner_user_id=access.user.id, conn=conn
            ))
    finally:
        conn.close()
    return RunResponse(
        results=[r.__dict__ for r in results],
        done=sum(1 for r in results if r.status == "done"),
        skipped=sum(1 for r in results if r.status == "skipped"),
        failed=sum(1 for r in results if r.status == "failed"),
    )


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
async def _has_conflict(access: SkillsAccess, skill: LegacySkill) -> bool:
    repo_name = gitea_service.to_gitea_repo(gitea_service.pinyin_slug(skill.display_name))
    try:
        existing = await access.client.get_repo(
            access.gitea_username, repo_name, token=access.token
        )
    except Exception:  # noqa: BLE001
        return False
    return existing is not None


def _has_secret(secrets_json: str | None) -> bool:
    if not secrets_json:
        return False
    try:
        import json

        data = json.loads(secrets_json)
        return isinstance(data, dict) and len(data) > 0
    except json.JSONDecodeError:
        return False

"""迁移执行器——把扫描出的 V1 条目灌进 V2（Gitea + resources.db）。

归属（按拍板的简化）：不按老 owner 还原，一律归到**当前登录用户**——
  - skill push 进当前用户的 Gitea personal namespace（owner = gitea_username）
  - resource 写进 resources.db，owner_user_id = 当前 user_id

幂等 / 续跑：每个条目落 migration_ledger（done/skipped/failed），重跑只补未完成；
命中当前用户 namespace 同名 repo → 跳过（不覆盖用户在新版已建的同名 skill）。
版本：只推 latest（不回放多版本 commit）。secret：明文转写（split_secrets 会按
新系统约定再分流到 secrets_json）。
"""

from __future__ import annotations

import io
import json
import logging
import sqlite3
import zipfile
from dataclasses import dataclass
from pathlib import Path

from ..gitea import service as gitea_service
from ..gitea.errors import GiteaError
from . import ledger
from .scanner import LegacyResource, LegacySkill

logger = logging.getLogger(__name__)

# 这是 V1→V2 迁移（仅记账用；与 generation.CURRENT_GENERATION 对齐）。
_GEN_FROM = 1
_GEN_TO = 2

# 单个 skill 打包上限——在写进内存 zip 之前就拦,别等 unpack_skill_zip 才拒（Codex P2 r8）。
_MAX_SKILL_BYTES = 200 * 1024 * 1024  # 200 MB(skill 内容本应是 KB~MB 级,给足余量)
_MAX_SKILL_FILES = 50_000


class SkillTooLarge(Exception):
    """skill 目录超过打包上限。"""


@dataclass
class ItemResult:
    item_kind: str
    item_key: str
    status: str  # done | skipped | failed
    detail: str = ""


# --------------------------------------------------------------------------- #
# zip 打包：把 latest 版本目录打成 unpack_skill_zip 认得的 zip
# --------------------------------------------------------------------------- #
def build_zip_from_dir(latest_dir: str | Path) -> bytes:
    root = Path(latest_dir)
    buf = io.BytesIO()
    total, count = 0, 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(root.rglob("*")):
            if p.is_symlink() or not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            if rel.startswith(".") or "/._" in rel or rel.startswith("._"):
                continue
            # 边走边卡上限,避免把超大目录全读进内存才被 unpack 拒掉。
            count += 1
            try:
                total += p.stat().st_size
            except OSError:
                pass
            if total > _MAX_SKILL_BYTES or count > _MAX_SKILL_FILES:
                raise SkillTooLarge(
                    f"skill 内容超限（>{_MAX_SKILL_BYTES // 1024 // 1024}MB 或 "
                    f">{_MAX_SKILL_FILES} 文件），跳过"
                )
            zf.write(p, rel)
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# 单 skill 迁移
# --------------------------------------------------------------------------- #
async def migrate_skill(access, skill: LegacySkill, conn: sqlite3.Connection) -> ItemResult:
    """把一个 V1 skill push 进当前用户 namespace。access = SkillsAccess（带 PAT）。"""
    # 延迟导入避免 router ↔ executor 循环。
    from ..routers.skills import _rollback_repo, _sync_skill_to_branch

    owner = access.gitea_username
    kind, key = "skill", skill.item_key  # key 供返回结果（前端按 item_key 匹配）
    lkey = skill.ledger_key  # ledger 用目标 slug 身份,跨上传/跨盒子稳定

    if ledger.is_done(
        conn, generation_from=_GEN_FROM, generation_to=_GEN_TO,
        item_kind=kind, item_key=lkey, target_owner=owner,
    ):
        return ItemResult(kind, key, ledger.STATUS_SKIPPED, "已迁移过")

    slug = gitea_service.pinyin_slug(skill.display_name)
    repo_name = gitea_service.to_gitea_repo(slug)

    # 冲突：当前用户 namespace 已有同名 repo → 跳过，不覆盖。
    existing = await access.client.get_repo(owner, repo_name, token=access.token)
    if existing is not None:
        ledger.record(
            conn, generation_from=_GEN_FROM, generation_to=_GEN_TO,
            item_kind=kind, item_key=lkey, target_owner=owner,
            status=ledger.STATUS_SKIPPED, detail="目标已存在同名 skill",
        )
        return ItemResult(kind, key, ledger.STATUS_SKIPPED, "目标已存在同名 skill")

    try:
        zip_bytes = build_zip_from_dir(skill.latest_dir)
        blurb = " ".join((skill.description or "").split())
        repo_description = f"{skill.display_name}\n{blurb}" if blurb else skill.display_name
        try:
            await access.client.create_user_repo(
                repo_name, token=access.token, description=repo_description, auto_init=True,
            )
        except GiteaError as exc:
            # 409/422 = 并发/重复点击下别的请求刚建好同名 repo——这是"已存在"，
            # 按 skipped 处理（不覆盖、也不误报 failed），保证重复点击幂等。
            if exc.status_code in (409, 422):
                ledger.record(
                    conn, generation_from=_GEN_FROM, generation_to=_GEN_TO,
                    item_kind=kind, item_key=lkey, target_owner=owner,
                    status=ledger.STATUS_SKIPPED, detail="目标已存在同名 skill",
                )
                return ItemResult(kind, key, ledger.STATUS_SKIPPED, "目标已存在同名 skill")
            raise
        try:
            await _sync_skill_to_branch(
                access, org=owner, repo_name=repo_name, zip_bytes=zip_bytes,
                branch="main", message="migrate legacy skill",
            )
        except Exception:
            await _rollback_repo(access, owner, repo_name)
            raise
        try:
            await access.client.star_repo(owner, repo_name, token=access.token)
        except GiteaError:
            logger.warning("迁移后 auto-star 失败 %s/%s", owner, repo_name)
    except Exception as exc:  # noqa: BLE001 — 单条失败不该中断整批
        logger.exception("迁移 skill 失败 %s", key)
        ledger.record(
            conn, generation_from=_GEN_FROM, generation_to=_GEN_TO,
            item_kind=kind, item_key=lkey, target_owner=owner,
            status=ledger.STATUS_FAILED, detail=str(exc)[:300],
        )
        return ItemResult(kind, key, ledger.STATUS_FAILED, str(exc)[:300])

    ledger.record(
        conn, generation_from=_GEN_FROM, generation_to=_GEN_TO,
        item_kind=kind, item_key=lkey, target_owner=owner,
        status=ledger.STATUS_DONE, detail=f"{owner}/{slug}",
    )
    return ItemResult(kind, key, ledger.STATUS_DONE, f"{owner}/{slug}")


# --------------------------------------------------------------------------- #
# 单 resource 迁移
# --------------------------------------------------------------------------- #
async def migrate_resource(
    session, resource: LegacyResource, *, owner_user_id: str, conn: sqlite3.Connection
) -> ItemResult:
    from ..resource_service import create_resource

    kind, key = "resource", resource.item_key  # key 用于返回结果（前端按 item_key 匹配）
    lkey = resource.ledger_key  # ledger 用内容身份键,跨上传/跨盒子稳定
    # 终态(done 或 skipped/已存在)都不再重试,避免反复 create→IntegrityError（Codex P2 r4）
    if ledger.is_terminal(
        conn, generation_from=_GEN_FROM, generation_to=_GEN_TO,
        item_kind=kind, item_key=lkey, target_owner=owner_user_id,
    ):
        return ItemResult(kind, key, ledger.STATUS_SKIPPED, "已处理过（已迁移或目标已存在）")

    # 旧库 config/secrets 分两列；合并后交给 create_resource，split_secrets 会按
    # 新系统约定重新分流（secret 仍明文存 secrets_json，前端遮显即可）。
    try:
        config = json.loads(resource.config_json or "{}")
        secrets = json.loads(resource.secrets_json or "{}")
    except json.JSONDecodeError:
        config, secrets = {}, {}
    merged = {**(config if isinstance(config, dict) else {}),
              **(secrets if isinstance(secrets, dict) else {})}
    tags = [t for t in (resource.tags or "").split(",") if t.strip()]

    try:
        await create_resource(
            resource.type, resource.subtype, resource.driver or None,
            resource.name, resource.description, tags, merged, session,
            owner_user_id=owner_user_id,
        )
    except ValueError as exc:  # 同名已存在
        ledger.record(
            conn, generation_from=_GEN_FROM, generation_to=_GEN_TO,
            item_kind=kind, item_key=lkey, target_owner=owner_user_id,
            status=ledger.STATUS_SKIPPED, detail="目标已存在同名 resource",
        )
        return ItemResult(kind, key, ledger.STATUS_SKIPPED, "目标已存在同名 resource")
    except Exception as exc:  # noqa: BLE001
        logger.exception("迁移 resource 失败 %s", key)
        ledger.record(
            conn, generation_from=_GEN_FROM, generation_to=_GEN_TO,
            item_kind=kind, item_key=lkey, target_owner=owner_user_id,
            status=ledger.STATUS_FAILED, detail=str(exc)[:300],
        )
        return ItemResult(kind, key, ledger.STATUS_FAILED, str(exc)[:300])

    ledger.record(
        conn, generation_from=_GEN_FROM, generation_to=_GEN_TO,
        item_kind=kind, item_key=lkey, target_owner=owner_user_id,
        status=ledger.STATUS_DONE, detail=resource.name,
    )
    return ItemResult(kind, key, ledger.STATUS_DONE, resource.name)

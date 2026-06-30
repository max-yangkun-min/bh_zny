r"""legacy（数据架构 V1）扫描器——从只读挂载的旧数据目录产出"可迁移条目"目录。

V1 盘面布局（关键现实，见 docs/legacy-data-migration-and-generation.md）：
    {legacy}/{org}/skills/{name}/versions/{ver}/SKILL.md (+ metadata.json)
    {legacy}/users/{user_id}/skills/{name}/versions/{ver}/...   ← 私有 skill
    {legacy}/SHA256SUMS        —— bd 播种时生成的预置内容校验清单（宿主盘，持久）
    {legacy}/skill_flags.json  —— bd 预置/锁定标签（preinstalled / uninstall_disabled）
    {legacy}/auth.db           —— 旧 auth.db，含 skill_ownership（**容器临时层，默认已丢**）
    {legacy}/tool_registry.db  —— 旧 resource 库（**同样默认已丢**；活时走 API 抢救）

「用户 skill vs 预置」的识别——两条独立信号，按可靠性排序：
  1. auth.db.skill_ownership 有 owner 行 → 用户 skill（最权威，但 auth.db 默认丢）
  2. **不在 SHA256SUMS / skill_flags 预置清单里 → 用户 skill**（宿主盘信号，能扛容器焚毁）
auth.db 在 V1 部署里落在没挂出来的 /app/data，客户重建容器即焚——所以**现实里主要靠
信号 2（SHA256SUMS 差集）**。bd 的 SHA256SUMS 列了每个预置文件的 hash，凡是用户后来
发布进共享 org 的 skill 都不在里面 = 增量 = 用户的。

Skill 集合 = A ∪ B \ C：
  A  users/* 下全部（私有 skill；按拍板不按人过滤，全展示给当前登录用户自选）
  B  共享 org 下被判为"用户 skill"的（owner 行 或 不在预置清单）
  C（排除）共享 org 下的预置（有预置清单时＝在清单内；只有 auth.db 时＝无 owner 行）

Resource 集合：tool_registry.db.resources（若 /legacy 里有；默认无——resource 只能趁
旧服务活着用免鉴权 API 抢救，见 scripts/rescue_v1_resources.py）。

两个信号都没有（既无 auth.db 又无 SHA256SUMS/flags）时，共享 org 无法区分用户/预置，
整体跳过并告警。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from ..gitea.service import parse_skill_md_text, pinyin_slug

logger = logging.getLogger(__name__)

# 顶层目录里这些不是 org（用户私有空间单独走 users/ 分支；其余是 srd 项目噪声）。
_NON_ORG_DIRS = {"users", ".git", ".github", "__pycache__"}


@dataclass
class LegacySkill:
    """一个可迁移的 V1 skill。"""

    org: str  # 旧 org 名；"users/<id>" 走 source=user
    skill_name: str
    source: str  # "user" | "shared_org"
    old_owner_id: str | None  # users/ 来源=目录名；shared_org 有 owner 行时=owner_user_id；否则 None
    display_name: str
    description: str
    latest_version: str | None
    version_count: int
    size_bytes: int
    latest_dir: str  # latest 版本目录的绝对路径，迁移执行器据此打包
    # 这条 skill 被判为"用户的"依据，供前端展示可信度：
    #   "user_dir"            users/ 私有空间（最确定）
    #   "ownership_row"       auth.db.skill_ownership 有 owner 行
    #   "not_in_seed_manifest" 不在 SHA256SUMS/skill_flags 预置清单（auth.db 已丢时的主路径）
    identified_by: str = "user_dir"

    @property
    def item_key(self) -> str:
        # 前端按这个选条目；仅在单次上传内唯一（旧路径 org/skill_name）。
        return f"{self.org}/{self.skill_name}"

    @property
    def ledger_key(self) -> str:
        # ledger 用「迁移目标身份」=目标 repo 的 slug,跨上传/跨盒子稳定。不能用旧路径——
        # 两次上传同路径但不同内容(display_name)会生成不同目标 repo,却被误判已迁（Codex P2 r7）。
        return f"skill:{pinyin_slug(self.display_name)}"


@dataclass
class LegacyResource:
    """一条可迁移的 V1 resource（tool_registry.db.resources 一行）。"""

    old_id: int
    type: str
    subtype: str
    driver: str
    name: str
    description: str
    tags: str
    config_json: str
    secrets_json: str
    owner_user_id: str | None

    @property
    def item_key(self) -> str:
        # 前端按这个选条目（resId 解析回 old_id）。仅在单次上传内唯一。
        return f"resource:{self.old_id}"

    @property
    def ledger_key(self) -> str:
        # 跨上传/跨盒子稳定的内容身份,用于 migration_ledger。含 (type,subtype,driver,name)——
        # 对齐新 resources 唯一约束;不用 old_id(各盒子都从 1 起会撞,Codex P2 r2)。
        # 用 JSON 元组 + sha1 编码,避免字段含 `/` 时拼接歧义（Codex P2 r9）。
        ident = json.dumps([self.type, self.subtype, self.driver, self.name], ensure_ascii=False)
        return "resource:" + hashlib.sha1(ident.encode("utf-8")).hexdigest()


@dataclass
class LegacyCatalog:
    skills: list[LegacySkill] = field(default_factory=list)
    resources: list[LegacyResource] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# 旧 DB 读取
# --------------------------------------------------------------------------- #
def _open_ro(db_path: Path) -> sqlite3.Connection | None:
    """以严格只读、不加锁、不碰 -wal/-shm 的方式打开旧库。

    `immutable=1`：把文件当不可变，SQLite 不尝试创建/写 -shm/-wal 边车，也不加锁——
    旧数据按设计是只读挂载（/legacy:ro）的静态副本，这是唯一能保证"绝不写旧库、
    且在只读挂载上不会因 WAL 边车失败"的打开方式。
    """
    if not db_path.is_file():
        return None
    try:
        return sqlite3.connect(f"file:{db_path}?mode=ro&immutable=1", uri=True)
    except sqlite3.Error as exc:
        logger.warning("打不开旧库 %s: %s", db_path, exc)
        return None


def _load_ownership(auth_db: Path) -> tuple[dict[tuple[str, str], str], str]:
    """读旧 skill_ownership → ({(org, skill_name): owner_user_id}, status)。

    status ∈ {"ok", "no_db", "missing_table", "unreadable"}——非 ok 时调用方据此
    给前端告警，避免"共享 org 用户 skill 因 ownership 不可用被静默当成预置丢掉"。
    """
    conn = _open_ro(auth_db)
    if conn is None:
        return {}, ("no_db" if not auth_db.is_file() else "unreadable")
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "skill_ownership" not in tables:
            return {}, "missing_table"
        rows = conn.execute(
            "SELECT org, skill_name, owner_user_id FROM skill_ownership"
        ).fetchall()
        return {(r[0], r[1]): r[2] for r in rows if r[2]}, "ok"
    except sqlite3.Error as exc:
        logger.warning("读 skill_ownership 失败: %s", exc)
        return {}, "unreadable"
    finally:
        conn.close()


def _load_preset_manifest(root: Path) -> tuple[set[tuple[str, str]], list[str]]:
    """读 bd 的预置清单 → ({(org, skill_name)}, [命中的来源])。

    两个来源（宿主盘、能扛容器焚毁）：
      - SHA256SUMS：每行 `<hash>  ./{org}/skills/{name}/versions/...`，取 (org, name) 前缀
      - skill_flags.json：preinstalled / uninstall_disabled，元素形如 "{org}/{name}"
    返回的集合是"预置 skill key"；不在其中的共享 org skill 即用户增量。
    """
    preset: set[tuple[str, str]] = set()
    sources: list[str] = []

    sha = root / "SHA256SUMS"
    if sha.is_file():
        try:
            for line in sha.read_text(encoding="utf-8", errors="replace").splitlines():
                # 格式：<hash><空格><空格>./{org}/skills/{name}/...
                parts = line.split(None, 1)
                if len(parts) != 2:
                    continue
                rel = parts[1].strip().removeprefix("./")
                # 只认正常的 {org}/skills/{name}/...；带 ../ 或 / 开头的异常路径丢弃
                if rel.startswith(("/", "..")):
                    continue
                segs = rel.split("/")
                # 期望 {org}/skills/{name}/...
                if len(segs) >= 3 and segs[1] == "skills":
                    preset.add((segs[0], segs[2]))
            if preset:
                sources.append("SHA256SUMS")
        except OSError as exc:
            logger.warning("读 SHA256SUMS 失败: %s", exc)

    flags = root / "skill_flags.json"
    if flags.is_file():
        try:
            data = json.loads(flags.read_text(encoding="utf-8"))
            n_before = len(preset)
            for key in ("preinstalled", "uninstall_disabled"):
                for entry in data.get(key, []) if isinstance(data, dict) else []:
                    if isinstance(entry, str) and "/" in entry:
                        org, _, name = entry.partition("/")
                        preset.add((org, name))
            if len(preset) > n_before or "preinstalled" in (data or {}):
                sources.append("skill_flags.json")
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("读 skill_flags.json 失败: %s", exc)

    return preset, sources


def _load_resources(tool_db: Path) -> tuple[list[LegacyResource], bool]:
    """返回 (resources, ok)。ok=False 表示库存在但读取失败(损坏/schema 不符)——
    调用方据此告警,而非把"读失败"和"真没有"混为一谈静默显示 0 条（Codex P2 r10）。"""
    conn = _open_ro(tool_db)
    if conn is None:
        return [], False
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(resources)")}
        if not cols:
            return [], False  # 没有 resources 表 = schema 不符
        driver_col = "driver" if "driver" in cols else "''"
        owner_col = "owner_user_id" if "owner_user_id" in cols else "NULL"
        rows = conn.execute(
            f"SELECT id, type, subtype, {driver_col}, "
            "name, description, tags, config_json, secrets_json, "
            f"{owner_col} FROM resources"
        ).fetchall()
        out: list[LegacyResource] = []
        for r in rows:
            out.append(
                LegacyResource(
                    old_id=int(r[0]),
                    type=r[1] or "",
                    subtype=r[2] or "",
                    driver=r[3] or "",
                    name=r[4] or "",
                    description=r[5] or "",
                    tags=r[6] or "",
                    config_json=r[7] or "{}",
                    secrets_json=r[8] or "{}",
                    owner_user_id=r[9],
                )
            )
        return out, True
    except sqlite3.Error as exc:
        logger.warning("读 tool_registry.db resources 失败: %s", exc)
        return [], False
    finally:
        conn.close()


def _load_resources_from_api(api_json: Path) -> tuple[list[LegacyResource], bool]:
    """从备份的 resources-api.json（免鉴权 API 兜底导出）解析 resource → (resources, ok)。

    旧版 API 把 secret 明文 merge 进了 config,所以这里 config_json = 整个 config、
    secrets_json 留空（迁移执行器会把 config+secrets 合并后重新分流,无碍）。
    ok=False 表示文件存在但解析失败,调用方据此告警。
    """
    try:
        data = json.loads(api_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("读 resources-api.json 失败: %s", exc)
        return [], False
    # 兼容三种形态:裸数组 / {resources:[...]} / {items:[...], total}（本仓 list 响应是后者）
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = data.get("items") or data.get("resources") or []
    else:
        items = []
    out: list[LegacyResource] = []
    for i, r in enumerate(items):
        if not isinstance(r, dict):
            continue
        cfg = r.get("config")
        tags = r.get("tags") or []
        out.append(
            LegacyResource(
                old_id=int(r.get("id") or (i + 1)),
                type=r.get("type") or "",
                subtype=r.get("subtype") or "",
                driver=r.get("driver") or "",
                name=r.get("name") or "",
                description=r.get("description") or "",
                tags=",".join(tags) if isinstance(tags, list) else str(tags),
                config_json=json.dumps(cfg if isinstance(cfg, dict) else {}, ensure_ascii=False),
                secrets_json="{}",
                owner_user_id=r.get("owner_user_id"),
            )
        )
    return out, True


# --------------------------------------------------------------------------- #
# skill 目录读取
# --------------------------------------------------------------------------- #
def _dir_size(path: Path) -> int:
    total = 0
    for p in path.rglob("*"):
        if p.is_file() and not p.is_symlink():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def _version_key(name: str):
    """版本号语义排序键:数字段按数值比,非数字段按串比，且排在数字之后。

    避免字典序把 1.9.0 排在 1.10.0 之后（Codex P2 r8）。
    """
    parts = re.split(r"[.\-_]", name)
    return [(0, int(p)) if p.isdigit() else (1, p) for p in parts]


def _read_metadata(skill_dir: Path) -> tuple[str | None, list[str]]:
    """读 metadata.json → (latest, [versions])。没有则用 versions/ 目录名兜底。"""
    versions_dir = skill_dir / "versions"
    on_disk = []
    if versions_dir.is_dir():
        on_disk = sorted((p.name for p in versions_dir.iterdir() if p.is_dir()), key=_version_key)
    meta = skill_dir / "metadata.json"
    if meta.is_file():
        try:
            data = json.loads(meta.read_text(encoding="utf-8"))
            latest = data.get("latest")
            vers = [v.get("version") for v in data.get("versions", []) if v.get("version")]
            if vers:
                return latest or (vers[-1] if vers else None), vers
        except (json.JSONDecodeError, OSError, AttributeError):
            pass
    latest = on_disk[-1] if on_disk else None
    return latest, on_disk


def _build_skill(
    skill_dir: Path,
    *,
    org: str,
    skill_name: str,
    source: str,
    old_owner_id: str | None,
    identified_by: str,
) -> LegacySkill | None:
    latest, versions = _read_metadata(skill_dir)
    if not latest:
        return None
    latest_dir = skill_dir / "versions" / latest
    if not latest_dir.is_dir():
        # latest 指向的目录不在 → 退到磁盘上最后一个版本
        on_disk = sorted(
            (p for p in (skill_dir / "versions").glob("*") if p.is_dir()),
            key=lambda p: _version_key(p.name),
        )
        if not on_disk:
            return None
        latest_dir = on_disk[-1]
        latest = latest_dir.name

    display_name, description = skill_name, ""
    skill_md = latest_dir / "SKILL.md"
    if skill_md.is_file():
        try:
            parsed = parse_skill_md_text(
                skill_md.read_text(encoding="utf-8", errors="replace"),
                fallback_id=skill_name,
            )
            display_name = parsed.name or skill_name
            description = parsed.description
        except OSError:
            pass

    return LegacySkill(
        org=org,
        skill_name=skill_name,
        source=source,
        old_owner_id=old_owner_id,
        display_name=display_name,
        description=description,
        latest_version=latest,
        version_count=len(versions) or 1,
        size_bytes=_dir_size(latest_dir),
        latest_dir=str(latest_dir),
        identified_by=identified_by,
    )


def _iter_skill_dirs(skills_parent: Path):
    """yield 每个 skill 目录（skills_parent 下、含 versions/ 子目录的）。"""
    if not skills_parent.is_dir():
        return
    for child in sorted(skills_parent.iterdir()):
        if not child.is_dir() or child.is_symlink():
            continue
        if child.name.startswith(".") or child.name.startswith("._"):
            continue
        if (child / "versions").is_dir():
            yield child


# --------------------------------------------------------------------------- #
# 顶层入口
# --------------------------------------------------------------------------- #
def scan_legacy(legacy_root: str | Path) -> LegacyCatalog:
    """扫描 legacy 根目录，产出可迁移条目目录。"""
    root = Path(legacy_root)
    catalog = LegacyCatalog()
    if not root.is_dir():
        catalog.warnings.append(f"legacy 目录不存在或不可读: {root}")
        return catalog

    # 两个识别信号：owner 行（auth.db，默认丢）+ 预置清单（SHA256SUMS/flags，宿主盘）
    ownership, own_status = _load_ownership(root / "auth.db")
    preset_keys, preset_sources = _load_preset_manifest(root)
    # 必须「表可读且非空」才算权威 owner 信号。空 skill_ownership（容器已重建、auth.db
    # 是全新空库,但宿主 /data skill 树尚存）不能当权威,否则会把本该靠 SHA256SUMS 救回的
    # 共享 org 用户 skill 当预置跳过（Codex P2 r6）。表非空时仍排他(见 r1)。
    have_ownership = own_status == "ok" and bool(ownership)
    # 关键:必须是「解析出非空预置集合」才算有清单信号。空集合（如 skill_flags 的
    # preinstalled=[] 或 SHA256SUMS 解析不出任何 {org}/skills 行）绝不能当信号——
    # 否则"不在清单内"对每个共享 org skill 都成立 → 全员误判为用户 skill。
    have_manifest = bool(preset_keys)

    # 共享 org 能不能区分用户/预置？任一信号在即可。
    if not have_ownership and not have_manifest:
        catalog.warnings.append(
            "既无可读的 auth.db.skill_ownership，也无 SHA256SUMS/skill_flags 预置清单——"
            "共享 org 下的用户 skill 无法与预置区分，整体跳过；users/ 下的私有 skill 不受影响。"
        )
    elif not have_ownership and have_manifest:
        reason = "无归属记录（auth.db 缺失/为空）" if own_status == "ok" else f"auth.db 不可用（{own_status}）"
        catalog.warnings.append(
            f"{reason}，改用预置清单（{'+'.join(preset_sources)}）识别用户 skill："
            "不在清单内的视为用户发布。归属信息无法还原，统一归当前登录用户。"
        )

    # A: users/*/skills/*  —— 私有 skill（不依赖任何信号）
    users_root = root / "users"
    if users_root.is_dir():
        for user_dir in sorted(users_root.iterdir()):
            if not user_dir.is_dir() or user_dir.is_symlink():
                continue
            old_uid = user_dir.name
            for skill_dir in _iter_skill_dirs(user_dir / "skills"):
                sk = _build_skill(
                    skill_dir,
                    org=f"users/{old_uid}",
                    skill_name=skill_dir.name,
                    source="user",
                    old_owner_id=old_uid,
                    identified_by="user_dir",
                )
                if sk:
                    catalog.skills.append(sk)

    # B \ C: 共享 org/skills/* —— owner 行优先；无 auth.db 时用预置清单差集
    if have_ownership or have_manifest:
        for org_dir in sorted(root.iterdir()):
            if not org_dir.is_dir() or org_dir.is_symlink():
                continue
            if org_dir.name in _NON_ORG_DIRS or org_dir.name.startswith("."):
                continue
            for skill_dir in _iter_skill_dirs(org_dir / "skills"):
                key = (org_dir.name, skill_dir.name)
                owner = ownership.get(key)
                if owner is not None:
                    identified_by = "ownership_row"  # 最权威
                elif have_ownership:
                    # auth.db 可读即视为**权威且完整**：无 owner 行 = 预置，跳过。
                    # 不再用清单兜底——否则"清单不全的预置"会被误判成用户 skill
                    # 污染用户 namespace（Codex skeptic #2）。清单只在 auth.db 丢时兜底。
                    continue
                elif have_manifest and key not in preset_keys:
                    identified_by = "not_in_seed_manifest"  # auth.db 没了，不在 bd 种子里 = 用户增量
                else:
                    continue  # 在预置清单内、或两信号皆无 → 跳过
                sk = _build_skill(
                    skill_dir,
                    org=org_dir.name,
                    skill_name=skill_dir.name,
                    source="shared_org",
                    old_owner_id=owner,
                    identified_by=identified_by,
                )
                if sk:
                    catalog.skills.append(sk)

    # resources：优先读 tool_registry.db；缺失/为空时退到 resources-api.json（备份脚本的
    # 免鉴权 API 兜底导出），两者都没有才告警（Codex P2）。
    tool_db = root / "tool_registry.db"
    api_dump = root / "resources-api.json"
    if tool_db.is_file():
        catalog.resources, ok = _load_resources(tool_db)
        if not ok:
            catalog.warnings.append(
                "tool_registry.db 存在但无法读取（损坏 / schema 不符）：resource 未能解析。"
                "若旧服务仍在运行，用 scripts/rescue_v1_resources.py 重新抢救。"
            )
    if not catalog.resources and api_dump.is_file():
        catalog.resources, ok = _load_resources_from_api(api_dump)
        if catalog.resources:
            catalog.warnings.append(
                "resource 来自备份的 resources-api.json（API 兜底导出），非 tool_registry.db。"
            )
        elif not ok:
            catalog.warnings.append("resources-api.json 存在但解析失败：resource 未能读取。")
    if not catalog.resources and not tool_db.is_file() and not api_dump.is_file():
        catalog.warnings.append(
            "legacy 目录既无 tool_registry.db 也无 resources-api.json：resource 无法迁移。"
            "若旧服务仍在运行，用 scripts/rescue_v1_resources.py 走免鉴权 API 抢救。"
        )

    return catalog

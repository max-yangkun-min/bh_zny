"""本地后端：扫 root 下的 skills/ 与 solutions/，每次请求直接读 fs。

设计选择（来自对抗评审反馈）：
- 不做内存缓存——本地敏捷开发场景下，用户经常直接编辑磁盘文件；
  缓存会让"刚编辑就刷新看效果"延迟生效。skills/solutions 数量都是个位数，
  每次 list 都重新扫的成本可忽略。
- 路径安全统一走 `_safe_resolve`，拒绝符号链接和越界 path。
"""

from __future__ import annotations

import io
import logging
import os
import re
import secrets
import shutil
from pathlib import Path
from typing import Any

import yaml

from ..config import settings
from ..gitea.service import (
    UploadError,
    file_language,
    is_binary_path,
    is_sensitive_archive_path,
    parse_skill_md_text,
    unpack_skill_zip,
)
from ..models import (
    FileContentResponse,
    FileEntry,
    FileListResponse,
    SkillDetail,
    SkillSummary,
)
from ..solutions.models import (
    SolutionBuiltinSkill,
    SolutionDetail,
    SolutionInfo,
    SolutionRoleInfo,
    SolutionSummary,
)
from . import LOCAL_ORG, LOCAL_ORG_DISPLAY

logger = logging.getLogger(__name__)

SKILL_FILENAME = "SKILL.md"
TOOLS_FILENAME = "tools.py"
SOLUTION_FILENAME = "solution.yaml"
_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\n(.*?\n)---[ \t]*\n(.*)", re.DOTALL)
_ID_MAX_LEN = 128
_ID_INVALID_CHARS = frozenset("/\\\0:")  # path separators + nul + windows drive


def is_safe_id(name: str) -> bool:
    """合法目录名：不含路径分隔/控制字符/前后空白；不为空 / `.` / `..`；≤128 字符。

    允许中文与其他 Unicode（本地 FS 接受）；URL 走 encodeURIComponent。"""
    if not name or len(name) > _ID_MAX_LEN:
        return False
    if name in (".", ".."):
        return False
    if name != name.strip():
        return False
    for ch in name:
        if ch in _ID_INVALID_CHARS:
            return False
        cp = ord(ch)
        if cp < 0x20 or cp == 0x7F:  # control chars
            return False
    return True


def _safe_child(parent: Path, name: str) -> Path | None:
    """parent/<name> 必须是 parent 下的真实目录（无 symlink，名字合法）。"""
    if not is_safe_id(name):
        return None
    child = parent / name
    # lstat 检查：拒绝 symlink，避免 child 指到 parent 外
    try:
        st = child.lstat()
    except OSError:
        return None
    if not (st.st_mode & 0o170000 == 0o040000):  # not a regular dir
        return None
    return child


def _is_within(root: Path, candidate: Path) -> bool:
    """candidate.resolve() 必须落在 root.resolve() 之下（含 root 本身）。"""
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _safe_regular_file(path: Path, root: Path) -> bool:
    """普通文件（非 symlink）且解析后落在 root 之内。

    防止 SKILL.md / solution.yaml 被替换成 symlink 后读到 root 外的内容。"""
    if path.is_symlink():
        return False
    try:
        st = path.lstat()
    except OSError:
        return False
    if st.st_mode & 0o170000 != 0o100000:  # not a regular file
        return False
    return _is_within(root, path)


class LocalScanner:
    """扫描器单例——每次请求都重新读 fs（无缓存）。"""

    def __init__(self, root: Path) -> None:
        self.root = root

    # ------------------------------------------------------------------ skills

    @property
    def skills_dir(self) -> Path:
        return self.root / "skills"

    def skill_dir(self, skill_id: str) -> Path | None:
        return _safe_child(self.skills_dir, skill_id)

    def list_skills(self) -> list[SkillSummary]:
        out: list[SkillSummary] = []
        if self.skills_dir.is_dir():
            for entry in sorted(self.skills_dir.iterdir()):
                d = _safe_child(self.skills_dir, entry.name)
                if d is None:
                    continue
                summary = self._build_skill_summary(d)
                if summary is not None:
                    out.append(summary)
        return out

    def _build_skill_summary(self, d: Path) -> SkillSummary | None:
        skill_md = d / SKILL_FILENAME
        if not _safe_regular_file(skill_md, d):
            return None
        try:
            parsed = parse_skill_md_text(
                skill_md.read_text(encoding="utf-8", errors="replace"),
                fallback_id=d.name,
            )
        except Exception:
            logger.exception("解析 SKILL.md 失败 %s", skill_md)
            return None
        has_tools = _safe_regular_file(d / TOOLS_FILENAME, d)
        has_flow = _safe_regular_file(d / "flows" / "main.yaml", d)
        return SkillSummary(
            id=f"{LOCAL_ORG}/{d.name}",
            name=d.name,
            display_name=parsed.name or d.name,
            description=parsed.description or "",
            org_display_name=LOCAL_ORG_DISPLAY,
            org_is_mine=False,
            created_at=_iso_mtime(d),
            # 本地模式无 install/preset 概念——这些 flag 全 false，前端
            # 不会显示精选徽章 / 已安装高亮（再由 isLocal 隐藏安装按钮）。
            is_installed=False,
            is_preset=False,
            preinstalled=False,
            uninstall_disabled=False,
            has_tools=has_tools,
            has_flow=has_flow,
            category=None,
        )

    def get_skill_detail(self, skill_id: str) -> SkillDetail | None:
        d = self.skill_dir(skill_id)
        if d is None:
            return None
        skill_md = d / SKILL_FILENAME
        if not _safe_regular_file(skill_md, d):
            return None
        text = skill_md.read_text(encoding="utf-8", errors="replace")
        parsed = parse_skill_md_text(text, fallback_id=skill_id)
        has_tools = _safe_regular_file(d / TOOLS_FILENAME, d)
        has_flow = _safe_regular_file(d / "flows" / "main.yaml", d)
        return SkillDetail(
            id=f"{LOCAL_ORG}/{skill_id}",
            name=skill_id,
            display_name=parsed.name or skill_id,
            description=parsed.description or "",
            content=parsed.content,
            org_display_name=LOCAL_ORG_DISPLAY,
            org_is_mine=False,
            version="main",
            release=None,
            latest="main",
            # 本地模式无 install/preset 概念。前端依据 isLocal 隐藏对应徽章。
            is_installed=False,
            is_preset=False,
            preinstalled=False,
            uninstall_disabled=False,
            has_tools=has_tools,
            has_flow=has_flow,
            can_manage=True,
            category=None,
        )

    def list_skill_files(self, skill_id: str) -> FileListResponse | None:
        d = self.skill_dir(skill_id)
        if d is None:
            return None
        return _list_dir(d)

    def read_skill_file(self, skill_id: str, rel: str) -> FileContentResponse | None:
        d = self.skill_dir(skill_id)
        if d is None:
            return None
        return _read_file(d, rel)

    def archive_skill(self, skill_id: str) -> bytes | None:
        d = self.skill_dir(skill_id)
        if d is None:
            return None
        return _archive_dir(d, wrap=True)

    def write_skill_from_zip(
        self, skill_id: str, zip_bytes: bytes, *, overwrite: bool
    ) -> None:
        """把 zip 解到 <root>/skills/<skill_id>/。overwrite=False 时已存在抛错。

        原子语义：先解到同级 tmp 目录，rename 到正式名（失败旧版本不受影响）。"""
        if not is_safe_id(skill_id):
            raise ValueError(f"非法 skill_id: {skill_id}")
        target = self.skills_dir / skill_id
        if target.exists() and not overwrite:
            raise FileExistsError(skill_id)
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        _atomic_extract(target, zip_bytes, require_filename=SKILL_FILENAME)

    def delete_skill(self, skill_id: str) -> bool:
        d = self.skill_dir(skill_id)
        if d is None:
            return False
        _rmtree(d)
        return True

    # --------------------------------------------------------------- solutions

    @property
    def solutions_dir(self) -> Path:
        return self.root / "solutions"

    def solution_dir(self, solution_id: str) -> Path | None:
        return _safe_child(self.solutions_dir, solution_id)

    def list_solutions(self) -> list[SolutionSummary]:
        out: list[SolutionSummary] = []
        if self.solutions_dir.is_dir():
            for entry in sorted(self.solutions_dir.iterdir()):
                d = _safe_child(self.solutions_dir, entry.name)
                if d is None:
                    continue
                summary = self._build_solution_summary(d)
                if summary is not None:
                    out.append(summary)
        return out

    def _build_solution_summary(self, d: Path) -> SolutionSummary | None:
        info = self._parse_solution(d, deep=False)
        if info is None:
            return None
        return SolutionSummary(
            id=info.id,
            name=info.name,
            description=info.description,
            org=LOCAL_ORG,
            org_display_name=LOCAL_ORG_DISPLAY,
            version=info.version,
            layout_type=info.layout_type,
            role_count=len(info.roles),
            builtin_skill_count=len(info.builtin_skill_ids),
        )

    def get_solution_detail(self, solution_id: str) -> SolutionDetail | None:
        d = self.solution_dir(solution_id)
        if d is None:
            return None
        info = self._parse_solution(d, deep=True)
        if info is None:
            return None
        return SolutionDetail(
            id=info.id,
            name=info.name,
            description=info.description,
            org=LOCAL_ORG,
            version=info.version,
            manifest_version=info.manifest_version,
            layout_type=info.layout_type,
            initial_mode=info.initial_mode,
            initial_message=info.initial_message,
            skill_tools_enabled=info.skill_tools_enabled,
            roles=info.roles,
            data=info.data,
            builtin_skill_ids=info.builtin_skill_ids,
            builtin_skills=info.builtin_skills,
        )

    def list_solution_files(self, solution_id: str) -> FileListResponse | None:
        d = self.solution_dir(solution_id)
        if d is None:
            return None
        return _list_dir(d)

    def read_solution_file(self, solution_id: str, rel: str) -> FileContentResponse | None:
        d = self.solution_dir(solution_id)
        if d is None:
            return None
        return _read_file(d, rel)

    def archive_solution(self, solution_id: str) -> bytes | None:
        d = self.solution_dir(solution_id)
        if d is None:
            return None
        return _archive_dir(d)

    def write_solution_from_zip(
        self, solution_id: str, zip_bytes: bytes, *, overwrite: bool
    ) -> None:
        if not is_safe_id(solution_id):
            raise ValueError(f"非法 solution_id: {solution_id}")
        target = self.solutions_dir / solution_id
        if target.exists() and not overwrite:
            raise FileExistsError(solution_id)
        self.solutions_dir.mkdir(parents=True, exist_ok=True)
        _atomic_extract(target, zip_bytes, require_filename=SOLUTION_FILENAME)

    def delete_solution(self, solution_id: str) -> bool:
        d = self.solution_dir(solution_id)
        if d is None:
            return False
        _rmtree(d)
        return True

    def _parse_solution(self, d: Path, *, deep: bool) -> SolutionInfo | None:
        yaml_path = d / SOLUTION_FILENAME
        if not _safe_regular_file(yaml_path, d):
            return None
        try:
            raw_text = yaml_path.read_text(encoding="utf-8", errors="replace")
            raw = yaml.safe_load(raw_text) or {}
        except Exception:
            logger.exception("解析 solution.yaml 失败 %s", yaml_path)
            return None
        if not isinstance(raw, dict):
            return None

        sid = d.name
        full_id = f"{LOCAL_ORG}/{sid}"

        manifest_version = int(raw.get("manifest_version") or 3)
        name = str(raw.get("name") or sid)
        description = str(raw.get("description") or "").strip()
        layout_type = str(raw.get("layout_type") or "default")
        version_v = raw.get("version")
        version_s = str(version_v) if version_v is not None else None
        data_field = raw.get("data") or {}
        if not isinstance(data_field, dict):
            data_field = {}

        roles: list[SolutionRoleInfo] = []
        role_ids = raw.get("roles") or []
        if isinstance(role_ids, list):
            for rid in role_ids:
                rid_str = str(rid)
                if not is_safe_id(rid_str):
                    continue
                role = self._parse_role(d / "roles" / rid_str)
                if role:
                    roles.append(role)

        builtin_ids = self._list_builtin_skill_ids(d)
        builtin_objs: list[SolutionBuiltinSkill] = []
        if deep:
            for bid in builtin_ids:
                obj = self._parse_builtin_skill(d, bid)
                if obj:
                    builtin_objs.append(obj)

        return SolutionInfo(
            id=full_id,
            name=name,
            description=description,
            version=version_s,
            manifest_version=manifest_version,
            layout_type=layout_type,
            initial_mode=raw.get("initial_mode"),
            initial_message=raw.get("initial_message"),
            skill_tools_enabled=bool(raw.get("skill_tools_enabled", False)),
            roles=roles,
            data=data_field,
            builtin_skill_ids=[f"builtin/{b}" for b in builtin_ids],
            builtin_skills=builtin_objs,
        )

    def _parse_role(self, role_dir: Path) -> SolutionRoleInfo | None:
        role_yaml = role_dir / "role.yaml"
        if not _safe_regular_file(role_yaml, role_dir):
            return None
        try:
            raw = yaml.safe_load(role_yaml.read_text(encoding="utf-8", errors="replace")) or {}
        except Exception:
            return None
        if not isinstance(raw, dict):
            return None
        local_skills = raw.get("local_skills") or []
        imported = raw.get("imported_skills") or []
        return SolutionRoleInfo(
            id=role_dir.name,
            name=str(raw.get("name") or role_dir.name),
            description=(str(raw["description"]).strip() if raw.get("description") else None),
            layout_type=raw.get("layout_type"),
            initial_mode=raw.get("initial_mode"),
            initial_message=raw.get("initial_message"),
            local_skills=[str(s) for s in local_skills if isinstance(s, (str, int))],
            imported_skills=[str(s) for s in imported if isinstance(s, (str, int))],
            has_agents_md=(role_dir / "AGENTS.md.j2").is_file(),
            has_init_script=(role_dir / "init" / "run.sh").is_file(),
        )

    def _list_builtin_skill_ids(self, solution_dir: Path) -> list[str]:
        builtin = solution_dir / "skills" / "builtin"
        if not builtin.is_dir():
            return []
        out = []
        for entry in sorted(builtin.iterdir()):
            d = _safe_child(builtin, entry.name)
            if d is not None and _safe_regular_file(d / SKILL_FILENAME, d):
                out.append(d.name)
        return out

    def _parse_builtin_skill(self, solution_dir: Path, sid: str) -> SolutionBuiltinSkill | None:
        d = _safe_child(solution_dir / "skills" / "builtin", sid)
        if d is None:
            return None
        p = d / SKILL_FILENAME
        if not _safe_regular_file(p, d):
            return None
        text = p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        name, description, summary, body = _parse_skill_md_fm(text, sid)
        return SolutionBuiltinSkill(
            id=f"builtin/{sid}",
            name=name,
            description=description,
            summary=summary,
            content=body,
        )


# ---------------------------------------------------------------------------
# 文件 / 归档辅助（skill 与 solution 复用）
# ---------------------------------------------------------------------------


def _iso_mtime(d: Path) -> str:
    import datetime as _dt

    try:
        ts = d.stat().st_mtime
        return _dt.datetime.fromtimestamp(ts, tz=_dt.timezone.utc).isoformat()
    except OSError:
        return ""


def _walk_safe(root_dir: Path):
    """`os.walk` 不跟 symlink dir + 显式跳 symlink file。所有 yield 的路径都在 root 内。"""
    root_resolved = root_dir.resolve()
    for dirpath, dirnames, filenames in os.walk(root_dir, followlinks=False):
        # 跳掉名字本身就是 symlink 的子目录（os.walk followlinks=False 已经不会下钻，
        # 这里把它们从 dirnames 中剔除以避免出现在结果里）
        dirnames[:] = [
            d for d in dirnames if not (Path(dirpath) / d).is_symlink()
        ]
        for fname in filenames:
            p = Path(dirpath) / fname
            if p.is_symlink():
                continue
            # 兜底：确保解析后还在 root 之内
            if not _is_within(root_resolved, p):
                continue
            yield p


def _list_dir(root_dir: Path) -> FileListResponse:
    entries: list[FileEntry] = []
    paths: list[Path] = sorted(_walk_safe(root_dir))
    for p in paths:
        rel = p.relative_to(root_dir).as_posix()
        if is_sensitive_archive_path(rel):
            continue
        try:
            size = p.stat().st_size
        except OSError:
            continue
        entries.append(FileEntry(path=rel, size=size, is_binary=is_binary_path(rel)))
    return FileListResponse(files=entries)


def _read_file(root_dir: Path, rel: str) -> FileContentResponse | None:
    rel = rel.strip().lstrip("/")
    for seg in rel.split("/"):
        if seg in ("", ".", ".."):
            return None
    if is_sensitive_archive_path(rel):
        return None
    p = root_dir / rel
    # 拒 symlink（即使最终解析在 root 内，也可能跳出过又跳回，引发歧义）
    if p.is_symlink():
        return None
    # 任一中间层是 symlink 也拒（避免 `<root>/foo -> /etc; foo/passwd` 这种）
    cur = root_dir
    for seg in rel.split("/"):
        cur = cur / seg
        if cur.is_symlink():
            return None
    # 最后兜底：resolved 必须在 root 内
    if not _is_within(root_dir, p):
        return None
    if not p.is_file():
        return None
    try:
        size = p.stat().st_size
    except OSError:
        return None
    if size > settings.max_file_read_bytes:
        from fastapi import HTTPException

        raise HTTPException(
            status_code=413,
            detail=f"File too large ({size} bytes). Max: {settings.max_file_read_bytes} bytes",
        )
    if is_binary_path(rel):
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="Binary file cannot be displayed")
    try:
        text = p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="File is not valid UTF-8 text")
    return FileContentResponse(path=rel, content=text, language=file_language(rel))


def _archive_dir(d: Path, *, wrap: bool = False) -> bytes:
    """打包整个目录成 zip。跳过 symlink + 敏感路径——避免 `notes.txt -> ~/.ssh/id_rsa`
    把目标的字节内容塞进归档。

    `wrap=True` 时内容裹在一层 `<目录名>/` 顶级目录下，对齐 Gitea archive 的形状：
    blade-agent 的 skill 解包器拒绝顶层裸文件、且要求顶级目录名 == skill basename
    （registry.py `_validate_zip_member` / registry_download.py）。不裹会让本地模式
    `blade skill use` 报「Zip top-level files are not supported」。
    仅 skill 下载需要——solution 下载无该消费方，保持顶层 `solution.yaml` 不变。"""
    import zipfile

    prefix = f"{d.name}/" if wrap else ""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(_walk_safe(d)):
            rel = p.relative_to(d).as_posix()
            if is_sensitive_archive_path(rel):
                continue
            zf.write(p, arcname=f"{prefix}{rel}")
    return buf.getvalue()


def _atomic_extract(target: Path, zip_bytes: bytes, *, require_filename: str) -> None:
    """解 zip 到 target——原子语义：

    1) 复用 `unpack_skill_zip` 校验（带 path traversal / 文件数 / 解压总字节限制）
    2) 先写到同级 tmp 目录 `_tmp_<name>_<rand>`
    3) 若 target 存在，rename 到 `_old_<name>_<rand>`；再把 tmp rename 到 target
    4) 删 `_old_...`

    任一步失败：清理 tmp（旧 target 不受影响）。
    """
    try:
        extracted = unpack_skill_zip(zip_bytes)
    except UploadError as exc:
        raise ValueError(str(exc)) from exc
    if require_filename not in extracted:
        raise ValueError(f"zip 里缺 {require_filename}")
    # 与 Gitea 模式的写入路径同一道闸:坏流程不落盘。只管 skill——解决方案包的 flows/
    # 不是固定流程,不按它校验
    if require_filename == "SKILL.md":
        from ..skill_flows import FlowError, validate_skill_flows

        try:
            validate_skill_flows(extracted)
        except FlowError as exc:
            raise ValueError(str(exc)) from exc

    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    suffix = secrets.token_hex(6)
    tmp_dir = parent / f"_tmp_{target.name}_{suffix}"
    backup_dir = parent / f"_old_{target.name}_{suffix}"

    try:
        tmp_dir.mkdir()
        for rel, content in extracted.items():
            p = tmp_dir / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content)
        # 原子切换
        if target.exists():
            target.rename(backup_dir)
        tmp_dir.rename(target)
    except Exception:
        # 失败：清 tmp + 还原 backup（若已 rename）
        _rmtree(tmp_dir)
        if backup_dir.exists() and not target.exists():
            try:
                backup_dir.rename(target)
            except OSError:
                logger.exception("无法还原旧版本 %s", target)
        raise
    finally:
        _rmtree(backup_dir)


def _rmtree(p: Path) -> None:
    if not p.exists():
        return
    # ignore_errors=False——失败要看到日志，而不是悄悄留下半截目录。
    shutil.rmtree(p, ignore_errors=False)


def _parse_skill_md_fm(text: str, fallback_id: str) -> tuple[str, str, str | None, str]:
    """SKILL.md → (name, description, summary, body)。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    name = fallback_id
    description = ""
    summary: str | None = None
    body = text
    m = _FRONTMATTER_RE.match(text)
    if m:
        try:
            fm = yaml.safe_load(m.group(1)) or {}
        except Exception:
            fm = {}
        if isinstance(fm, dict):
            if fm.get("name"):
                name = str(fm["name"])
            if fm.get("description"):
                description = str(fm["description"]).strip()
            if fm.get("summary"):
                summary = str(fm["summary"]).strip()
            body = m.group(2).strip()
    return name, description, summary, body


# ---------------------------------------------------------------------------
# 进程级单例
# ---------------------------------------------------------------------------

_scanner: LocalScanner | None = None


def get_local_scanner() -> LocalScanner:
    global _scanner
    if _scanner is None:
        _scanner = LocalScanner(Path(settings.local_data_path))
    return _scanner

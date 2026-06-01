"""从 Gitea repo 解析一个 solution——把原来 walk 文件系统的逻辑改成从 Contents
API 拉关键文件。

布局约定（与 main 上的本地版一致）：

    /solution.yaml                                  顶层 manifest（必需）
    /roles/<role-id>/role.yaml                       role 元数据
    /roles/<role-id>/AGENTS.md.j2                    可选模板
    /roles/<role-id>/init/run.sh                     可选 init 脚本
    /skills/builtin/<skill-id>/SKILL.md              内嵌 skill

无 versions/ 层——上传即替换 main（option 1a）。
"""

from __future__ import annotations

import logging
import re
from typing import Any

import yaml

from ..gitea.client import GiteaClient
from ..gitea.errors import GiteaError
from ..gitea.models import GiteaContent
from ..gitea.service import decode_file_text
from .models import SolutionBuiltinSkill, SolutionInfo, SolutionRoleInfo

logger = logging.getLogger(__name__)

SOLUTION_FILENAME = "solution.yaml"
ROLE_FILENAME = "role.yaml"
SKILL_FILENAME = "SKILL.md"
ROLES_DIR = "roles"
SKILLS_DIR = "skills"
BUILTIN_DIR = "builtin"

# role/skill id 来自用户控制的 yaml，拼路径前必须挡掉 path traversal / 怪字符
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][\w.-]*$")
_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\n(.*?\n)---[ \t]*\n(.*)", re.DOTALL)
_MAX_SKILL_MD_BYTES = 1 * 1024 * 1024  # 1 MB 单文件上限
_MAX_TOTAL_BUILTIN_BYTES = 4 * 1024 * 1024  # detail 响应里 builtin 正文聚合上限


class SolutionReader:
    """绑定 (client, owner, repo, ref, token) 做按路径取文件——一次 GET。"""

    def __init__(self, client: GiteaClient, owner: str, repo: str, *, ref: str, token: str):
        self.client = client
        self.owner = owner
        self.repo = repo
        self.ref = ref
        self.token = token

    async def get_file(self, path: str) -> GiteaContent | None:
        return await self.client.get_file(
            self.owner, self.repo, path, ref=self.ref, token=self.token
        )

    async def file_exists(self, path: str) -> bool:
        return (await self.get_file(path)) is not None

    async def get_text(self, path: str) -> str | None:
        f = await self.get_file(path)
        return decode_file_text(f) if f else None


def _safe_yaml_load(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return {}
    return data if isinstance(data, dict) else {}


async def _parse_role(reader: SolutionReader, role_id: str) -> SolutionRoleInfo | None:
    role_yaml = await reader.get_text(f"{ROLES_DIR}/{role_id}/{ROLE_FILENAME}")
    if role_yaml is None:
        return None
    raw = _safe_yaml_load(role_yaml)
    has_agents_md = await reader.file_exists(f"{ROLES_DIR}/{role_id}/AGENTS.md.j2")
    has_init = await reader.file_exists(f"{ROLES_DIR}/{role_id}/init/run.sh")

    local_skills = raw.get("local_skills") or []
    imported = raw.get("imported_skills") or []
    return SolutionRoleInfo(
        id=role_id,
        name=str(raw.get("name") or role_id),
        description=(str(raw["description"]).strip() if raw.get("description") else None),
        layout_type=raw.get("layout_type"),
        initial_mode=raw.get("initial_mode"),
        initial_message=raw.get("initial_message"),
        local_skills=[str(s) for s in local_skills if isinstance(s, (str, int))],
        imported_skills=[str(s) for s in imported if isinstance(s, (str, int))],
        has_agents_md=has_agents_md,
        has_init_script=has_init,
    )


def _parse_skill_md(text: str, fallback_id: str) -> tuple[str, str, str | None, str]:
    """SKILL.md → (name, description, summary, body)。body 去 frontmatter，做 CRLF 归一。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    name = fallback_id
    description = ""
    summary: str | None = None
    body = text
    m = _FRONTMATTER_RE.match(text)
    if m:
        fm = _safe_yaml_load(m.group(1))
        if fm.get("name"):
            name = str(fm["name"])
        if fm.get("description"):
            description = str(fm["description"]).strip()
        if fm.get("summary"):
            summary = str(fm["summary"]).strip()
        body = m.group(2).strip()
    return name, description, summary, body


async def _collect_builtin_skills(
    reader: SolutionReader,
) -> tuple[list[str], list[SolutionBuiltinSkill]]:
    """走一遍 `skills/builtin/`：返回 (id 列表, builtin 详情列表)。

    用 get_tree 拿全 repo 树后按前缀过滤出 builtin 子目录，再逐个读 SKILL.md。
    detail 响应里 builtin 正文聚合超 _MAX_TOTAL_BUILTIN_BYTES 后剩下的 content 留空。
    """
    try:
        tree = await reader.client.get_tree(
            reader.owner, reader.repo, reader.ref, token=reader.token
        )
    except GiteaError:
        return [], []

    prefix = f"{SKILLS_DIR}/{BUILTIN_DIR}/"
    builtin_ids: list[str] = []
    for entry in tree:
        path = entry.get("path") or ""
        if not path.startswith(prefix):
            continue
        rel = path[len(prefix):]
        # 形如 "<skill-id>/SKILL.md"——只算 SKILL.md 锁定到一个 builtin
        if "/" not in rel or not rel.endswith(f"/{SKILL_FILENAME}"):
            continue
        sid = rel.split("/", 1)[0]
        if _SAFE_ID_RE.match(sid) and sid not in builtin_ids:
            builtin_ids.append(sid)
    builtin_ids.sort()

    out: list[SolutionBuiltinSkill] = []
    total_bytes = 0
    for sid in builtin_ids:
        path = f"{prefix}{sid}/{SKILL_FILENAME}"
        f = await reader.get_file(path)
        if f is None:
            continue
        text = decode_file_text(f) or ""
        if len(text.encode("utf-8")) > _MAX_SKILL_MD_BYTES:
            name, description, summary, _ = _parse_skill_md(text, sid)
            out.append(SolutionBuiltinSkill(
                id=f"{BUILTIN_DIR}/{sid}", name=name, description=description,
                summary=summary, content="",
            ))
            continue
        name, description, summary, body = _parse_skill_md(text, sid)
        body_bytes = len(body.encode("utf-8"))
        if total_bytes + body_bytes > _MAX_TOTAL_BUILTIN_BYTES:
            body = ""
        else:
            total_bytes += body_bytes
        out.append(SolutionBuiltinSkill(
            id=f"{BUILTIN_DIR}/{sid}", name=name, description=description,
            summary=summary, content=body,
        ))
    return [f"{BUILTIN_DIR}/{s}" for s in builtin_ids], out


async def parse_solution(
    reader: SolutionReader, *, org: str, solution_id: str,
) -> SolutionInfo | None:
    """从 Gitea repo 解出一个 solution；solution.yaml 缺失返回 None。"""
    yaml_text = await reader.get_text(SOLUTION_FILENAME)
    if yaml_text is None:
        logger.debug("solution.yaml not found in %s/%s", reader.owner, reader.repo)
        return None
    raw = _safe_yaml_load(yaml_text)
    if not raw:
        logger.warning("empty/invalid solution.yaml in %s/%s", reader.owner, reader.repo)
        return None

    manifest_version = raw.get("manifest_version")
    if manifest_version is not None and manifest_version != 3:
        logger.warning(
            "unsupported manifest_version=%r in %s/%s (expected 3)",
            manifest_version, reader.owner, reader.repo,
        )

    role_ids = raw.get("roles") or []
    parsed_roles: list[SolutionRoleInfo] = []
    if isinstance(role_ids, list):
        for rid in role_ids:
            rid_str = str(rid)
            if not _SAFE_ID_RE.match(rid_str):
                logger.warning("skipping unsafe role id %r", rid_str)
                continue
            role = await _parse_role(reader, rid_str)
            if role is None:
                logger.warning("role %r declared but role.yaml missing", rid_str)
                continue
            parsed_roles.append(role)

    builtin_ids, builtins = await _collect_builtin_skills(reader)

    full_id = f"{org}/{solution_id}"
    name = str(raw.get("name") or full_id)
    description_raw = raw.get("description") or ""
    description = str(description_raw).strip() if description_raw else ""
    data_field = raw.get("data") or {}
    if not isinstance(data_field, dict):
        data_field = {}
    version_str = raw.get("version")

    return SolutionInfo(
        id=full_id,
        name=name,
        description=description,
        version=str(version_str) if version_str is not None else None,
        manifest_version=int(manifest_version or 3),
        layout_type=str(raw.get("layout_type") or "default"),
        initial_mode=raw.get("initial_mode"),
        initial_message=raw.get("initial_message"),
        skill_tools_enabled=bool(raw.get("skill_tools_enabled", False)),
        roles=parsed_roles,
        data=data_field,
        builtin_skill_ids=builtin_ids,
        builtin_skills=builtins,
    )


async def parse_summary_only(
    reader: SolutionReader, *, org: str, solution_id: str,
) -> SolutionInfo | None:
    """List 用的轻量版：只读 solution.yaml + 数 builtin 个数，不读 SKILL.md 正文。"""
    yaml_text = await reader.get_text(SOLUTION_FILENAME)
    if yaml_text is None:
        return None
    raw = _safe_yaml_load(yaml_text)
    if not raw:
        return None

    # 仅数 builtin 数目：扫一次 tree 找 .../SKILL.md
    builtin_count = 0
    try:
        tree = await reader.client.get_tree(
            reader.owner, reader.repo, reader.ref, token=reader.token
        )
        prefix = f"{SKILLS_DIR}/{BUILTIN_DIR}/"
        seen: set[str] = set()
        for entry in tree:
            path = entry.get("path") or ""
            if path.startswith(prefix):
                rel = path[len(prefix):]
                if "/" in rel and rel.endswith(f"/{SKILL_FILENAME}"):
                    sid = rel.split("/", 1)[0]
                    if _SAFE_ID_RE.match(sid):
                        seen.add(sid)
        builtin_count = len(seen)
    except GiteaError:
        pass

    role_ids = raw.get("roles") or []
    role_count = len([r for r in role_ids if isinstance(r, (str, int))])

    full_id = f"{org}/{solution_id}"
    return SolutionInfo(
        id=full_id,
        name=str(raw.get("name") or full_id),
        description=str(raw.get("description") or "").strip(),
        version=str(raw["version"]) if raw.get("version") is not None else None,
        manifest_version=int(raw.get("manifest_version") or 3),
        layout_type=str(raw.get("layout_type") or "default"),
        roles=[SolutionRoleInfo(id="", name="") for _ in range(role_count)],  # 占位，只用计数
        builtin_skill_ids=[""] * builtin_count,
    )

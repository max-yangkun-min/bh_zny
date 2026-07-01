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
from .models import (
    SolutionBuiltinSkill,
    SolutionDeployMeta,
    SolutionHealthCheck,
    SolutionInfo,
    SolutionRoleInfo,
)

logger = logging.getLogger(__name__)

SOLUTION_FILENAME = "solution.yaml"
ROLE_FILENAME = "role.yaml"
SKILL_FILENAME = "SKILL.md"
ROLES_DIR = "roles"
SKILLS_DIR = "skills"
BUILTIN_DIR = "builtin"
DEPLOY_DIR = "deploy"
DEPLOY_META_FILE = "meta.yaml"
SOLUTION_TYPES = ("embedded", "custom")  # 内嵌(用平台页面,假上线) / 自定义(自带前端,需真部署)
LOGO_DIR = "logo"


def normalize_solution_type(raw: dict[str, Any], *, install_required: bool = False) -> str:
    """方案「整体类型」→ embedded|custom。决定打开链接怎么渲染、能否/如何部署上线。

    - 显式 solution.yaml `type` 合法 → 用它(权威);
    - 否则按 deploy/meta `install_required` 推断:需安装(起容器)= custom,否则 embedded
      (向后兼容老包:服务型自然归 custom,纯界面+skill 归 embedded)。
    """
    t = raw.get("type") if isinstance(raw, dict) else None
    if t in SOLUTION_TYPES:
        return t
    return "custom" if install_required else "embedded"
# 根目录 logo 候选(按优先级);也支持 logo/ 目录放多尺寸(挑代表)。
_LOGO_ROOT_CANDIDATES = ["logo.svg", "logo.png", "logo.webp", "logo.jpg", "logo.jpeg"]
_LOGO_IMG_EXT = (".svg", ".png", ".webp", ".jpg", ".jpeg")


def pick_logo(paths: set[str], raw: dict[str, Any]) -> str | None:
    """从 repo 文件路径集合里挑一个 logo:solution.yaml `logo` 字段 > 根 logo.* >
    logo/ 目录(优先 svg)。返回仓库内相对路径,无则 None。"""
    explicit = raw.get("logo")
    if isinstance(explicit, str) and explicit.strip():
        p = explicit.strip().lstrip("/")
        # 仅接受图片后缀,避免 `logo: .env` 之类把敏感文件当 logo 暴露(/logo 端点会回内容)
        if p in paths and p.lower().endswith(_LOGO_IMG_EXT):
            return p
    for cand in _LOGO_ROOT_CANDIDATES:
        if cand in paths:
            return cand
    in_dir = sorted(
        p for p in paths
        if p.startswith(f"{LOGO_DIR}/") and p.lower().endswith(_LOGO_IMG_EXT)
    )
    if in_dir:
        svgs = [p for p in in_dir if p.lower().endswith(".svg")]
        return (svgs or in_dir)[0]
    return None

_LOGO_MIME = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


async def load_solution_logo(
    client: GiteaClient, owner: str, repo: str, *, ref: str, token: str
) -> tuple[bytes, str] | None:
    """取方案 logo 的原始字节 + mime(根 logo.* 或 logo/ 目录,见 schema)。无则 None。

    供 /logo 接口与「安装到 blade-os」时把 logo 复用为桌面 app 图标。
    """
    import base64

    reader = SolutionReader(client, owner, repo, ref=ref, token=token)
    raw = _safe_yaml_load(await reader.get_text(SOLUTION_FILENAME))
    try:
        tree = await client.get_tree(owner, repo, ref, token=token)
    except GiteaError:
        return None
    paths = {e.get("path") for e in tree if e.get("path")}
    logo_path = pick_logo(paths, raw)
    if not logo_path:
        return None
    f = await reader.get_file(logo_path)
    if f is None or f.content is None:
        return None
    try:
        data = base64.b64decode(f.content)
    except (ValueError, TypeError):
        return None
    ext = "." + logo_path.lower().rsplit(".", 1)[-1]
    return data, _LOGO_MIME.get(ext, "application/octet-stream")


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


def _enumerate_skill_dirs(tree: list[dict]) -> dict[str, tuple[str, str]]:
    """从 repo tree 枚举内嵌技能目录（不读文件），供 detail 与 list 两条路径共用。

    支持两种布局（与 blade-agent 的 local_skills 一致，两种都认）：
    - ``skills/builtin/<id>/SKILL.md`` → skill_id ``builtin/<id>``（历史约定）
    - ``skills/<id>/SKILL.md``（扁平） → skill_id ``<id>``
    返回 ``sid -> (skill_id, SKILL.md 路径)``；同名时 ``builtin/`` 布局优先，只认直接子目录。
    """
    skills_prefix = f"{SKILLS_DIR}/"
    builtin_prefix = f"{SKILLS_DIR}/{BUILTIN_DIR}/"
    found: dict[str, tuple[str, str]] = {}
    for entry in tree:
        path = entry.get("path") or ""
        if not path.endswith(f"/{SKILL_FILENAME}"):
            continue
        if path.startswith(builtin_prefix):
            rel = path[len(builtin_prefix):]  # 期望 "<id>/SKILL.md"
            if rel.count("/") != 1:
                continue
            sid = rel.split("/", 1)[0]
            if _SAFE_ID_RE.match(sid):
                found[sid] = (f"{BUILTIN_DIR}/{sid}", path)  # builtin 总是覆盖
        elif path.startswith(skills_prefix):
            rel = path[len(skills_prefix):]  # 期望 "<id>/SKILL.md"（只认直接子目录）
            if rel.count("/") != 1:
                continue
            sid = rel.split("/", 1)[0]
            if sid == BUILTIN_DIR:  # skills/builtin/... 归上面的分支
                continue
            if _SAFE_ID_RE.match(sid) and sid not in found:
                found[sid] = (sid, path)
    return found


async def _collect_builtin_skills(
    reader: SolutionReader,
) -> tuple[list[str], list[SolutionBuiltinSkill]]:
    """收集方案内嵌技能：返回 (id 列表, 详情列表)。

    支持两种布局（与 blade-agent 一致，blade-agent 的 local_skills 两种都认）：
    - ``skills/builtin/<id>/SKILL.md``：id 记为 ``builtin/<id>``（历史约定）。
    - ``skills/<id>/SKILL.md``（扁平，app-dev 等常用）：id 记为 ``<id>``。
    同名时 ``builtin/`` 布局优先。以前只走 ``skills/builtin/``，导致扁平布局的方案
    「内置技能」计数为 0，故在此兼容。

    用 get_tree 拿全 repo 树后过滤出技能目录，再逐个读 SKILL.md。
    detail 响应里 builtin 正文聚合超 _MAX_TOTAL_BUILTIN_BYTES 后剩下的 content 留空。
    """
    try:
        tree = await reader.client.get_tree(
            reader.owner, reader.repo, reader.ref, token=reader.token
        )
    except GiteaError:
        return [], []

    found = _enumerate_skill_dirs(tree)

    out: list[SolutionBuiltinSkill] = []
    total_bytes = 0
    for sid in sorted(found):
        skill_id, path = found[sid]
        f = await reader.get_file(path)
        if f is None:
            continue
        text = decode_file_text(f) or ""
        if len(text.encode("utf-8")) > _MAX_SKILL_MD_BYTES:
            name, description, summary, _ = _parse_skill_md(text, sid)
            out.append(SolutionBuiltinSkill(
                id=skill_id, name=name, description=description,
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
            id=skill_id, name=name, description=description,
            summary=summary, content=body,
        ))
    return [found[sid][0] for sid in sorted(found)], out


async def parse_deploy_meta(reader: SolutionReader) -> SolutionDeployMeta | None:
    """读 deploy/meta.yaml —— 决定方案是否需要真正部署、探活方式、服务地址。

    文件不存在 → None(纯逻辑/技能方案,无需起容器)。字段非法时尽量降级,不抛。
    """
    text = await reader.get_text(f"{DEPLOY_DIR}/{DEPLOY_META_FILE}")
    if text is None:
        return None
    raw = _safe_yaml_load(text)
    if not raw:
        return None
    hc_raw = raw.get("health_check")
    health: SolutionHealthCheck | None = None
    if isinstance(hc_raw, dict) and hc_raw.get("target"):
        try:
            health = SolutionHealthCheck(
                type=str(hc_raw.get("type") or "http"),
                target=str(hc_raw["target"]),
                expected_status=int(hc_raw.get("expected_status") or 200),
                interval_seconds=int(hc_raw.get("interval_seconds") or 10),
                timeout_seconds=int(hc_raw.get("timeout_seconds") or 5),
                retries=int(hc_raw.get("retries") or 3),
                start_period_seconds=int(hc_raw.get("start_period_seconds") or 30),
            )
        except (TypeError, ValueError):
            logger.warning("非法 health_check in %s/%s", reader.owner, reader.repo)
    return SolutionDeployMeta(
        install_required=bool(raw.get("install_required", False)),
        compose_file=str(raw.get("compose_file") or "docker-compose.yaml"),
        service_url=(str(raw["service_url"]) if raw.get("service_url") else None),
        health_check=health,
    )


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
    deploy_meta = await parse_deploy_meta(reader)
    sol_type = normalize_solution_type(raw, install_required=bool(deploy_meta and deploy_meta.install_required))

    logo_path = None
    try:
        tree = await reader.client.get_tree(
            reader.owner, reader.repo, reader.ref, token=reader.token
        )
        logo_path = pick_logo({e.get("path") for e in tree if e.get("path")}, raw)
    except GiteaError:
        pass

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
        deploy=deploy_meta,
        type=sol_type,
        logo_path=logo_path,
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

    # 仅数内嵌技能数目 + 顺便挑 logo:扫一次 tree。计数与 detail 页共用同一枚举器
    # （两种布局都算），避免列表卡片对扁平布局方案报 0。
    builtin_count = 0
    logo_path = None
    try:
        tree = await reader.client.get_tree(
            reader.owner, reader.repo, reader.ref, token=reader.token
        )
        builtin_count = len(_enumerate_skill_dirs(tree))
        all_paths: set[str] = set()
        for entry in tree:
            path = entry.get("path") or ""
            if path:
                all_paths.add(path)
        logo_path = pick_logo(all_paths, raw)
    except GiteaError:
        pass

    role_ids = raw.get("roles") or []
    role_count = len([r for r in role_ids if isinstance(r, (str, int))])

    # 列表卡片要按 install_required 决定徽标/按钮,多读一次 deploy/meta.yaml(一次 GET)。
    deploy_meta = await parse_deploy_meta(reader)
    sol_type = normalize_solution_type(raw, install_required=bool(deploy_meta and deploy_meta.install_required))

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
        deploy=deploy_meta,
        type=sol_type,
        logo_path=logo_path,
    )

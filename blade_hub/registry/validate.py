"""唯一准入门:``validate_artifact(kind, files) -> Manifest``。

上传、JSON 创建、单文件编辑、列表、安装、下载全部只认它(设计文档 §2.3)。
准入通过 ⇒ 一定能列、能装、能物化。纯函数,无 IO。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator

from .flow import FlowError, compile_flow, parse_flow
from .kinds import (
    HOOK_EVENTS,
    NAME_RE,
    NAMESPACE_DIR_RE,
    PLUGIN_SUFFIXES,
    RegistryKind,
    path_allowed,
)
from .limits import LIMITS


class ArtifactError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Manifest:
    name: str
    display_name: str
    version: str
    description: str
    keywords: tuple[str, ...]
    extras: dict = field(default_factory=dict)  # kind 差异信息(详情页用)

    def summary(self) -> dict:
        return {
            "name": self.name,
            "display_name": self.display_name,
            "version": self.version,
            "description": self.description,
            "keywords": list(self.keywords),
            "extras": self.extras,
        }


def validate_artifact(kind: RegistryKind, files: dict[str, bytes], *, name: str | None = None) -> Manifest:
    """校验整个文件包。``name`` 给定时要求 manifest.name 与之一致。"""
    if not files:
        raise ArtifactError("文件包为空")
    if len(files) > LIMITS.files_per_artifact:
        raise ArtifactError(f"文件数超过上限 {LIMITS.files_per_artifact}")
    total = 0
    seen_fold: set[str] = set()
    for path, data in files.items():
        _check_path(kind, path)
        if len(data) > LIMITS.file_bytes:
            raise ArtifactError(f"{path} 超过单文件上限 {LIMITS.file_bytes // 1024 // 1024} MiB")
        total += len(data)
        if path.casefold() in seen_fold:
            raise ArtifactError(f"路径大小写重复: {path}")
        seen_fold.add(path.casefold())
    if total > LIMITS.unpacked_bytes:
        raise ArtifactError("文件包总大小超过上限")
    # 一条路径不能同时是文件又是另一条路径的目录(落盘会失败)。
    # 必须收集全部祖先前缀:只看直接父目录会漏掉 docs/a.md + docs/a.md/x/y.md
    # 这种隔层冲突,放行后 _stage 落盘时抛 NotADirectoryError 变成 500。
    dirs: set[str] = set()
    for p in files:
        parts = p.split("/")
        for i in range(1, len(parts)):
            dirs.add("/".join(parts[:i]))
    for path in files:
        if path in dirs:
            raise ArtifactError(f"{path} 既是文件又是目录")

    raw = files.get(kind.manifest)
    if raw is None:
        raise ArtifactError(f"缺少 {kind.manifest}")
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ArtifactError(f"{kind.manifest} 不是合法 UTF-8 JSON: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ArtifactError(f"{kind.manifest} 顶层必须是对象")

    mname = manifest.get("name")
    if not (isinstance(mname, str) and NAME_RE.fullmatch(mname)):
        raise ArtifactError("name 必须是小写字母/数字开头,只含 a-z 0-9 _ -,≤64")
    if name is not None and mname != name:
        raise ArtifactError(f"manifest.name({mname})必须与资源名({name})一致")

    def opt_str(key: str, *alts: str) -> str:
        for k in (key, *alts):
            v = manifest.get(k)
            if v is None:
                continue
            if not isinstance(v, str):
                raise ArtifactError(f"{k} 必须是字符串")
            return v.strip()
        return ""

    keywords = manifest.get("keywords", [])
    if not (isinstance(keywords, list) and all(isinstance(k, str) for k in keywords)):
        raise ArtifactError("keywords 必须是字符串数组")
    # 摘要元数据逐条出现在列表/同步响应里,准入时就要封顶——不然 200 个资源
    # 每个塞 3 MiB description,一次 GET 列表就能物化几百 MiB
    description = opt_str("description")
    if len(description) > LIMITS.description_chars:
        raise ArtifactError(f"description 超过 {LIMITS.description_chars} 字符")
    display_name = opt_str("display_name", "displayName") or mname
    if len(display_name) > LIMITS.display_name_chars:
        raise ArtifactError(f"display_name 超过 {LIMITS.display_name_chars} 字符")
    if len(keywords) > LIMITS.keywords_max:
        raise ArtifactError(f"keywords 最多 {LIMITS.keywords_max} 个")
    if any(len(k.strip()) > LIMITS.keyword_chars for k in keywords):
        raise ArtifactError(f"单个 keyword 超过 {LIMITS.keyword_chars} 字符")
    version = opt_str("version") or "0.1.0"
    if len(version) > LIMITS.version_chars:
        raise ArtifactError(f"version 超过 {LIMITS.version_chars} 字符")

    extras = kind.validate_extra(files, manifest)
    # 插件的显示名在 extensions 命名空间里,不在顶层——由 kind 校验器取出后覆盖
    kind_display = extras.pop("display_name", "")
    if isinstance(kind_display, str) and kind_display.strip():
        display_name = kind_display.strip()[: LIMITS.display_name_chars]
    if len(json.dumps(extras, ensure_ascii=False).encode("utf-8")) > LIMITS.extras_bytes:
        # 目前只有 hook 的 rules 可能撑大 extras:超限时丢掉重字段保底,
        # 详情页时间线降级,列表/同步的行大小从此有硬上限
        extras = {k: v for k, v in extras.items() if k != "rules"}
        extras["rules_truncated"] = True
    return Manifest(
        name=mname,
        display_name=display_name,
        version=version,
        description=description,
        keywords=tuple(k.strip() for k in keywords if k.strip()),
        extras=extras,
    )


_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _check_path(kind: RegistryKind, path: str) -> None:
    parts = path.split("/")
    if len(parts) > 8 or any(not _SEGMENT_RE.fullmatch(p) or p in (".", "..") for p in parts):
        raise ArtifactError(f"非法路径: {path!r}(每段只含字母数字 . _ -,不以 . 开头)")
    if not path_allowed(kind, path):
        raise ArtifactError(f"不允许的文件: {path}(只接受 {kind.label} 声明的文件类型)")


# -------------------------------------------------------- kind 专属校验 ----


#: 平台自己解释的扩展命名空间——显示元数据、配置声明、MCP 认证都放这里,
#: 与 ba 的 ``plugin_display`` / ``plugin_config`` / ``plugin_mcp`` 同一个约定。
BLADE_NAMESPACE = "cn.com.bladeai.agent"


@lru_cache(maxsize=None)
def _schema(name: str) -> dict:
    return json.loads((Path(__file__).parent / name).read_text("utf-8"))


def _schema_error(schema: dict, payload: object, what: str) -> None:
    err = next(Draft202012Validator(schema).iter_errors(payload), None)
    if err is None:
        return
    where = ".".join(str(part) for part in err.path) or "根对象"
    raise ArtifactError(f"{what} 不符合 Agent Plugins 1.0.0({where}): {err.message}")


def _plugin_extra(files: dict[str, bytes], manifest: dict) -> dict:
    """按官方 Agent Plugins 1.0.0 schema 卡住插件包。

    与 ba 的 ``validate_plugin_manifest_bytes`` 同一份 schema、同一套归一:未知顶层
    字段丢弃、``extensions`` 内容不参与核心校验(规范 §8.1 把命名空间内容留给各实现方)。
    准入必须与运行时同口径——BH 放行而 ba 装不上的包,用户只会看到装不上却查不出原因。
    """
    schema = _schema("plugin.schema.json")
    payload = {k: v for k, v in manifest.items() if k in schema["properties"] and k != "extensions"}
    # JSON Schema 的 pattern 是 search 语义(``$`` 还放过结尾换行),但通用 NAME_RE 已经
    # fullmatch 过同一个 name,不必在这里重复兜底
    _schema_error(schema, payload, "plugin.json")

    if (raw := files.get("mcp.json")) is not None:
        try:
            mcp = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise ArtifactError(f"mcp.json 不是合法 UTF-8 JSON: {exc}") from exc
        # 这里必须拒而不是降级:ba 遇到不合规的 mcp.json 只是跳过投影,插件照样装得上,
        # 但一个工具都没有——作者看不到任何错误,用户看到的是"装了却不能用"
        _schema_error(_schema("mcp.schema.json"), mcp, "mcp.json")
        servers = sorted(mcp.get("mcpServers") or {})
    else:
        servers = []

    skills = sorted(
        p.split("/")[1]
        for p in files
        if p.count("/") == 2 and p.startswith("skills/") and p.endswith("/SKILL.md")
    )
    blade = manifest.get("extensions", {}).get(BLADE_NAMESPACE, {})
    if not isinstance(blade, dict):
        blade = {}
    return {
        "skills": skills,
        "has_mcp": "mcp.json" in files,
        "mcp_servers": servers,
        "has_config": f"{BLADE_NAMESPACE}/config.schema.json" in files,
        # 界面资源只认包根与 ui/ 下的 html:docs/ 里的说明文档也是 .html,
        # 拿它点亮"交互卡片"等于在详情页承诺一个并不存在的能力
        "has_app": any(
            p.lower().endswith(".html") and ("/" not in p or p.startswith("ui/")) for p in files
        ),
        # 顶层 display_name 在 1.0.0 里是非法字段(ba 直接丢弃),显示名只认命名空间;
        # 这里连回退值一起给出,避免 BH 列表显示的名字与会话里看到的不是同一个
        "display_name": name if isinstance(name := blade.get("display_name"), str) and name.strip() else manifest["name"],
    }


def _workflow_extra(files: dict[str, bytes], manifest: dict) -> dict:
    kind = manifest.get("kind", "code")
    if kind not in ("code", "dsl"):
        raise ArtifactError("workflow.json 的 kind 只能是 code 或 dsl")
    if kind == "dsl":
        if "main.py" in files:
            raise ArtifactError("结构化工作流不接受 main.py(它由 flow.json 编译生成)")
        raw = files.get("flow.json")
        if raw is None:
            raise ArtifactError("结构化工作流必须包含 flow.json")
        try:
            parse_flow(raw)
        except FlowError as exc:
            raise ArtifactError(f"flow.json 不合法: {exc}") from exc
    elif "main.py" not in files:
        raise ArtifactError("代码工作流必须包含 main.py")
    return {"kind": kind, "has_flow": "flow.json" in files}


def _workflow_derive(files: dict[str, bytes], manifest: dict) -> dict[str, bytes]:
    if manifest.get("kind") == "dsl":
        return {"main.py": compile_flow(parse_flow(files["flow.json"])).encode("utf-8")}
    return {}


def _hook_extra(files: dict[str, bytes], manifest: dict) -> dict:
    hooks = manifest.get("hooks")
    if not (isinstance(hooks, dict) and hooks):
        raise ArtifactError("hook.json 必须包含非空 hooks 对象")
    rules: dict[str, list] = {}
    entry_count = 0
    for event, groups in hooks.items():
        if event not in HOOK_EVENTS:
            raise ArtifactError(f"未知事件: {event}(可用: {', '.join(HOOK_EVENTS)})")
        if not (isinstance(groups, list) and groups):
            raise ArtifactError(f"{event} 必须是非空规则数组")
        cleaned = []
        for group in groups:
            if not isinstance(group, dict):
                raise ArtifactError(f"{event} 的规则必须是对象")
            matcher = group.get("matcher", "")
            if not isinstance(matcher, str):
                raise ArtifactError(f"{event} 的 matcher 必须是字符串")
            entries = group.get("hooks")
            if not (isinstance(entries, list) and entries):
                raise ArtifactError(f"{event} 的规则必须含非空 hooks 数组")
            commands = []
            for entry in entries:
                if not isinstance(entry, dict) or entry.get("type", "command") != "command":
                    raise ArtifactError(f"{event} 的 hook 条目只支持 type=command")
                command = entry.get("command")
                if not (isinstance(command, str) and command.strip()):
                    raise ArtifactError(f"{event} 的 hook 条目缺少 command")
                timeout = entry.get("timeout", 60)
                if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
                    raise ArtifactError(f"{event} 的 timeout 必须是数字")
                if not LIMITS.hook_timeout_min <= timeout <= LIMITS.hook_timeout_max:
                    raise ArtifactError(
                        f"{event} 的 timeout 必须在 {LIMITS.hook_timeout_min}~{LIMITS.hook_timeout_max} 秒"
                    )
                commands.append({"command": command, "timeout": timeout})
                entry_count += 1
            cleaned.append({"matcher": matcher, "commands": commands})
        rules[event] = cleaned
    if entry_count > LIMITS.hook_entries_per_artifact:
        raise ArtifactError(f"hook 条目超过上限 {LIMITS.hook_entries_per_artifact}")
    events = [e for e in HOOK_EVENTS if e in rules]
    return {"events": events, "entry_count": entry_count, "can_deny": "PreToolUse" in rules, "rules": rules}


PLUGIN = RegistryKind(
    slug="plugins", label="插件", manifest="plugin.json",
    allowed_dirs=("skills", "assets", "docs", "ui"), validate_extra=_plugin_extra,
    allowed_suffixes=PLUGIN_SUFFIXES, allowed_dir_re=NAMESPACE_DIR_RE, free_dirs=True,
)
WORKFLOW = RegistryKind(
    slug="workflows", label="工作流", manifest="workflow.json",
    allowed_dirs=("assets", "docs", "lib"), validate_extra=_workflow_extra,
    derive_files=_workflow_derive,
)
HOOK = RegistryKind(
    slug="hooks", label="Hook", manifest="hook.json",
    allowed_dirs=("assets", "docs", "scripts"), validate_extra=_hook_extra,
)
KINDS: dict[str, RegistryKind] = {k.slug: k for k in (PLUGIN, WORKFLOW, HOOK)}

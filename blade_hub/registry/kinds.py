"""三类资源的配置——plugin / workflow / hook 只是 RegistryKind 的三个实例。

设计文档 §2.2。除此文件外,代码里不允许出现 ``if kind == "hooks"`` 这类特判;
类型差异全部通过这里的字段与回调表达。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
STEP_ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")

HOOK_EVENTS = ("ChatStart", "SkillStart", "PreToolUse", "PostToolUse", "SkillEnd", "Stop")

# 文件白名单:后缀 + 允许出现的顶层目录。不维护敏感文件黑名单(设计 §2.3 第 2 条)。
_TEXT_SUFFIXES = (".md", ".json", ".py", ".sh", ".txt", ".yaml", ".yml", ".toml", ".csv")
_ASSET_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp")
# MCP Apps 的界面资源随包交付(ui:// 由 Host 取回后落成 resourceHTML),插件必须能带 .html。
PLUGIN_SUFFIXES = _TEXT_SUFFIXES + _ASSET_SUFFIXES + (".html",)

# Agent Plugins 1.0.0 的扩展命名空间目录:反向域名,内容归各实现方解释
# (本平台读 ``cn.com.bladeai.agent/``)。分发方原样承载,不替别的实现方做删减。
NAMESPACE_DIR_RE = re.compile(r"^[a-z][a-z0-9-]*(?:\.[a-z0-9-]+){2,}$")

# 插件作者自组织代码用的普通目录名（server/、lib/、py/…）：只要不隐藏、不带路径分隔符
# 即可。内容门槛仍然是**文件后缀白名单**，目录名不承担安全语义。
SAFE_DIR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
# 这些目录只会增重、从不属于交付物：显式拒收，避免把 node_modules/__pycache__ 打进来。
RESERVED_DIRS = frozenset({"node_modules", "__pycache__", "venv", "dist", "build"})


@dataclass(frozen=True, slots=True)
class RegistryKind:
    slug: str  # 路由段 & 落盘目录:plugins / workflows / hooks
    label: str
    manifest: str
    # 顶层允许的目录名;根目录文件只按后缀白名单
    allowed_dirs: tuple[str, ...]
    # kind 专属校验:拿到 (files, manifest) 返回 extras(详情页差异信息)
    validate_extra: Callable[[dict[str, bytes], dict], dict]
    # 分发时注入的派生文件(DSL workflow 的 main.py);None = 无
    derive_files: Callable[[dict[str, bytes], dict], dict[str, bytes]] | None = None
    allowed_suffixes: tuple[str, ...] = field(default=_TEXT_SUFFIXES + _ASSET_SUFFIXES)
    # 额外放行的顶层目录形状(插件用它承载扩展命名空间);None = 只认 allowed_dirs
    allowed_dir_re: re.Pattern[str] | None = None
    # 是否允许作者自组织的普通目录名(见 SAFE_DIR_RE);目录名放行不代表文件类型放行,
    # 每个文件仍然要过后缀白名单。workflow/hook 保持目录白名单不放开。
    free_dirs: bool = False


def _extra_dir_allowed(kind: RegistryKind, name: str) -> bool:
    """顶层目录不在 allowed_dirs 时，判断它是否属于额外放行的形状。"""
    if kind.allowed_dir_re is not None and kind.allowed_dir_re.fullmatch(name):
        return True  # 反向域名命名空间，例如 cn.com.bladeai.agent
    if not kind.free_dirs:
        return False
    if name.lower() in RESERVED_DIRS or name.startswith("."):
        return False
    return bool(SAFE_DIR_RE.fullmatch(name))


def path_allowed(kind: RegistryKind, path: str) -> bool:
    parts = path.split("/")
    if len(parts) > 1 and parts[0] not in kind.allowed_dirs:
        if not _extra_dir_allowed(kind, parts[0]):
            return False
    name = parts[-1]
    if name == kind.manifest or name in ("SKILL.md", "mcp.json"):
        return True
    return name.lower().endswith(kind.allowed_suffixes)

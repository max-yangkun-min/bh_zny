"""软件工厂模板中心（gitea-native）。

模板和 skill / solution 一样就是一个 gitea repo，只不过 repo 里有一份 `manifest.json`
和一批演示素材用于展示。repo 名带 `template--` 前缀，前缀只活在 gitea 一侧——对外
id 一律是 `<owner>/<slug>`。

可见性与 skill 同源，由 Gitea 真实判定，三种来源：

- **预置精选**：presets.yaml 里声明 ``repo_prefix: template--`` 的 preset org，
  启动期 bootstrap 灌入，所有人（含匿名）可见；
- **个人空间**：用户自己传的，仅本人可见（仓库建成 private）；
- **组织空间**：org 成员可见。

**不做点对点分享**——「给别人用」走组织。分享要在 BH 表与 gitea 协作者两个存储之间
维护一个派生标记，是并发问题的唯一来源；而模板是一次性拿走的脚手架，不像 skill 那样
需要"装了长期用、作者更新自动同步"。真有需求再单独做。

仅 gitea 模式提供；本地模式只保留 skill / solution。
"""

import logging
import re

_logger = logging.getLogger(__name__)

# 对外 slug 的合法形状——与 Gitea 的 repo 名规则一致（字母数字开头，其后字母数字
# . _ -）。**列表准入和路由校验必须共用它**：两边各写一套的话，会出现
# 「列表里列得出、点进去 400」这种最难查的不一致。
# re.ASCII 是必须的：默认 `\w` 认 Unicode，`a模板` 这种会被判合法，之后原样送去
# 建仓库，被 Gitea 拒掉再以「重名冲突」的面目报给用户——错得还很误导。
_SLUG_RE = re.compile(r"^[A-Za-z0-9][\w.-]*$", re.ASCII)

TEMPLATE_REPO_PREFIX = "template--"
MANIFEST_FILENAME = "manifest.json"

_warned_legacy_org = False


def preset_orgs() -> list[str]:
    """模板的预置 org：presets.yaml 里声明 ``repo_prefix: template--`` 的那些。

    一个都没声明时回退到 ``settings.software_factory_org``——本改动之前模板固定住在
    那个 org 里，运维升级时若没同步改配置，存量目录会对匿名与非成员静默消失。
    **兜底必须读配置值而不是写死默认名**，否则自定义过该配置的环境照样全丢。
    运维显式声明后兜底自动失效。
    """
    global _warned_legacy_org
    from ..config import settings
    from ..gitea import service as gitea_service

    orgs = gitea_service.preset_org_names(TEMPLATE_REPO_PREFIX)
    if orgs:
        return orgs
    legacy = (settings.software_factory_org or "").strip()
    if not legacy:
        return []
    if not _warned_legacy_org:
        _warned_legacy_org = True
        _logger.warning(
            "presets.yaml 未声明任何 repo_prefix: %s 的 org，暂回退到 %r。"
            "请在 presets.yaml 里显式声明模板 org。",
            TEMPLATE_REPO_PREFIX, legacy,
        )
    return [legacy]


def to_repo_name(slug: str) -> str:
    """对外 slug → gitea repo 名。

    **不做幂等**：外部 slug 不该自带前缀（路由层已拒绝），否则 `owner/template--x`
    会被 alias 到本应暴露为 `owner/x` 的仓库——边界泄漏。
    """
    return f"{TEMPLATE_REPO_PREFIX}{slug}"


def to_slug(repo_name: str) -> str | None:
    """gitea repo 名 → 对外 slug。非模板仓库 / 空后缀返回 None。"""
    if not repo_name.startswith(TEMPLATE_REPO_PREFIX):
        return None
    return repo_name[len(TEMPLATE_REPO_PREFIX):] or None


# 能被 /media 端点服务的扩展名。白名单挡掉 .svg / .html / .js 等能在同源执行脚本
# 的类型（防存储型 XSS）。**manifest 裁剪与素材路由必须共用它**：只在路由侧判的话，
# 接口会宣称一个打不开的素材，界面上就是一张裂图，而不是设计好的优雅降级。
MEDIA_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico",
    ".mp4", ".webm", ".mov", ".ogg", ".mp3", ".wav",
}


def safe_rel_path(rel: str) -> str | None:
    """规范化仓库内相对路径；非法（空 / 绝对 / 含 `..` 段 / 敏感文件）返回 None。"""
    from ..gitea import service as gitea_service

    rel = (rel or "").strip().lstrip("/")
    if not rel or any(seg in ("", ".", "..") for seg in rel.split("/")):
        return None
    return None if gitea_service.is_sensitive_archive_path(rel) else rel


def is_servable_media(path: str) -> bool:
    """这个相对路径能不能作为素材被服务出去（路径安全 + 扩展名白名单）。"""
    safe = safe_rel_path(path)
    if safe is None:
        return False
    ext = ("." + safe.rsplit(".", 1)[-1].lower()) if "." in safe else ""
    return ext in MEDIA_EXTS


def is_valid_slug(slug: str) -> bool:
    """这个对外 slug 能不能被路由接受。列表与路由共用，见 _SLUG_RE 注释。"""
    return bool(slug) and bool(_SLUG_RE.match(slug))


def is_template_repo(repo_name: str) -> bool:
    return to_slug(repo_name) is not None

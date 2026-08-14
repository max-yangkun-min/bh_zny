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

_logger = logging.getLogger(__name__)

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


def is_template_repo(repo_name: str) -> bool:
    return to_slug(repo_name) is not None

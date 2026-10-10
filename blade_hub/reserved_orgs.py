"""平台保留的 org 名——普通用户既不许创建、也不许往里放东西。

**为什么单独一个模块**：这个问题在同一个 PR 里错了三次，每次都是"只在一处判对了"：

1. 模板上传守卫只查 presets.yaml 声明的 org，漏了兜底 org；
2. `/skills/orgs` 的可写集合按资源类型过滤，把模板 preset org 漏成了"用户自己的 org"；
3. `POST /api/orgs` 压根没判，于是抢注 → 直接 git push → 内容以"官方预置"身份对匿名可见。

根因是同一个判断散在三处、各自演化。凡是要回答「这个 org 名是不是平台的」，都必须
调这里，不要在调用点重新拼一遍集合。

**但也别把它当万能钥匙**：「预置 org」这个说法在不同语境下其实是三个不同的集合，
合并它们比重复它们更危险——重复至少还看得见。

    匿名能读这个 org 吗？   → 各资源自己的 gitea_service.preset_org_names(prefix)
    这名字是不是平台保留的？ → 本模块
    这 org 是不是用户自己的？→ gitea_service.is_any_preset_org()

曾经把前两个合并过一次：读白名单跟着变成「任意预置 org」，于是模板 org 里一个私有
的 skill-- 仓库就能被 skill 的匿名请求用 admin token 读出来。

保留集 = presets.yaml 里声明的全部 preset org（与资源类型无关）＋ 软件工厂模板的兜底
org（presets.yaml 未声明模板 org 时才存在，它同样对匿名可见，所以同样必须保留）。
"""

from __future__ import annotations

from .gitea import service as gitea_service
from .software_factory import preset_orgs as _template_preset_orgs


# bh 自己用的私有 org：删除的归档区（skill_archive.ARCHIVE_ORG）、离职副本的中转区
# （skill_lifecycle.STAGING_ORG）。被用户抢注了，归档 / 送副本就一直用不了
INFRA_ORGS = frozenset({"bh-archive", "bh-departure-staging"})


def reserved_org_names() -> set[str]:
    """平台保留的 org 名集合（原样大小写，供展示/日志）。"""
    return set(gitea_service.all_preset_orgs()) | set(_template_preset_orgs()) | set(INFRA_ORGS)


def is_reserved_org(name: str) -> bool:
    """判定必须**大小写不敏感**。

    Gitea 解析 org 名时不区分大小写：保留名是 `software-factory` 时，用户建一个
    `Software-Factory` 能通过逐字比较，但匿名请求用小写的 preset owner 去问，
    Gitea 会解析到同一个 org——于是抢注照旧成立，只是换了个大小写。
    """
    folded = name.casefold()
    # bo 投影出来的渠道 / 公司 org 也是平台空间：用户不能拿这两个前缀抢注，也不能在
    # 渠道 org 里直接建 skill（精选只由渠道管理员经收录放进去）。
    if folded.startswith(gitea_service.POOL_ORG_PREFIX) or folded.startswith(gitea_service.COMPANY_ORG_PREFIX):
        return True
    return any(reserved.casefold() == folded for reserved in reserved_org_names())

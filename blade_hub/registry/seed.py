"""启动 seed:把仓库内 ``registry/builtin/<kind>/<name>/`` 写成 owner=builtin 的资源。

幂等:每次启动覆盖(内容随镜像版本走)。builtin 只读,用户只能切换安装开关。
"""

from __future__ import annotations

import logging
from pathlib import Path

from sqlmodel.ext.asyncio.session import AsyncSession

from . import storage
from .models import BUILTIN_OWNER
from .validate import KINDS

logger = logging.getLogger(__name__)
BUILTIN_DIR = Path(__file__).parent / "builtin"


def _read_dir(base: Path) -> dict[str, bytes]:
    return {p.relative_to(base).as_posix(): p.read_bytes() for p in sorted(base.rglob("*")) if p.is_file()}


async def seed_builtin(session: AsyncSession) -> int:
    stray = storage.cleanup_stray_dirs()
    if stray:
        logger.warning("清理了 %d 个上次崩溃遗留的临时目录", stray)
    # v2 独立工作流已并入 skill 的 flows/:清掉旧库里遗留的 workflows 行与目录
    retired = await storage.purge_retired_kind(session, "workflows")
    if retired:
        logger.warning("清理了 %d 个已下线的 v2 工作流资源", retired)
    fixed = await storage.reconcile_packages(session, KINDS)
    if fixed:
        logger.warning("恢复了 %d 个提交前崩溃遗留的旧版包", fixed)
    count = 0
    # 缺席判定用"目录在不在镜像里",不是"这次发布成没成"——新版包校验失败时
    # 目录仍在,旧版必须继续服务,绝不能因为 seeded 没记上就被当成已下架删掉
    present: set[tuple[str, str]] = set()
    for slug, kind in KINDS.items():
        root = BUILTIN_DIR / slug
        if not root.is_dir():
            continue
        for item in sorted(root.iterdir()):
            if not item.is_dir():
                continue
            present.add((slug, item.name))
            try:
                await storage.publish(session, BUILTIN_OWNER, kind, item.name, _read_dir(item), overwrite=True)
                count += 1
            except Exception:
                logger.exception("内置资源 %s/%s 不合格,跳过(旧版继续服务)", slug, item.name)
    # 升级删掉/改名的 builtin 不能永远挂在库里可见可装:对账种子全集,清掉缺席的行
    removed = await storage.remove_builtins_absent_from(session, KINDS, present)
    if removed:
        logger.warning("清理了 %d 个不再随镜像发布的内置资源", removed)
    return count

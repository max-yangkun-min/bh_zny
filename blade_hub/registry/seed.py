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
    fixed = await storage.reconcile_packages(session, KINDS)
    if fixed:
        logger.warning("恢复了 %d 个提交前崩溃遗留的旧版包", fixed)
    count = 0
    for slug, kind in KINDS.items():
        root = BUILTIN_DIR / slug
        if not root.is_dir():
            continue
        for item in sorted(root.iterdir()):
            if not item.is_dir():
                continue
            try:
                await storage.publish(session, BUILTIN_OWNER, kind, item.name, _read_dir(item), overwrite=True)
                count += 1
            except Exception:
                logger.exception("内置资源 %s/%s 不合格,跳过", slug, item.name)
    return count

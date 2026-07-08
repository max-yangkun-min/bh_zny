"""预热(bootstrap)时把种子目录里的模板包 commit 成 gitea repo。

对标 bootstrap.py 的 preset 播种：创建专用 org + 每个模板一个 `template--<slug>` repo，
一次 commit 推全部文件（manifest.json + assets 二进制 + scaffold），幂等（已存在跳过）。
只在 gitea 模式、由 lifespan 调用一次。
"""

from __future__ import annotations

import base64
import json
import logging
from pathlib import Path
from typing import Any

from ..bootstrap import _iter_repo_files  # 复用同一套 noise 过滤 + 5MB 上限
from ..config import settings
from ..gitea.client import GiteaClient
from ..gitea.errors import GiteaError
from ..gitea.runtime import get_gitea_client
from . import MANIFEST_FILENAME, ORG_DISPLAY_NAME, to_gitea_template_repo

logger = logging.getLogger(__name__)

_SEED_TOPICS = ["preset", "software-factory-template"]


def _seed_root() -> Path:
    override = settings.software_factory_path.strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parent / "presets"


def _manifest_title(pkg_dir: Path) -> str | None:
    p = pkg_dir / MANIFEST_FILENAME
    if not p.is_file():
        return None
    try:
        raw = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        logger.exception("种子模板 manifest 解析失败 %s", p)
        return None
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "").strip()
    return title or None


async def _ensure_org(client: GiteaClient, token: str, org: str) -> bool:
    if await client.get_org(org, token=token) is not None:
        return False
    await client.create_org(
        org, token=token, description="官方软件工厂模板", visibility="public",
        full_name=ORG_DISPLAY_NAME,
    )
    return True


async def _ensure_template_repo(
    client: GiteaClient, token: str, org: str, slug: str, pkg_dir: Path, title: str
) -> bool:
    """True = 本次新建并 push；False = 已存在跳过。失败回滚删 repo（对齐 bootstrap）。"""
    repo = to_gitea_template_repo(slug)
    if await client.get_repo(org, repo, token=token) is not None:
        return False
    await client.create_repo_in_org(
        org, repo, token=token, description=title, private=False,
        auto_init=False, default_branch="main",
    )
    files = [
        {"operation": "create", "path": rel, "content": base64.b64encode(raw).decode("ascii")}
        for rel, raw in _iter_repo_files(pkg_dir)
    ]
    if not files:
        logger.error("模板 %s/%s 无有效种子文件，回滚", org, repo)
        await _rollback(client, token, org, repo)
        return False
    try:
        await client.batch_contents(
            org, repo, files=files,
            message=f"seed software-factory template: {slug} ({len(files)} files)",
            branch="main", token=token,
        )
    except GiteaError:
        logger.exception("上传模板种子失败 %s/%s，回滚", org, repo)
        await _rollback(client, token, org, repo)
        return False
    try:
        await client.replace_repo_topics(org, repo, _SEED_TOPICS, token=token)
    except GiteaError:
        logger.exception("写模板 topics 失败 %s/%s", org, repo)
    return True


async def _rollback(client: GiteaClient, token: str, org: str, repo: str) -> None:
    try:
        await client.delete_repo(org, repo, token=token)
    except GiteaError:
        logger.exception("回滚删模板 repo 失败 %s/%s——需运维手工清理", org, repo)


async def seed_templates() -> dict[str, Any]:
    """幂等播种软件工厂模板。lifespan 在 gitea 模式调用一次。"""
    client = get_gitea_client()
    if client is None:
        return {"skipped": True, "reason": "gitea-not-configured"}
    token = settings.gitea_admin_token
    if not token:
        logger.warning("GITEA_ADMIN_TOKEN 未配置——跳过软件工厂模板播种")
        return {"skipped": True, "reason": "admin-token-missing"}
    root = _seed_root()
    if not root.is_dir():
        logger.warning("软件工厂种子目录不存在：%s", root)
        return {"skipped": True, "reason": "seed-root-missing"}

    org = settings.software_factory_org
    stats = {"org_created": False, "repos_created": 0, "repos_existing": 0, "skipped_invalid": 0}
    try:
        stats["org_created"] = await _ensure_org(client, token, org)
    except GiteaError:
        logger.exception("创建软件工厂 org 失败 %s——跳过播种", org)
        return {"skipped": True, "reason": "org-create-failed"}

    for pkg_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        title = _manifest_title(pkg_dir)
        if not title:
            stats["skipped_invalid"] += 1
            continue
        try:
            created = await _ensure_template_repo(client, token, org, pkg_dir.name, pkg_dir, title)
        except GiteaError:
            logger.exception("播种模板失败 %s", pkg_dir.name)
            continue
        stats["repos_created" if created else "repos_existing"] += 1
    logger.info("软件工厂模板播种完成 org=%s: %s", org, stats)
    return stats

"""Gitea 环境复位脚本——把旧架构「改挂载 + 重启」的一键复位习惯找回来。

新架构下 skill 是 Gitea 里的持久化状态，重启 bh 不会清理。本脚本用 admin
token 调 Gitea API 做可选的清理 + 重新播种。

用法（默认 dry-run，只打印不动手；加 --yes 才真删）：

    # 预览：预置会被重置成什么、哪些用户垃圾会被删
    uv run python -m scripts.gitea_reset --all

    # 把预置 org 下所有 repo 删掉再按 presets.yaml 重新播种
    uv run python -m scripts.gitea_reset --presets --yes

    # 删掉所有非预置 namespace 的测试 repo（fork/自建的垃圾），预置不动
    uv run python -m scripts.gitea_reset --user-junk --yes

    # 两者都做
    uv run python -m scripts.gitea_reset --all --yes

环境变量（与 bh 一致，从 .env 读）：
    SKILL_REGISTRY_GITEA_BASE_URL
    SKILL_REGISTRY_GITEA_ADMIN_TOKEN
    SKILL_REGISTRY_PRESETS_YAML_PATH
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from skill_registry.bootstrap import run_bootstrap
from skill_registry.config import settings
from skill_registry.gitea import service as gitea_service
from skill_registry.gitea.errors import GiteaError
from skill_registry.gitea.runtime import close_gitea_client, get_gitea_client

logging.basicConfig(level=logging.INFO, format="%(message)s")
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)
logger = logging.getLogger("gitea_reset")


async def _all_repos(client, token: str) -> list:
    """admin token 列出 Gitea 上全部 repo（含私有）。"""
    repos = []
    page = 1
    while True:
        # /repos/search 带 admin token 能看到所有 repo
        chunk = await client.search_repos(token=token, page=page, limit=50)
        repos.extend(chunk)
        if len(chunk) < 50:
            break
        page += 1
    return repos


async def reset_presets(client, token: str, *, apply: bool) -> None:
    preset_orgs = gitea_service.preset_org_names()
    if not preset_orgs:
        logger.info("[presets] presets.yaml 没有 preset_orgs，跳过")
        return
    logger.info("[presets] 目标 org: %s", preset_orgs)
    for org in preset_orgs:
        try:
            repos = await client.list_repos_in_org(org, token=token, page=1, limit=200)
        except GiteaError:
            logger.warning("[presets] 列 %s 失败，跳过", org)
            continue
        for repo in repos:
            if apply:
                await client.delete_repo(org, repo.name, token=token)
                logger.info("[presets] 已删 %s/%s", org, repo.name)
            else:
                logger.info("[presets] (dry-run) 将删 %s/%s", org, repo.name)
    if apply:
        logger.info("[presets] 重新播种 ...")
        stats = await run_bootstrap()
        logger.info("[presets] bootstrap: %s", stats)
    else:
        logger.info("[presets] (dry-run) 之后会按 presets.yaml 重新播种")


async def reset_user_junk(client, token: str, *, apply: bool) -> None:
    """删掉所有 owner 不是 preset org 的 repo（用户 fork/自建的测试垃圾）。"""
    preset = set(gitea_service.preset_org_names())
    repos = await _all_repos(client, token)
    victims = [r for r in repos if r.owner_login not in preset]
    if not victims:
        logger.info("[user-junk] 没有非预置 repo，干净")
        return
    for repo in victims:
        if apply:
            await client.delete_repo(repo.owner_login, repo.name, token=token)
            logger.info("[user-junk] 已删 %s", repo.full_name)
        else:
            logger.info("[user-junk] (dry-run) 将删 %s", repo.full_name)


async def main() -> int:
    parser = argparse.ArgumentParser(description="Gitea 环境复位")
    parser.add_argument("--presets", action="store_true", help="重置预置 org（删 repo + 重新播种）")
    parser.add_argument("--user-junk", action="store_true", help="删非预置 namespace 的测试 repo")
    parser.add_argument("--all", action="store_true", help="= --presets --user-junk")
    parser.add_argument("--yes", action="store_true", help="真的执行删除（默认 dry-run）")
    args = parser.parse_args()

    do_presets = args.presets or args.all
    do_junk = args.user_junk or args.all
    if not (do_presets or do_junk):
        parser.error("至少指定 --presets / --user-junk / --all 之一")

    client = get_gitea_client()
    if client is None:
        logger.error("GITEA_BASE_URL 未配置")
        return 1
    token = settings.gitea_admin_token
    if not token:
        logger.error("GITEA_ADMIN_TOKEN 未配置")
        return 1

    if not args.yes:
        logger.info("=== DRY-RUN（不会真删；确认无误后加 --yes）===")

    try:
        # user-junk 先跑：避免重新播种的预置又被当垃圾误判（虽然 owner 过滤已排除，
        # 但顺序上先清垃圾、再重置预置更直观）
        if do_junk:
            await reset_user_junk(client, token, apply=args.yes)
        if do_presets:
            await reset_presets(client, token, apply=args.yes)
    finally:
        await close_gitea_client()

    if not args.yes:
        logger.info("=== DRY-RUN 结束，未改动任何东西 ===")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

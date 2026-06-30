"""解决方案"安装 = 收藏(star)"的共享逻辑——与 skill 对称(见 routers/me.py)。

star 表达"我装了这个方案":install_required=false 的方案进 /api/me/solutions
工作区候选;install_required=true 的方案点开直链已部署的 service_url。
"""

from __future__ import annotations

import logging

from ..gitea.client import GiteaClient
from ..gitea.errors import GiteaError
from ..gitea.models import GiteaRepo
from ..gitea.service import repo_readable
from . import from_gitea_solution_repo, is_solution_repo

logger = logging.getLogger(__name__)


async def readable_starred_solution_repos(
    client: GiteaClient, *, token: str
) -> list[GiteaRepo]:
    """用户已 star 且当前仍可读的 solution repo——逻辑同
    ``gitea_service.readable_starred_skill_repos``,只是过滤 ``solution--`` 前缀。"""
    repos: list[GiteaRepo] = []
    page = 1
    while True:
        try:
            chunk = await client.list_starred(token=token, page=page, limit=50)
        except GiteaError:
            logger.exception("list_starred 失败 page=%d", page)
            break
        for repo in chunk:
            if not is_solution_repo(repo.name):
                continue
            readable = repo_readable(repo)
            if readable is None:
                try:
                    readable = (
                        await client.get_repo(repo.owner_login, repo.name, token=token)
                        is not None
                    )
                except GiteaError:
                    readable = False
            if readable:
                repos.append(repo)
        if len(chunk) < 50:
            break
        page += 1
    return repos


async def starred_solution_full_ids(client: GiteaClient, *, token: str) -> set[str]:
    """当前用户已 star 的 solution 的对外 id 集合 {"<org>/<name>"}，用于列表/详情标 installed。"""
    out: set[str] = set()
    for repo in await readable_starred_solution_repos(client, token=token):
        name = from_gitea_solution_repo(repo.name)
        if name:
            out.add(f"{repo.owner_login}/{name}")
    return out

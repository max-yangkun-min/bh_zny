"""GiteaClient 进程级单例 + 生命周期管理。

存在的理由跟 ``auth.setup.get_auth()`` 一致——httpx.AsyncClient 持有连接池，
全应用共享一个实例最经济；lifespan 退出时统一 close。

Gitea 未配置（内部投影里没有 ``gitea``）时 ``get_gitea_client()`` 返回 None，
调用方据此走"未启用 Gitea"的降级分支。
"""

from __future__ import annotations

import logging

from ..config import settings
from ..endpoints import optional_service_url
from .client import GiteaClient

logger = logging.getLogger(__name__)

_client: GiteaClient | None = None


def get_gitea_client() -> GiteaClient | None:
    global _client
    if _client is not None:
        return _client
    base_url = optional_service_url("gitea")
    if not base_url:
        return None
    from .. import skill_catalog

    _client = GiteaClient(
        base_url,
        timeout=settings.gitea_http_timeout,
        on_repo_change=skill_catalog.repo_changed if skill_catalog.enabled() else None,
        on_acl_change=skill_catalog.acl_changed if skill_catalog.enabled() else None,
        on_team_members_change=skill_catalog.team_members_changed if skill_catalog.enabled() else None,
    )
    logger.info("GiteaClient initialized for %s", base_url)
    return _client


async def close_gitea_client() -> None:
    global _client
    if _client is not None:
        await _client.close()
        _client = None

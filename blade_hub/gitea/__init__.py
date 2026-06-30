"""Gitea client integration.

Skill 内容、版本、组织、用户、订阅（star）等所有持久化能力都委托给
外部 Gitea 实例。本包封装对 Gitea REST API v1 的访问，不做缓存、
不做本地落库——只是 HTTP 转发层。

主要入口:
    - GiteaClient: 长生命周期 httpx 客户端，按请求注入 token
    - GiteaError: API 调用失败时统一抛出
    - 各 Pydantic 模型: GiteaOrg / GiteaRepo / GiteaUser / GiteaRelease / GiteaContent
"""

from .client import GiteaClient
from .crypto import decrypt_pat, encrypt_pat
from .errors import GiteaError, GiteaNotFound
from .models import (
    GiteaContent,
    GiteaOrg,
    GiteaRelease,
    GiteaRepo,
    GiteaUser,
)

__all__ = [
    "GiteaClient",
    "GiteaError",
    "GiteaNotFound",
    "GiteaOrg",
    "GiteaRepo",
    "GiteaUser",
    "GiteaRelease",
    "GiteaContent",
    "encrypt_pat",
    "decrypt_pat",
]

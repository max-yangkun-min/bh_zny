"""Gitea API 错误类型。"""

from __future__ import annotations


class GiteaError(Exception):
    """Gitea API 调用失败的统一异常。"""

    def __init__(self, status_code: int, message: str, *, path: str | None = None):
        self.status_code = status_code
        self.path = path
        super().__init__(f"[{status_code}] {path or ''} {message}".strip())


class GiteaNotFound(GiteaError):
    """资源不存在（HTTP 404）。调用方常需要据此走 fallback 分支。"""

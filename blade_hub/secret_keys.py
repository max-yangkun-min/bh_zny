"""Heuristic secret-key detection.

没有 per-type schema 声明哪些字段是 secret，按字段名做模式匹配兜底。
"""

from __future__ import annotations

import re
from typing import Any

# 每条都是 regex fragment——为了同时匹配 `api_key` / `apikey` / `api-key`
# 这种常见 HTTP header 风格 (X-API-Key 之类) 和 snake_case 命名。
SECRET_KEY_PATTERNS: tuple[str, ...] = (
    r"password",
    r"passwd",
    r"secret",
    r"token",
    r"api[-_]?key",
    r"access[-_]?key",
    r"private[-_]?key",
    r"credential",
    r"auth[-_]?token",
    r"auth[-_]?secret",
    r"authorization",
    r"cookie",
    r"bearer",
    r"x-auth",
    r"dsn",
    r"connection[-_]?string",
)

_SECRET_RE = re.compile("|".join(SECRET_KEY_PATTERNS), re.IGNORECASE)


def is_secret_key(key: str) -> bool:
    return bool(_SECRET_RE.search(key))


def split_secrets(config: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Split *config* into (non_secret, secret) dicts by key heuristic.

    Secret values are coerced to strings; non-string values become "".
    """
    clean: dict[str, Any] = {}
    secrets: dict[str, str] = {}
    for key, value in config.items():
        if is_secret_key(key):
            secrets[key] = str(value) if value is not None else ""
        else:
            clean[key] = value
    return clean, secrets

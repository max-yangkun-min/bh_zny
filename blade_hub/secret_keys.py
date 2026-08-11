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
    嵌套一层 dict（典型如 ``headers``）内的 secret 子键也会被拆出，
    存为 ``"父键.子键"`` 的扁平键——否则 Authorization 这类值会随
    config_json 明文入库（adversarial-review high）。
    """
    clean: dict[str, Any] = {}
    secrets: dict[str, str] = {}
    for key, value in config.items():
        if is_secret_key(key):
            secrets[key] = str(value) if value is not None else ""
        elif isinstance(value, dict):
            sub_clean: dict[str, Any] = {}
            for sub_key, sub_value in value.items():
                if is_secret_key(str(sub_key)):
                    secrets[f"{key}.{sub_key}"] = str(sub_value) if sub_value is not None else ""
                else:
                    sub_clean[sub_key] = sub_value
            clean[key] = sub_clean
        else:
            clean[key] = value
    return clean, secrets


def merge_secrets(
    config: dict[str, Any],
    secrets: dict[str, str],
    *,
    placeholder: str | None = None,
) -> dict[str, Any]:
    """把拆分后的 secrets 合并回 config（``placeholder`` 非 None 时放占位值）。

    ``"父键.子键"`` 只在父键确实是 dict 时还原为嵌套——split_secrets 总会在
    clean 里保留父 dict，因此天然区分「嵌套 secret」与「本身带点号的顶层 secret」。
    """
    out = dict(config)
    for key, value in secrets.items():
        rendered = placeholder if placeholder is not None else value
        top, dot, sub = key.partition(".")
        parent = out.get(top)
        if dot and isinstance(parent, dict):
            out[top] = {**parent, sub: rendered}
        else:
            out[key] = rendered
    return out

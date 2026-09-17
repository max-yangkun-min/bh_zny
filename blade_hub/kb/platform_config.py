"""外部平台配置的加密读写。

config_json 里 key 类字段（api_key / token / secret…，按 secret_keys 的名字启发式判）用 Fernet 加密后落库，
和 gitea PAT 同一把 `PAT_ENCRYPTION_KEY`。读出来给引擎用时解密；给前端展示时脱敏成 ``***``。
"""

from __future__ import annotations

import json
from typing import Any

from ..gitea.crypto import decrypt_pat, encrypt_pat
from ..secret_keys import is_secret_key

_ENC_PREFIX = "enc:"


_SCALAR = (str, int, float, bool, type(None))


def dump_config(config: dict[str, Any]) -> str:
    """只收扁平的标量配置：嵌套对象里的 key（如 headers.Authorization）加密 / 脱敏 / 冻结都照顾不到，直接拒绝。"""
    out: dict[str, Any] = {}
    for k, v in config.items():
        if not isinstance(v, _SCALAR):
            raise ValueError(f"配置项 {k} 只能是字符串 / 数字 / 布尔，不支持嵌套")
        if is_secret_key(k):
            if v not in (None, ""):
                if not isinstance(v, str):
                    raise ValueError(f"配置项 {k} 是密钥，必须是字符串")
                out[k] = _ENC_PREFIX + encrypt_pat(v)
            else:
                out[k] = ""
        else:
            out[k] = v
    return json.dumps(out, ensure_ascii=False)


def load_config(config_json: str) -> dict[str, Any]:
    """解密后的配置（给引擎用，不能回给前端）。"""
    try:
        raw = json.loads(config_json or "{}")
    except ValueError:
        raw = {}
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if is_secret_key(k) and isinstance(v, str) and v.startswith(_ENC_PREFIX):
            out[k] = decrypt_pat(v[len(_ENC_PREFIX):])
        else:
            out[k] = v
    return out


def masked_config(config_json: str) -> dict[str, Any]:
    """给前端看的：key 类字段只告诉「有没有」。"""
    try:
        raw = json.loads(config_json or "{}")
    except ValueError:
        raw = {}
    return {k: ("***" if is_secret_key(k) and v else v) for k, v in raw.items()}


_IDENTITY_KEYS = ("base_url",)


def identity_keys(config: dict[str, Any]) -> set[str]:
    """决定「远端库归属」的字段：地址 + 所有 key 类字段。"""
    return {k for k in config if k in _IDENTITY_KEYS or is_secret_key(k)}


def merge_config(existing_json: str, patch: dict[str, Any], *, frozen: bool = False) -> str:
    """PATCH 语义：patch 里 key 类字段传 ``***`` 或空表示保留原值。

    frozen=True（平台已有库引用）时，改 base_url 或任何 key 类字段都拒绝（ValueError）：
    库建在哪把 key 下就归哪把 key，换了之后远端 id 全部失联。
    """
    current = load_config(existing_json)
    for k, v in patch.items():
        if is_secret_key(k) and (v in (None, "", "***")):
            continue
        if frozen and (k in _IDENTITY_KEYS or is_secret_key(k)) and current.get(k) != v:
            raise ValueError(f"平台已有知识库引用，不能修改 {k}；先删掉引用它的库再改")
        current[k] = v
    return dump_config(current)

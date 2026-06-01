"""用对称密钥（Fernet）加密存储用户的 Gitea PAT。

PAT 是用户 Gitea 账号的代签凭证，泄露等同账号失陷。落库前 Fernet 加密；
密钥从 settings.pat_encryption_key 读取，未配置时直接抛错——明文存储
不在备选项里。

生成密钥:
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""

from __future__ import annotations

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from ..config import settings


@lru_cache(maxsize=1)
def _get_fernet() -> Fernet:
    key = settings.pat_encryption_key
    if not key:
        raise RuntimeError(
            "SKILL_REGISTRY_PAT_ENCRYPTION_KEY 未配置——无法加密存储 Gitea PAT。"
            "用 `python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'` 生成一个 44 字符 base64 密钥并写入 .env。"
        )
    return Fernet(key.encode())


def assert_encryption_ready() -> None:
    """提前确认密钥可加载；调用方在做任何远端写入前先 warm 一次，避免半状态。"""
    _get_fernet()


def encrypt_pat(plaintext: str) -> str:
    """加密 PAT，返回 base64 字符串（可直接落 TEXT 列）。"""
    if not plaintext:
        raise ValueError("PAT 不能为空")
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_pat(ciphertext: str) -> str:
    """解密。密钥变了或密文损坏会抛 InvalidToken（cryptography 自带）。"""
    if not ciphertext:
        raise ValueError("密文不能为空")
    try:
        return _get_fernet().decrypt(ciphertext.encode()).decode()
    except InvalidToken as exc:
        raise RuntimeError(
            "PAT 解密失败——密钥与密文不匹配，可能是 PAT_ENCRYPTION_KEY 被替换了"
        ) from exc

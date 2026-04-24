"""BladeAuth facade wiring for skill-registry.

接入指南见 blade-oauth/sdk/python/docs/接入指南.md。本模块把 SDK 的
``BladeAuth`` 装配好:YAML 路径由 ``settings.oauth_config_yaml_path`` 给出,
provisioner 把 OIDC claims 落到本地 auth.db 并顺手给用户建私有 skill space。

``get_auth()`` 是进程级单例,运行时只构造一次;YAML 路径变化时丢弃重建。
"""

from __future__ import annotations

import logging
from pathlib import Path

from blade_auth_client import AuthConfig, BladeAuth, CasdoorClaims, LazyProvisioner
from blade_auth_client.errors import UserProvisionError

from ..config import settings
from .db import User, get_user_db

logger = logging.getLogger(__name__)


class SkillRegistryProvisioner(LazyProvisioner[User]):
    """把 Casdoor claims 落到 skill-registry 的 auth.db。

    ``provision_user`` 每个受保护请求都会被调一次(SDK 契约),所以这里只做
    幂等 upsert + 确保用户私有 skill space。首次登录的重活不在这里做。
    """

    async def provision_user(self, claims: CasdoorClaims) -> User:
        username = claims.preferred_username or claims.name or claims.email
        try:
            user = get_user_db().ensure_casdoor_user(
                claims.sub,
                username,
                claims.picture,
            )
        except Exception as exc:
            raise UserProvisionError("Failed to provision skill-registry user") from exc

        try:
            from ..registry import registry as _registry

            _registry.ensure_user_space(user.id)
        except Exception:
            logger.exception("Failed to ensure user space for %s", user.id)

        return user


_auth: BladeAuth[User] | None = None
_yaml_path_signature: str | None = None


def get_auth() -> BladeAuth[User] | None:
    """进程级单例。返回 ``None`` 表示 auth 未启用(YAML 文件不存在)。"""
    global _auth, _yaml_path_signature

    yaml_path = Path(settings.oauth_config_yaml_path)
    signature = str(yaml_path.resolve()) if yaml_path.is_file() else None

    if _auth is not None and signature == _yaml_path_signature:
        return _auth

    # YAML 不存在或路径变了 → 丢弃缓存
    _auth = None
    _yaml_path_signature = signature

    if signature is None:
        logger.info(
            "OAuth config yaml not found at %s; auth disabled",
            yaml_path,
        )
        return None

    try:
        config = AuthConfig.from_yaml(yaml_path)
    except Exception:
        logger.exception(
            "Failed to load OAuth config from %s; auth disabled",
            yaml_path,
        )
        _yaml_path_signature = None
        return None

    _auth = BladeAuth(config, provisioner=SkillRegistryProvisioner())
    logger.info(
        "BladeAuth initialized from %s (mock=%s, deploy_mode=%s)",
        yaml_path,
        config.oauth.mock,
        config.oauth.deploy_mode,
    )
    return _auth


async def close_auth_runtime() -> None:
    """兼容旧 lifespan 调用点。BladeAuth 没有需要显式释放的 HTTP 资源。"""
    global _auth, _yaml_path_signature
    _auth = None
    _yaml_path_signature = None

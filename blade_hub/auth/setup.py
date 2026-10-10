"""BladeAuth facade wiring for blade-hub.

接入指南见 blade-oauth/sdk/python/docs/接入指南.md。本模块把 SDK 的
``BladeAuth`` 装配好:YAML 路径由 ``settings.oauth_config_yaml_path`` 给出,
provisioner 把 OIDC claims 落到本地 auth.db 并顺手给用户建私有 skill space。

``get_auth()`` 是进程级单例,运行时只构造一次;YAML 路径变化时丢弃重建。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from blade_auth_client import AuthConfig, BladeAuth, CasdoorClaims, LazyProvisioner
from blade_auth_client.errors import UserProvisionError

from ..config import settings
from .db import User, get_user_db
from .gitea_provisioning import ensure_gitea_user

logger = logging.getLogger(__name__)


class BladeHubProvisioner(LazyProvisioner[User]):
    """把 Casdoor claims 落到 blade-hub 的 auth.db。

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
            raise UserProvisionError("Failed to provision blade-hub user") from exc

        # 租户归属跟着令牌走：换了组织/渠道下一次请求就更新。失败只记日志，不影响登录。
        try:
            prev_org = user.org_id
            synced = get_user_db().sync_user_tenant(
                user.id, getattr(claims, "pool_id", None), getattr(claims, "org_id", None)
            )
            if synced is not None:
                user = synced
                if synced.org_id != prev_org:
                    # 离开了原来的公司：后台向 bo 核实后处理他名下的公司 skill（设计稿 §9.2）
                    from ..skill_lifecycle import on_tenant_changed

                    on_tenant_changed(user.id, prev_org, synced.org_id)
        except Exception:
            logger.exception("Failed to sync tenant for %s", user.id)

        # Gitea 账号 + PAT 自动配发。已签过的走 fast path（一次 SELECT）；
        # 调用失败不抛——能登录但 Gitea 写操作会在后续端点报错。
        # 用户的"私有空间"现在是 Gitea 上的个人 namespace，由建账号步骤天然提供，
        # 不再有本地文件系统层面的 ensure_user_space。
        try:
            await ensure_gitea_user(user, claims, udb=get_user_db())
        except Exception:
            logger.exception("Failed to ensure Gitea account for %s", user.id)

        return user


_auth: BladeAuth[User] | None = None
_yaml_path_signature: str | None = None


def _is_production() -> bool:
    return os.environ.get("BLADE_ENV", "").strip().lower() == "production"


def _enforce_fail_close_startup_guards(config: AuthConfig) -> None:
    """启动期硬失败守卫（spec 260707-license-fail-close，与 blade-agent 对称）。

    生产环境把两类"能静默绕过 license 的部署形态"提前拦成启动失败：
      1. mock 模式（``oauth.mock``）短路真实鉴权，生产禁止（dev/local 保留）。
      2. license 门未配置：``license_base_url()``（内部投影的 oauth 地址）与
         ``license_service_token`` 缺失会让运行期校验退化成 unknown，生产必须配齐。
    """
    if not _is_production():
        return

    if bool(getattr(config.oauth, "mock", False)):
        raise RuntimeError(
            "BLADE_ENV=production 下禁止 mock 模式（oauth.mock=true）——"
            "mock 会短路真实鉴权与 license 校验。请在生产配置里设 oauth.mock=false。"
        )

    missing = []
    if not settings.license_base_url():
        missing.append("BLADE_SERVICE_OAUTH_URL")
    if not settings.license_service_token.strip():
        missing.append("BLADE_HUB_LICENSE_SERVICE_TOKEN")
    if missing:
        raise RuntimeError(
            f"BLADE_ENV=production 下 license 门必需的配置缺失: {', '.join(missing)}。"
            "缺失会导致 license 校验退化为放行。请在部署环境配齐。"
        )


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

    _enforce_fail_close_startup_guards(config)
    _auth = BladeAuth(config, provisioner=BladeHubProvisioner())
    logger.info(
        "BladeAuth initialized from %s (mock=%s, deploy_mode=%s)",
        yaml_path,
        config.oauth.mock,
        config.oauth.deploy_mode,
    )
    return _auth


async def close_auth_runtime() -> None:
    """释放 SDK 持有的校验器和共享 HTTP 连接池。"""
    global _auth, _yaml_path_signature
    auth = _auth
    _auth = None
    _yaml_path_signature = None
    if auth is not None:
        await auth.aclose()

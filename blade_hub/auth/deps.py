"""FastAPI dependencies for auth gating.

SDK 0.4+ 提供 ``BladeAuth.require()`` / ``BladeAuth.current()`` 直接用作
``Depends``;这里保留 blade-hub 自己的 deps,因为写路径还要做
``registry.ensure_user_space()`` 的 409/503 降级逻辑,不是纯鉴权。

实现上调 ``BladeAuth.verify`` + ``BladeAuth.provision`` 走 SDK 的 token/JWKS
代码路径,但把 HTTP 错误语义握在业务层。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status

from blade_auth_client import CasdoorClaims
from blade_auth_client.errors import (
    InvalidTokenError,
    JwksUnavailableError,
    UserProvisionError,
)

from ..gitea.client import GiteaClient
from ..gitea.crypto import decrypt_pat
from ..gitea.runtime import get_gitea_client
from . import bo_authz
from .db import User, get_user_db
from .license import LicenseCheckFailed, get_license_client
from .setup import get_auth

logger = logging.getLogger(__name__)


def _set_request_state(
    request: Request,
    *,
    token: str | None = None,
    claims: CasdoorClaims | None = None,
    user: User | None = None,
) -> None:
    request.state.blade_auth_token = token
    request.state.blade_auth_claims = claims
    request.state.blade_auth_user = user


def _extract_token(request: Request, cookie_name: str) -> str | None:
    authorization = request.headers.get("authorization", "")
    scheme, _, credentials = authorization.partition(" ")
    if scheme.lower() == "bearer" and credentials:
        return credentials
    cookie_value = request.cookies.get(cookie_name)
    if cookie_value:
        return cookie_value
    return None


async def _resolve_current_user(request: Request) -> User | None:
    """Verify JWT → provision user, populate request.state. Returns None if no token."""
    auth = get_auth()
    if auth is None:
        _set_request_state(request)
        return None

    token = _extract_token(request, auth.config.cookie.name)
    if token is None:
        _set_request_state(request)
        return None

    try:
        claims = await auth.verify(token)
    except InvalidTokenError as exc:
        _set_request_state(request)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        ) from exc
    except JwksUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="JWKS unavailable",
        ) from exc

    try:
        user = await auth.provision(claims)
    except UserProvisionError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to provision user",
        ) from exc

    # 整机 license 门：证书无效即拦（覆盖所有走鉴权的路径）。invalid → 403；
    # 未配置 / bo 不可达 → 放行（fail-open）。按 token 有效期缓存，每会话约一次。
    try:
        await get_license_client().require_valid_license(token)
    except LicenseCheckFailed as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"证书校验失败: {exc}",
        ) from exc

    _set_request_state(request, token=token, claims=claims, user=user)
    # 已登录请求在这里识别到 user_id。require_write_access / get_current_user 都走这里。
    # 不处理未登录：auth 关闭时本函数直接返回 None，local 由注册表 current_user 补一次。
    if user.id:
        from ..registry.storage import ensure_builtin_plugins_for_user

        await ensure_builtin_plugins_for_user(user.id)
    return user


async def get_current_user(request: Request) -> User:
    user = await _resolve_current_user(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        )
    return user


async def get_current_user_id(request: Request) -> str:
    return (await get_current_user(request)).id


async def require_admin(request: Request) -> None:
    """平台读取请求降级为拒绝。管理改动须实时确认。"""
    from ..config import settings as _settings

    if get_auth() is None or not _settings.auth_enabled():
        return

    await get_current_user(request)
    if not await bo_authz.is_platform_admin(request, fresh=request.method not in {"GET", "HEAD", "OPTIONS"}):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="需要平台管理员权限")


def caller_is_superadmin(request: Request) -> bool:
    """当前登录是不是 blade-oauth 的 superadmin。

    oauth 的用户表角色写在令牌的单数 ``role`` 上。blade-auth 验票时把它并进
    ``claims.roles``（``/api/auth/me`` 的 ``roles`` 就是这一份）。这里只认这个角色名。
    ``is_admin`` 是平台管理员标记，admin 也会带上，不能拿来当 superadmin。
    也不看用户名是不是 ``superadmin``。
    """
    claims = getattr(request.state, "blade_auth_claims", None)
    roles = getattr(claims, "roles", None) or []
    if isinstance(roles, str):
        roles = [roles]
    for item in roles:
        if isinstance(item, str) and item.strip().lower() == "superadmin":
            return True
    return False


async def require_write_access(request: Request) -> str | None:
    """写路径鉴权：未启用 auth 时放行（返回 None），否则必须登录。

    旧版的 `ensure_user_space` 已废弃——用户的私有空间现在是 Gitea 上的个人
    namespace，由 `ensure_gitea_user` 在登录回调里幂等创建。

    local runtime mode 下即使 oauth yaml 还在，也按"未启用"处理（跟
    settings.auth_enabled() 一致），保证 local dev 仍可裸写。
    """
    from ..config import settings as _settings

    if get_auth() is None or not _settings.auth_enabled():
        return None

    user = await _resolve_current_user(request)
    if user is None:
        logger.warning(
            "Write auth rejected from %s",
            request.client.host if request.client else "unknown",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized",
        )
    return user.id


async def require_authenticated_user_id(request: Request) -> str:
    """Strong-auth dependency for /me/* routes."""
    user_id = await require_write_access(request)
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    return user_id


@dataclass(frozen=True, slots=True)
class GiteaSession:
    """带凭证的 Gitea 会话上下文——供路由 ``Depends(require_gitea_session)``。

    通过这一层把"取 user / 取 client / 取并解密 PAT"打包，路由不直接接触
    加密细节，错误语义（503/500）也集中在 dep 里。
    """

    client: GiteaClient
    user: User
    username: str  # Gitea 上的用户名
    token: str  # 明文 PAT——内存里短暂存在，不落任何日志
    pool_id: str | None = None  # 本次令牌里的渠道；老令牌没带就是 None（不读用户表里存的）
    org_id: str | None = None


async def require_gitea_session(
    request: Request,
    user: User = Depends(get_current_user),
) -> GiteaSession:
    """组合 dep：登录用户 → 取 GiteaClient + 解密 PAT 后构造 session。

    失败场景:
        - GiteaClient 未配置 → 503（Gitea 集成被禁用）
        - 用户尚未拿到 PAT → 503（首登并发或 Gitea 不可达，下次重试会修）
        - 解密失败 → 500（PAT_ENCRYPTION_KEY 被替换或密文损坏）
    """
    claims = getattr(request.state, "blade_auth_claims", None)
    pool_id = getattr(claims, "pool_id", None)
    org_id = getattr(claims, "org_id", None)
    client = get_gitea_client()
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="存储后端未配置",
        )

    from ..config import settings as _settings

    # delegate 模式：每次问 bo 要当前 PAT（bo 权威）。这样管理员在 bo 撤销/重签后
    # 即时生效，不会被 bh 本地缓存的陈旧 PAT 蒙混。bo 不可达时回退本地缓存做兜底。
    sub = get_user_db().get_provider_sub(user.id) if _settings.delegate_pat_to_bo() else None
    if sub:
        from .gitea_provisioning import GiteaAccessRevoked, fetch_gitea_pat_from_bo

        try:
            username, token = await fetch_gitea_pat_from_bo(sub)
            return GiteaSession(client=client, user=user, username=username, token=token, pool_id=pool_id, org_id=org_id)
        except GiteaAccessRevoked as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="您的 Gitea 访问已被管理员撤销，请联系运维。",
            ) from exc
        except HTTPException:
            raise
        except Exception:
            # bo 不可达/出错 → 回退本地缓存（best-effort 可用性），不让 bo 抖动全挂。
            logger.warning("向 bo 取 PAT 失败 user=%s，回退本地缓存", user.id)

    creds = get_user_db().get_gitea_credentials(user.id)
    if creds is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "账号尚未配发——可能上一次登录时后端不可达或配置缺失。"
                "请稍后重试或联系运维。"
            ),
        )

    username, encrypted = creds
    try:
        token = decrypt_pat(encrypted)
    except Exception as exc:
        logger.exception("PAT 解密失败 user=%s", user.id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="凭证解密失败——加密密钥可能被替换",
        ) from exc

    return GiteaSession(client=client, user=user, username=username, token=token, pool_id=pool_id, org_id=org_id)


async def optional_user_id(request: Request) -> str | None:
    """Resolve a user_id if a valid token is present, otherwise None."""
    from ..config import settings as _settings

    auth = get_auth()
    if auth is None or not _settings.auth_enabled():
        return None
    if (
        not request.headers.get("authorization")
        and not request.cookies.get(auth.config.cookie.name)
    ):
        return None
    try:
        return await require_write_access(request)
    except HTTPException:
        return None


async def optional_user_id_strict_token(request: Request) -> str | None:
    """Like ``optional_user_id`` 但不吞 token 鉴权错误。

    场景：read 路由想兼容匿名 + 登录两种 caller，但在 token 已存在却失效/过期时，
    不能静默把请求当匿名处理——否则前端的 401 刷新逻辑没机会跑，过期 token 的
    用户会看到他自己资源神秘消失（被当成"非 owner"返 404）。
    """
    from ..config import settings as _settings

    auth = get_auth()
    if auth is None or not _settings.auth_enabled():
        return None
    if (
        not request.headers.get("authorization")
        and not request.cookies.get(auth.config.cookie.name)
    ):
        return None
    # 有 token 但无效时 require_write_access 抛 401，原样透出。
    return await require_write_access(request)

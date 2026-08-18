"""kb 路由的鉴权依赖。

- 用户票：复用 auth.deps（读 optional_user_id_strict_token，写 require_write_access）。
- 服务票：bo client_credentials 签的 ``typ=service, sub=client:<id>``，id 须在
  ``kb_trusted_service_clients`` 里。auth 未启用（本地模式）→ 放行。
"""

from __future__ import annotations

from dataclasses import dataclass

from blade_auth_client.errors import InvalidTokenError, JwksUnavailableError
from fastapi import HTTPException, Request, status

from ..auth import deps as auth_deps
from ..config import settings


@dataclass(frozen=True, slots=True)
class Caller:
    user_id: str | None  # 用户票时是用户 id；服务票时 None
    service_client: str | None  # 服务票时是 client_id
    anonymous: bool = False  # auth 关着

    @property
    def is_service(self) -> bool:
        return self.service_client is not None


def _trusted_clients() -> set[str]:
    return {c.strip() for c in settings.kb_trusted_service_clients.split(",") if c.strip()}


async def user_or_service(request: Request) -> Caller:
    """接受用户票或受信服务票；都没有 → 401（auth 关闭除外）。"""
    auth = auth_deps.get_auth()
    if auth is None or not settings.auth_enabled():
        return Caller(user_id=None, service_client=None, anonymous=True)
    token = auth_deps._extract_token(request, auth.config.cookie.name)
    if token is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unauthorized")
    try:
        claims = await auth.verify(token)
    except InvalidTokenError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unauthorized") from exc
    except JwksUnavailableError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "JWKS unavailable") from exc
    if getattr(claims, "typ", None) == "service" or str(claims.sub).startswith("client:"):
        client_id = str(claims.sub).removeprefix("client:")
        if client_id not in _trusted_clients():
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"服务身份 {client_id} 未被信任")
        return Caller(user_id=None, service_client=client_id)
    # 用户票：走标准流程（provision + license 门）
    user = await auth_deps._resolve_current_user(request)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unauthorized")
    return Caller(user_id=user.id, service_client=None)


async def require_service(request: Request) -> Caller:
    caller = await user_or_service(request)
    if not caller.anonymous and not caller.is_service:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "仅限服务调用")
    return caller

"""Service-to-service 内部接口。

bh 充当统一的 Gitea provisioning 单点：别的 app（blade-agent 等）不自己在
Gitea 建账号，而是转发「当前用户的 Casdoor JWT」来这里取该用户的 Gitea
凭证。这样全局只有 bh 一处做 casdoor_sub → gitea 用户 的映射，杜绝多 app
各自派生用户名导致的身份分裂。

安全边界：
    - 必须带 `X-Internal-Secret` header（= settings.internal_api_secret），
      常数时间比对。密钥未配置 → 整个路由 404（功能默认关闭）。
    - 必须带有效用户 JWT（Authorization Bearer 或 cookie）——返回的 PAT 永远
      是该 JWT 持有者的，调用方无法指定取别人的。
    - 两道一起拦住浏览器：前端有 cookie 但拿不到 internal secret，偷不到 PAT。

返回的是 bh 已为该用户签发并加密存储的那把 PAT（共享一把）。调用方与 bh
共享同一个 Gitea 用户身份；如需各 app 独立吊销，后续可改为按调用方现签独立
PAT（需另存 per-app token，本期未做）。
"""

from __future__ import annotations

import hmac
import logging

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel

from ..auth.db import get_user_db
from ..auth.deps import _resolve_current_user
from ..config import settings
from ..gitea.crypto import decrypt_pat

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/internal", tags=["internal"])


class GiteaCredentialsResponse(BaseModel):
    gitea_base_url: str
    gitea_username: str
    pat: str


def _require_internal_secret(request: Request) -> None:
    configured = settings.internal_api_secret
    if not configured:
        # 未配置 = 内部接口关闭；用 404 而非 403，不暴露"存在但你没权限"
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    provided = request.headers.get("x-internal-secret", "")
    if not hmac.compare_digest(provided, configured):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="invalid or missing X-Internal-Secret",
        )


@router.get("/gitea-credentials", response_model=GiteaCredentialsResponse)
async def get_gitea_credentials(request: Request):
    """取当前用户（由转发的 JWT 确定）的 Gitea 用户名 + 明文 PAT。

    用户首次出现时，_resolve_current_user 会自动触发完整 provisioning
    （含在 Gitea 建账号 + 签 PAT），所以这里不用单独再 provision 一次。
    """
    _require_internal_secret(request)

    if not settings.gitea_base_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="存储后端未配置",
        )

    # 验签转发来的用户 JWT + 触发 provisioning（首登会在 Gitea 建账号 + 签 PAT）
    user = await _resolve_current_user(request)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="需要有效的用户 token",
        )

    creds = get_user_db().get_gitea_credentials(user.id)
    if creds is None:
        # provisioning 跑了但没拿到凭证——多半是上一步 Gitea 不可达
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="账号尚未配发，请稍后重试",
        )

    username, encrypted = creds
    try:
        pat = decrypt_pat(encrypted)
    except Exception as exc:
        logger.exception("PAT 解密失败 user=%s", user.id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="无法解密凭证",
        ) from exc

    logger.info("Issued Gitea credentials for user %s to internal caller", user.id)
    return GiteaCredentialsResponse(
        gitea_base_url=settings.gitea_base_url,
        gitea_username=username,
        pat=pat,
    )

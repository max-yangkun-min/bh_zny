"""blade-oauth license 校验门。

blade-hub 在鉴权入口（``auth/deps.py`` 的 ``_resolve_current_user``）上校验整机
证书状态。证书是整机一张，blade-oauth ``/api/v1/license/validate`` 返回全局 state。

为避免每个请求都打一次 bo，按 token 缓存校验结果，TTL = 该 token 的剩余有效期
（封顶 ``_MAX_CACHE_TTL``）。语义上等于「每个登录会话校验一次」——license 中途
过期时，存量会话凭缓存的 valid 用到自己 token 过期那一刻，下次校验即被拦。

配置（``BLADE_HUB_`` 前缀，与其余 bh env 一致）：
- ``BLADE_HUB_LICENSE_URL``：bo 基址；留空则回退 ``BLADE_HUB_BO_INTERNAL_URL``。
- ``BLADE_HUB_LICENSE_SERVICE_TOKEN``：bk- service token（复用 blade-agent-license-key）。
两者任一为空则 license 门不启用（fail-open），与 local/dev 一致。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass

import httpx
import jwt

logger = logging.getLogger(__name__)

_TIMEOUT = 5.0
_MAX_CACHE_TTL = 300.0


@dataclass(frozen=True)
class _Result:
    state: str  # "valid" | "invalid" | "unknown"
    validate: bool
    message: str = ""


class LicenseCheckFailed(RuntimeError):
    pass


def _token_ttl(token: str | None) -> float:
    if not token:
        return _MAX_CACHE_TTL
    try:
        claims = jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError:
        return _MAX_CACHE_TTL
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)):
        return _MAX_CACHE_TTL
    remaining = float(exp) - time.time()
    if remaining <= 0:
        return 0.0
    return min(remaining, _MAX_CACHE_TTL)


class LicenseClient:
    def __init__(self, base_url: str | None = None, service_token: str | None = None) -> None:
        raw_base = base_url if base_url is not None else (
            os.environ.get("BLADE_HUB_LICENSE_URL")
            or os.environ.get("BLADE_HUB_BO_INTERNAL_URL", "")
        )
        self._base_url = raw_base.rstrip("/")
        self._service_token = (
            service_token
            if service_token is not None
            else os.environ.get("BLADE_HUB_LICENSE_SERVICE_TOKEN", "")
        )
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, _Result]] = {}

    def is_configured(self) -> bool:
        return bool(self._base_url and self._service_token)

    def _validate(self) -> _Result:
        if not self.is_configured():
            return _Result(state="unknown", validate=False, message="license client not configured")

        url = f"{self._base_url}/api/v1/license/validate"
        headers = {"Authorization": f"Bearer {self._service_token}"}
        try:
            resp = httpx.get(url, headers=headers, timeout=_TIMEOUT)
        except httpx.HTTPError as exc:
            logger.warning("license validate network error (fail-open): %s", exc)
            return _Result(state="unknown", validate=False, message=str(exc))

        if resp.status_code in (401, 403):
            logger.error("license validate auth failed (%d), check BLADE_HUB_LICENSE_SERVICE_TOKEN", resp.status_code)
            return _Result(state="invalid", validate=False, message=f"证书服务鉴权失败 (HTTP {resp.status_code})")
        if resp.status_code >= 500:
            logger.warning("license validate server error %d (fail-open)", resp.status_code)
            return _Result(state="unknown", validate=False, message=f"HTTP {resp.status_code}")
        if resp.status_code >= 400:
            return _Result(state="invalid", validate=False, message=f"HTTP {resp.status_code}")

        data = resp.json()
        return _Result(
            state=data.get("state", "unknown"),
            validate=data.get("validate", False),
            message=data.get("message", ""),
        )

    def _validate_cached(self, token: str | None) -> _Result:
        cache_key = token or ""
        now = time.time()
        with self._lock:
            hit = self._cache.get(cache_key)
            if hit is not None and hit[0] > now:
                return hit[1]

        result = self._validate()
        if result.state != "unknown":
            ttl = _token_ttl(token)
            if ttl > 0:
                with self._lock:
                    self._cache[cache_key] = (now + ttl, result)
        return result

    def require_valid_license(self, token: str | None = None) -> None:
        """invalid → 抛 LicenseCheckFailed；unknown（未配置/bo 不可达）→ 放行。"""
        result = self._validate_cached(token)
        if result.state == "unknown":
            return
        if not result.validate:
            raise LicenseCheckFailed(result.message or "证书无效，服务不可用")


_default_client: LicenseClient | None = None


def get_license_client() -> LicenseClient:
    global _default_client
    if _default_client is None:
        _default_client = LicenseClient()
    return _default_client


def reset_license_client() -> None:
    global _default_client
    _default_client = None

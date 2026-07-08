"""blade-oauth license 校验门。

blade-hub 在鉴权入口（``auth/deps.py`` 的 ``_resolve_current_user``）上校验整机
证书状态。证书是整机一张，blade-oauth ``/api/v1/license/validate`` 返回全局 state。

为避免每个请求都打一次 bo，按 token 缓存校验结果，TTL = 该 token 的剩余有效期
（封顶 ``_MAX_CACHE_TTL``）。语义上等于「每个登录会话校验一次」——license 中途
过期时，存量会话凭缓存的 valid 用到自己 token 过期那一刻，下次校验即被拦。

**fail-close 策略（spec 260707-license-fail-close，与 blade-agent 对称）**：
``unknown``（bo 不可达 / 5xx / 未配置）**默认拒**。唯一例外是"会话宽限"：若该
token 此前拿到过尚未过期的 ``valid`` 缓存，则在 ``unknown`` 时沿用该缓存放行——
只保护**已在线**会话不被 bo 抖动踢下线，**新会话**（无 valid 缓存）遇 ``unknown``
直接拒。生产是否配齐 license 由启动期守卫保证（见 ``blade_hub`` 启动流程）。
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

import httpx
import jwt

logger = logging.getLogger(__name__)

_TIMEOUT = 5.0
_MAX_CACHE_TTL = 300.0
# 缓存条目数达此阈值时，写入前清理过期条目（轮换的登录 token 会不断新增 key）。
_CACHE_PRUNE_THRESHOLD = 128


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
        if base_url is None or service_token is None:
            from ..config import settings

            base_url = base_url if base_url is not None else settings.license_base_url()
            service_token = (
                service_token if service_token is not None else settings.license_service_token
            )
        self._base_url = base_url.rstrip("/")
        self._service_token = service_token
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, _Result]] = {}

    def is_configured(self) -> bool:
        return bool(self._base_url and self._service_token)

    async def _validate(self) -> _Result:
        if not self.is_configured():
            return _Result(state="unknown", validate=False, message="license client not configured")

        url = f"{self._base_url}/api/v1/license/validate"
        headers = {"Authorization": f"Bearer {self._service_token}"}
        try:
            # trust_env=False：带 service token 的内部 bo 调用，别被部署/开发 shell 里的
            # HTTP(S)_PROXY 劫持去走代理（既有 gitea 内部客户端同样 trust_env=False）——
            # 否则代理不可达会吞成 unknown。unknown 现在是 fail-close（见 require_valid_license）。
            async with httpx.AsyncClient(timeout=_TIMEOUT, trust_env=False) as client:
                resp = await client.get(url, headers=headers)
        except httpx.HTTPError as exc:
            logger.warning("license validate 网络错误（unknown，交由 fail-close 判定）: %s", exc)
            return _Result(state="unknown", validate=False, message=f"证书服务不可达: {exc}")

        if resp.status_code in (401, 403):
            logger.error("license validate auth failed (%d), check BLADE_HUB_LICENSE_SERVICE_TOKEN", resp.status_code)
            return _Result(state="invalid", validate=False, message=f"证书服务鉴权失败 (HTTP {resp.status_code})")
        if resp.status_code >= 500:
            logger.warning("license validate server error %d（unknown，交由 fail-close 判定）", resp.status_code)
            return _Result(state="unknown", validate=False, message=f"证书服务异常 HTTP {resp.status_code}")
        if resp.status_code >= 400:
            return _Result(state="invalid", validate=False, message=f"HTTP {resp.status_code}")

        data = resp.json()
        return _Result(
            state=data.get("state", "unknown"),
            validate=data.get("validate", False),
            message=data.get("message", ""),
        )

    def _cached_valid(self, token: str | None) -> _Result | None:
        """只读地取该 token 未过期的缓存结果（仅 valid 会被缓存）。不回源、不写缓存。"""
        cache_key = token or ""
        now = time.time()
        with self._lock:
            hit = self._cache.get(cache_key)
            if hit is not None and hit[0] > now:
                return hit[1]
        return None

    async def _validate_cached(self, token: str | None) -> _Result:
        """带缓存的整机校验。

        缓存里只存 ``valid``：``unknown`` 从不缓存（下次请求会重试），``invalid``
        也不缓存（证书恢复后要立刻放行）。因此缓存命中必然是 valid，可直接作为
        宽限凭据。
        """
        cached = self._cached_valid(token)
        if cached is not None:
            return cached

        result = await self._validate()
        if result.state == "valid":
            now = time.time()
            ttl = _token_ttl(token)
            if ttl > 0:
                cache_key = token or ""
                with self._lock:
                    if len(self._cache) >= _CACHE_PRUNE_THRESHOLD:
                        for k in [k for k, (exp, _) in self._cache.items() if exp <= now]:
                            del self._cache[k]
                    self._cache[cache_key] = (now + ttl, result)
        return result

    async def require_valid_license(self, token: str | None = None) -> None:
        """整机 license 校验门（fail-close，spec 260707-license-fail-close）。

        - ``valid`` → 放行；
        - ``invalid`` → 抛 ``LicenseCheckFailed``；
        - ``unknown``（bo 不可达 / 5xx / 未配置）→ **默认拒**。

        开发旁路（改动 F / design §5A）：``dev_license_unlock`` 模块存在（仅源码环境，
        镜像构建时剔除并断言）且三道互锁通过时直接放行。与 blade-agent 对称。

        会话宽限由缓存本身承载：只缓存 valid，故只要该 token 有未过期 valid 缓存，
        第一步就命中返回 valid（放行），不会回源拿到 unknown。宽限窗 = valid 缓存
        有效期。缓存过期后回源，bo 仍不可达 → unknown → 拒。
        """
        if _dev_unlocked():
            return
        result = await self._validate_cached(token)
        if result.state == "valid" and result.validate:
            return
        if result.state == "invalid":
            raise LicenseCheckFailed(result.message or "证书无效，服务不可用")
        if result.state == "unknown":
            logger.warning("license unknown 且无宽限凭据，fail-close 拒绝：%s", result.message)
        raise LicenseCheckFailed(
            result.message or "证书服务不可达，且无有效宽限凭据，拒绝访问"
        )


def _dev_unlocked() -> bool:
    """开发构建专用旁路（design §5A）。模块被镜像构建剔除 → ImportError → 恒 False。"""
    try:
        from blade_hub.auth.dev_license_unlock import is_dev_unlocked
    except ImportError:
        return False
    return is_dev_unlocked()


_default_client: LicenseClient | None = None


def get_license_client() -> LicenseClient:
    global _default_client
    if _default_client is None:
        _default_client = LicenseClient()
    return _default_client


def reset_license_client() -> None:
    global _default_client
    _default_client = None

"""Live bo decisions for Hub management, with request-scoped reuse for reads."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING

import httpx
from blade_auth_client.authorization import AuthorizationClient, AuthorizationDeniedError, AuthorizationUnavailableError
from fastapi import HTTPException, Request

from ..config import settings
from ..endpoints import optional_service_url
from . import setup

if TYPE_CHECKING:
    from ..gitea.access import SkillsAccess

logger = logging.getLogger(__name__)

COMPANY_SKILL = "hub.company_skill"
POOL_FEATURED = "hub.pool_featured"
PLATFORM = "hub.platform"
_DEFINITIONS = {
    COMPANY_SKILL: ("Company skills", "org"),
    POOL_FEATURED: ("Pool featured skills", "pool"),
    PLATFORM: ("Hub platform", "global"),
}
_AUTH_PATH = "/api/v1/internal/authorization"
_LEGACY_TTL = 60.0
_key_error_logged = False

ContextKey = tuple[str, tuple[tuple[str, str], ...]]
ReadChecks = dict[ContextKey, asyncio.Task[bool | None]]


@dataclass(frozen=True, slots=True)
class _RequestSubject:
    user: object | None
    user_token: str | None
    is_admin: bool
    authz_read_checks: ReadChecks


def request_read_checks(request: Request) -> ReadChecks:
    checks = getattr(request.state, "hub_authz_read_checks", None)
    if checks is None:
        request.state.hub_authz_read_checks = checks = {}
    return checks


class _LegacyRoute(Exception):
    """bo's resource registration route is absent."""


class _FrontendResponse(Exception):
    """A pre-RBAC bo can respond to an unknown API route with its SPA."""


class _ResourceDisabled(AuthorizationDeniedError):
    """bo returned an existing but disabled resource definition."""


def _log_key_error() -> None:
    global _key_error_logged
    if not _key_error_logged:
        _key_error_logged = True
        logger.error(
            "bo 拒绝 Hub 授权服务 Key：请确认绑定 blade-hub 应用并授予 authorization:check 和 authorization:publish:hub"
        )


async def _inspect_response(response: httpx.Response) -> None:
    # SDK 暴露状态码。这里需要额外区分 Gin 的 NoRoute、应用记录不存在和 Key 缺 scope。
    path = response.request.url.path
    registering = path.endswith(f"{_AUTH_PATH}/resources")
    if registering and response.status_code in (200, 404):
        if response.headers.get("Content-Type", "").startswith("text/html"):
            raise _FrontendResponse
    is_route_candidate = response.status_code == 404 and f"{_AUTH_PATH}/" in path
    is_scope_candidate = response.status_code == 403 and path.endswith(f"{_AUTH_PATH}/check")
    if not (is_route_candidate or is_scope_candidate or (registering and response.status_code == 200)):
        return
    body = (await response.aread()).strip()
    try:
        data = response.json()
    except ValueError:
        data = None
    if is_route_candidate:
        if body == b"404 page not found" or data == {"error": "not_found", "message": "not found"}:
            if registering:
                raise _LegacyRoute
            raise AuthorizationUnavailableError("bo authorization route disappeared")
    if is_scope_candidate and data == {"error": "insufficient_scope", "required": "authorization:check"}:
        _log_key_error()
    if registering and response.status_code == 200 and isinstance(data, dict) and data.get("status") == "disabled":
        raise _ResourceDisabled("resource definition disabled")


class _Runtime:
    def __init__(self, base_url: str, service_key: str, namespace: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.http = httpx.AsyncClient(
            timeout=httpx.Timeout(5.0, connect=3.0), trust_env=False, event_hooks={"response": [_inspect_response]},
        )
        self.client = AuthorizationClient(base_url, service_key, self.http, point_namespace=namespace)
        self.lock = asyncio.Lock()
        self.legacy_until = 0.0
        self.ready: set[str] = set()
        self.definition_errors_logged: set[str] = set()
        self.has_registration_route = False
        self.points: set[ContextKey] = set()

    async def _legacy_frontend(self) -> bool:
        # 早期 bo 的 NoRoute 会返回 index.html。只有 bo 自身由路由表生成的 OpenAPI 能证实缺路由。
        try:
            response = await self.http.get(f"{self.base_url}/api/openapi.json", follow_redirects=False)
            response.raise_for_status()
            spec = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AuthorizationUnavailableError("could not verify bo registration route") from exc
        if not isinstance(spec, dict):
            return False
        info, paths = spec.get("info"), spec.get("paths")
        return (
            isinstance(info, dict) and info.get("title") == "Blade OAuth (full: routes + rich annotations)"
            and isinstance(paths, dict) and any(p.startswith("/api/v1/internal/") for p in paths)
            and not any(p.startswith(f"{_AUTH_PATH}/") for p in paths)
        )

    async def _register_resource(self, resource: str) -> bool:
        name, kind = _DEFINITIONS[resource]
        try:
            await self.client.ensure_resource_definition(resource, name, [kind], [f"{resource}.manage"])
        except (AuthorizationDeniedError, AuthorizationUnavailableError) as exc:
            status = getattr(exc, "status_code", None)
            if isinstance(exc, AuthorizationDeniedError) and status in (401, 403, 404):
                self.has_registration_route = True
                _log_key_error()
                return False
            # SDK reports an incompatible action/context contract as a denial, and bo uses 409 for conflicts.
            if not isinstance(exc, AuthorizationDeniedError) and status != 409:
                raise
            self.has_registration_route = True
            if resource not in self.definition_errors_logged:
                self.definition_errors_logged.add(resource)
                logger.error("bo 资源 %s 登记失败，资源已停用或契约冲突：%s", resource, exc)
            return False
        self.has_registration_route = True
        self.ready.add(resource)
        return True

    async def register(self, resource: str) -> bool | None:
        if resource in self.ready:
            return True
        async with self.lock:
            if resource in self.ready:
                return True
            if monotonic() < self.legacy_until:
                return None
            detected = self.has_registration_route
            try:
                registered = await self._register_resource(resource)
            except (_LegacyRoute, _FrontendResponse) as exc:
                if detected or (isinstance(exc, _FrontendResponse) and not await self._legacy_frontend()):
                    raise AuthorizationUnavailableError("could not verify bo registration route") from exc
                self.legacy_until = monotonic() + _LEGACY_TTL
                return None
            if not detected:
                # 首次确认新接口时一并登记其他契约，各自保留登记结果。
                await asyncio.gather(
                    *(self._register_resource(key) for key in _DEFINITIONS if key != resource),
                    return_exceptions=True,
                )
            return registered

    async def ensure_point(self, resource: str, context: dict[str, str], *, refresh: bool = False) -> None:
        point = (resource, tuple(sorted(context.items())))
        if point in self.points and not refresh:
            return
        async with self.lock:
            if refresh:
                self.points.discard(point)
            if point not in self.points:
                try:
                    await self.client.ensure_resource_point(resource, context)
                except AuthorizationDeniedError as exc:
                    if getattr(exc, "status_code", None) == 403:
                        self.ready.discard(resource)
                        _log_key_error()
                    raise
                self.points.add(point)


_runtime: _Runtime | None = None


async def close() -> None:
    global _runtime
    runtime, _runtime = _runtime, None
    if runtime is not None:
        await runtime.http.aclose()


async def is_platform_admin(
    access: SkillsAccess | Request, *, fresh: bool, legacy_check: Callable[[bool], Awaitable[bool]] | None = None,
) -> bool:
    """Check the global platform action. Request callers must resolve the user first."""
    if isinstance(access, Request):
        if not settings.auth_enabled():
            return True
        claims = getattr(access.state, "blade_auth_claims", None)
        access = _RequestSubject(
            user=getattr(access.state, "blade_auth_user", None),
            user_token=getattr(access.state, "blade_auth_token", None),
            is_admin=bool(getattr(claims, "is_admin", False)),
            authz_read_checks=request_read_checks(access),
        )
    allowed = await platform_decision(access, fresh=fresh)
    if allowed is not None:
        return allowed
    if legacy_check is not None:
        return await legacy_check(access.is_admin)
    return access.is_admin


async def platform_decision(access: SkillsAccess | _RequestSubject, *, fresh: bool) -> bool | None:
    """Return the platform decision, with None reserved for legacy authorization."""
    return await can(access, PLATFORM, {"type": "global"}, fresh=fresh)


async def can(access: SkillsAccess | _RequestSubject, resource: str, context: dict[str, str], *, fresh: bool) -> bool | None:
    """Return None for legacy checks and share identical read-only checks within the request."""
    checks: ReadChecks | None = None if fresh else getattr(access, "authz_read_checks", None)
    if checks is None:
        return await _check(access, resource, context, fresh=fresh)
    key = (resource, tuple(sorted(context.items())))
    if key not in checks:
        checks[key] = asyncio.create_task(_check(access, resource, context, fresh=False))
    return await checks[key]


async def _check(access: SkillsAccess | _RequestSubject, resource: str, context: dict[str, str], *, fresh: bool) -> bool | None:
    global _runtime
    if resource != PLATFORM and access.user is None:
        return False
    auth = setup.get_auth() if settings.auth_enabled() else None
    if auth is None:
        return None
    if auth.config.oauth.mock:
        return True if resource == PLATFORM and (access.user is not None or access.user_token) else None
    base_url = optional_service_url("oauth")
    service_key = settings.license_service_token.strip()
    if not base_url or not service_key:
        return None
    if not getattr(access, "user_token", None):
        return False
    try:
        if _runtime is None:
            _runtime = _Runtime(base_url, service_key, auth.config.oauth.client_id)
        runtime = _runtime
        registered = await runtime.register(resource)
        if not registered:
            return registered
        if not all(context.values()):
            return False

        await runtime.ensure_point(resource, context)
        action = f"{resource}.manage"
        try:
            await runtime.client.check_resource_point(access.user_token, resource, context, action)
        except AuthorizationDeniedError as exc:
            if getattr(exc, "status_code", None) != 404:
                raise
            await runtime.ensure_point(resource, context, refresh=True)
            await runtime.client.check_resource_point(access.user_token, resource, context, action)
        return True
    except AuthorizationDeniedError:
        return False
    except AuthorizationUnavailableError as exc:
        if fresh:
            permission = "平台管理员" if resource == PLATFORM else "Skill 管理"
            raise HTTPException(status_code=503, detail=f"暂时无法确认你的{permission}权限，请稍后再试") from exc
        return False

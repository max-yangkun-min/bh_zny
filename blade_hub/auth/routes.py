"""Auth router assembly.

SDK 的 ``BladeAuth.router`` 会自动提供:
  GET  /login
  GET  /oauth/casdoor/callback
  GET  /logout   POST /logout
  GET  /me
  GET  /providers

本模块挂在 ``/api/auth`` 前缀下,同时补两条**前端仍在用的**老别名:
  GET  /api/auth/oauth/providers              → {"providers": ["casdoor"]}
  GET  /api/auth/oauth/{provider}/authorize   → 302 到 /api/auth/login
"""

from __future__ import annotations

from http.cookies import SimpleCookie
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from . import bo_authz
from .deps import get_current_user
from .setup import get_auth


def apply_auth_cookie_security(request: Request, response: Response) -> None:
    # Uvicorn 已按可信代理配置解析请求协议。HTTP 请求沿用 SDK 的显式配置。
    if request.url.scheme != "https" or "set-cookie" not in response.headers:
        return
    auth = get_auth()
    if auth is None:
        return

    cookie_names = {auth.config.cookie.name, auth.config.cookie.refresh_name}
    for index, (header, value) in enumerate(response.raw_headers):
        if header != b"set-cookie":
            continue
        cookie_header = value.decode("latin-1")
        name, _, _ = cookie_header.partition("=")
        if name not in cookie_names:
            continue
        morsel = SimpleCookie(cookie_header).get(name)
        if morsel is not None and not morsel["secure"]:
            response.raw_headers[index] = (header, value + b"; Secure")


def build_auth_router() -> APIRouter:
    from ..config import settings as _settings

    auth = get_auth()
    # 本地模式硬要求无鉴权——即使运维忘了删 OAUTH_CONFIG_YAML_PATH，也不能让
    # `/oauth/providers` 暴露 casdoor、`/me` 走 SDK 401。强制按"auth 未启用"走。
    if _settings.runtime_mode() == "local":
        auth = None

    router = APIRouter(prefix="/api/auth", tags=["auth"])

    if auth is not None:
        router.include_router(auth.router)

    @router.get("/capabilities")
    async def capabilities(request: Request, response: Response) -> dict[str, bool]:
        if _settings.auth_enabled():
            await get_current_user(request)
        response.headers["Cache-Control"] = "no-store"
        return {"platform_admin": await bo_authz.is_platform_admin(request, fresh=False)}

    @router.get("/oauth/providers")
    async def list_oauth_providers_legacy() -> dict[str, list[str]]:
        """前端 authClient.ts 用的老 shape,保留兼容。SDK 的 ``/providers``
        返回的是富对象 shape,前端不吃,所以这里独立一条。"""
        if auth is None:
            return {"providers": []}
        return {"providers": ["casdoor"]}

    @router.get("/oauth/{provider}/authorize")
    async def authorize_legacy(provider: str, request: Request, redirect_uri: str) -> Response:
        """前端 LoginPage.tsx 里 ``buildAuthorizeUrl`` 拼的是这个路径,保留兼容。
        直接 302 到 SDK 的 ``/login?next=...``。"""
        if provider != "casdoor" or auth is None:
            raise HTTPException(status_code=404, detail=f"Unknown provider: {provider}")
        if not redirect_uri:
            raise HTTPException(status_code=400, detail="Missing redirect_uri")

        base = str(request.base_url).rstrip("/")
        login_url = f"{base}/api/auth/login?{urlencode({'next': redirect_uri})}"
        return RedirectResponse(login_url, status_code=status.HTTP_307_TEMPORARY_REDIRECT)

    if auth is None:
        # auth 未启用时仍需 /logout + /me 响应,前端不至于白屏。
        @router.post("/logout")
        async def logout_disabled() -> Response:
            return Response(status_code=status.HTTP_204_NO_CONTENT)

        if _settings.runtime_mode() == "local":
            # 本地模式：返回一个固定的"本地用户"占位，让前端 AuthGuard 直接放行。
            @router.get("/me")
            async def me_local() -> dict:
                return {
                    "id": "local-user",
                    "username": "本地用户",
                    "display_name": "本地用户",
                    "avatar_url": None,
                }
        else:
            @router.get("/me")
            async def me_disabled() -> Response:
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")

    return router

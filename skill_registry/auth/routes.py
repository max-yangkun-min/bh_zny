from __future__ import annotations

from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from blade_auth_client.fastapi import router as auth_router_module

from .setup import get_auth_runtime


def build_auth_router() -> APIRouter:
    runtime = get_auth_runtime()
    router = APIRouter(prefix="/api/auth", tags=["auth"])

    if runtime.enabled and runtime.router is not None:
        router.include_router(runtime.router)

    @router.get("/oauth/providers")
    async def list_oauth_providers() -> dict[str, list[str]]:
        if not runtime.enabled:
            return {"providers": []}
        return {"providers": ["casdoor"]}

    @router.get("/oauth/{provider}/authorize")
    async def authorize(provider: str, request: Request, redirect_uri: str) -> Response:
        if provider != "casdoor" or not runtime.enabled:
            raise HTTPException(status_code=404, detail=f"Unknown provider: {provider}")
        if not redirect_uri:
            raise HTTPException(status_code=400, detail="Missing redirect_uri")

        base = str(request.base_url).rstrip("/")
        login_url = f"{base}/api/auth/login?{urlencode({'next': redirect_uri})}"
        return RedirectResponse(login_url, status_code=status.HTTP_307_TEMPORARY_REDIRECT)

    @router.get("/oauth/{provider}/callback", include_in_schema=False)
    @router.get("/oauth/{provider}/callback/", include_in_schema=False)
    async def callback_alias(provider: str, request: Request) -> Response:
        if provider != "casdoor" or not runtime.enabled:
            raise HTTPException(status_code=404, detail=f"Unknown provider: {provider}")

        query = str(request.query_params)
        base = str(request.base_url).rstrip("/")
        callback_url = f"{base}/api/auth{auth_router_module.CALLBACK_PATH}"
        if query:
            callback_url = f"{callback_url}?{query}"
        return RedirectResponse(callback_url, status_code=status.HTTP_307_TEMPORARY_REDIRECT)

    if not runtime.enabled:
        @router.post("/logout")
        async def logout_disabled() -> Response:
            return Response(status_code=status.HTTP_204_NO_CONTENT)

        @router.get("/me")
        async def me_disabled() -> Response:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Unauthorized")

    return router

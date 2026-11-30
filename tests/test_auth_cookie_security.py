from http.cookies import SimpleCookie

import httpx
import pytest
from blade_auth_client import AuthConfig, BladeAuth
from fastapi import FastAPI
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from blade_hub.auth import routes as auth_routes
from blade_hub.main import app


@pytest.mark.parametrize(
    ("scheme", "forwarded_proto", "peer", "configured_secure", "expected_secure"),
    [
        ("http", "https", "192.0.2.5", False, False),
        ("http", "https", "127.0.0.1", False, True),
        ("http", "http", "127.0.0.1", True, True),
        ("https", "http", "192.0.2.5", False, True),
    ],
)
async def test_auth_cookie_security_on_sdk_login_and_logout(
    monkeypatch, scheme, forwarded_proto, peer, configured_secure, expected_secure
):
    class Provisioner:
        async def provision_user(self, claims):
            return {"id": claims.sub}

    config = AuthConfig(
        oauth={
            "mock": True,
            "mock_users": [{"sub": "test-user"}],
            "client_id": "test",
            "client_secret": "test",
        },
        cookie={"name": "session", "refresh_name": "refresh", "secure": configured_secure},
    )
    auth = BladeAuth(config, provisioner=Provisioner())
    monkeypatch.setattr(auth_routes, "get_auth", lambda: auth)

    auth_app = FastAPI(middleware=app.user_middleware)
    auth_app.include_router(auth.router, prefix="/api/auth")
    proxied_app = ProxyHeadersMiddleware(auth_app, trusted_hosts="127.0.0.1")
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=proxied_app, client=(peer, 1234)),
            base_url=f"{scheme}://hub.example",
            headers={"X-Forwarded-Proto": forwarded_proto},
        ) as client:
            login = await client.get("/api/auth/login")
            refresh = await client.post(
                "/api/auth/refresh", headers={"Cookie": f"refresh={login.cookies['refresh']}"}
            )
            logout = await client.post("/api/auth/logout")
    finally:
        await auth.aclose()

    assert login.status_code == 302
    assert refresh.status_code == 200
    assert logout.status_code == 200
    for response in (login, refresh, logout):
        cookies = SimpleCookie()
        for header in response.headers.get_list("set-cookie"):
            cookies.load(header)
        assert set(cookies) == {"session", "refresh"}
        for morsel in cookies.values():
            assert bool(morsel["secure"]) is expected_secure
            assert morsel["httponly"]
            assert morsel["path"] == "/"
            assert morsel["samesite"] == "lax"
            if response is logout:
                assert morsel["max-age"] == "0"
    assert config.cookie.secure is configured_secure

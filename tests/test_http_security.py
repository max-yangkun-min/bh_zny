import os
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from blade_hub.main import app
from blade_hub.public_config_service import PublicAsset
from blade_hub.routers import config as config_router


@pytest.mark.parametrize("docs_source", ["default", "process", "dotenv"])
def test_docs_static_and_cors_at_startup(tmp_path, docs_source):
    (tmp_path / "index.html").write_text("<main>SPA</main>")
    (tmp_path / "app.js.MAP").write_text("source map")
    (tmp_path / "api").mkdir()
    (tmp_path / "api" / "stray").write_text("static file")

    script = """
import os
import sys
from pathlib import Path
from fastapi.testclient import TestClient
from blade_hub.main import app

client = TestClient(app)
enabled = sys.argv[1] != "default"
for path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
    response = client.get(path)
    assert response.status_code == (200 if enabled else 404), (path, response)
    if not enabled:
        assert response.json() == {"detail": "Not Found"}
        assert client.get(path + "/").status_code == 404
if enabled:
    assert client.get("/openapi.json").json()["info"]["title"] == "Blade Hub"

assert client.get("/kb?embed=1").text == "<main>SPA</main>"
assert client.get("/kb").headers["cache-control"] == "no-cache, must-revalidate"
assert "x-frame-options" not in client.get("/kb").headers
assert "content-security-policy" not in client.get("/kb").headers
(Path(os.environ["BLADE_HUB_WEB_DIST_DIR"]) / "404.html").write_text("<main>Static 404</main>")
for method, path in (
    ("GET", "/api/stray"), ("GET", "/api/missing"), ("POST", "/api/missing"),
    ("GET", "/app.js.MAP"), ("GET", "/missing.js.map"),
):
    response = client.request(method, path)
    assert response.status_code == 404, (path, response)
    assert response.json() == {"detail": "Not Found"}

for origin, allowed in (("https://listed.example:8443", True), ("https://unlisted.example", False)):
    response = client.get("/api/health", headers={"Origin": origin, "Cookie": "test=1"})
    preflight = client.options("/api/health", headers={
        "Origin": origin, "Access-Control-Request-Method": "GET",
    })
    assert response.status_code == 200
    assert preflight.status_code == (200 if allowed else 400)
    for reply in (response, preflight):
        assert reply.headers.get("access-control-allow-origin") == (origin if allowed else None)
        if allowed:
            assert reply.headers["access-control-allow-credentials"] == "true"
"""
    env = {
        **os.environ,
        "BLADE_HUB_WEB_DIST_DIR": str(tmp_path),
        "BLADE_HUB_CORS_ORIGINS": '["*", "https://listed.example:8443"]',
    }
    env.pop("BLADE_ENABLE_API_DOCS", None)
    if docs_source == "process":
        env["BLADE_ENABLE_API_DOCS"] = "true"
    if docs_source == "dotenv":
        (tmp_path / ".env").write_text("BLADE_ENABLE_API_DOCS=true\n")
    subprocess.run([sys.executable, "-c", script, docs_source], cwd=tmp_path, env=env, check=True)


def test_response_headers_preserve_public_svg_sandbox(monkeypatch):
    async def get_public_asset(_key, _version):
        return PublicAsset(
            content=b"<svg xmlns='http://www.w3.org/2000/svg'/>",
            content_type="image/svg+xml",
            etag='"svg-hash"',
            cache_control="private, max-age=31536000, immutable",
        )

    monkeypatch.setattr(config_router.public_config_service, "get_public_asset", get_public_asset)
    response = TestClient(app).get("/api/config/assets/logo_url?v=logo-1")

    assert response.status_code == 200
    assert response.headers["content-security-policy"] == "sandbox; default-src 'none'; style-src 'unsafe-inline'"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "x-frame-options" not in response.headers


def test_unhandled_error_has_security_headers(monkeypatch):
    async def fail(*_args):
        raise RuntimeError("internal test error")

    monkeypatch.setattr(config_router.public_config_service, "get_public_asset", fail)
    response = TestClient(app, raise_server_exceptions=False).get("/api/config/assets/logo_url")

    assert response.status_code == 500
    assert response.text == "Internal Server Error"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"

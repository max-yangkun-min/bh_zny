"""blade-hub license 门单测。"""

from __future__ import annotations

import time

import httpx
import jwt
import pytest

from blade_hub.auth.license import LicenseCheckFailed, LicenseClient

_KEY = "secret-key-at-least-32-bytes-long-xx"


def _ok(body: dict) -> httpx.Response:
    return httpx.Response(200, request=httpx.Request("GET", "http://test"), json=body)


def _tok(ttl: int = 3600, **extra) -> str:
    return jwt.encode({"exp": int(time.time()) + ttl, **extra}, _KEY, algorithm="HS256")


def test_valid_passes(monkeypatch):
    monkeypatch.setattr(httpx, "get", lambda url, **kw: _ok({"state": "valid", "validate": True}))
    client = LicenseClient("http://bo:8080", "bk-token")
    client.require_valid_license(_tok())  # no raise


def test_invalid_blocks(monkeypatch):
    monkeypatch.setattr(httpx, "get", lambda url, **kw: _ok(
        {"state": "invalid", "validate": False, "message": "未上传证书"}
    ))
    client = LicenseClient("http://bo:8080", "bk-token")
    with pytest.raises(LicenseCheckFailed, match="未上传证书"):
        client.require_valid_license(_tok())


def test_unreachable_fails_open(monkeypatch):
    def boom(url, **kw):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "get", boom)
    client = LicenseClient("http://bo:8080", "bk-token")
    client.require_valid_license(_tok())  # fail-open, no raise


def test_not_configured_fails_open(monkeypatch):
    # 缺 token → 未配置 → 放行（local/dev）
    client = LicenseClient("http://bo:8080", "")
    assert not client.is_configured()
    client.require_valid_license(_tok())  # no raise


def test_401_blocks(monkeypatch):
    monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(
        401, request=httpx.Request("GET", url), json={"error": "missing_api_key"}
    ))
    client = LicenseClient("http://bo:8080", "bk-token")
    with pytest.raises(LicenseCheckFailed, match="鉴权失败"):
        client.require_valid_license(_tok())


def test_result_cached_within_token_ttl(monkeypatch):
    calls = {"n": 0}

    def _get(url, **kw):
        calls["n"] += 1
        return _ok({"state": "valid", "validate": True})

    monkeypatch.setattr(httpx, "get", _get)
    client = LicenseClient("http://bo:8080", "bk-token")
    token = _tok()
    client.require_valid_license(token)
    client.require_valid_license(token)
    client.require_valid_license(token)
    assert calls["n"] == 1


def test_fallback_base_url_from_bo_internal(monkeypatch):
    monkeypatch.delenv("BLADE_HUB_LICENSE_URL", raising=False)
    monkeypatch.setenv("BLADE_HUB_BO_INTERNAL_URL", "http://bo:8080")
    monkeypatch.setenv("BLADE_HUB_LICENSE_SERVICE_TOKEN", "bk-token")
    client = LicenseClient()
    assert client._base_url == "http://bo:8080"
    assert client.is_configured()

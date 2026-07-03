"""blade-hub license 门单测。"""

from __future__ import annotations

import time

import httpx
import jwt
import pytest

from blade_hub.auth.license import LicenseCheckFailed, LicenseClient

_KEY = "secret-key-at-least-32-bytes-long-xx"


def _tok(ttl: int = 3600, **extra) -> str:
    return jwt.encode({"exp": int(time.time()) + ttl, **extra}, _KEY, algorithm="HS256")


def _patch_transport(monkeypatch, handler):
    """把 httpx.AsyncClient 的 transport 换成 MockTransport(handler)。"""
    real_init = httpx.AsyncClient.__init__

    def _init(self, *args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", _init)


def _json(body: dict):
    def handler(request):
        return httpx.Response(200, json=body)

    return handler


async def test_valid_passes(monkeypatch):
    _patch_transport(monkeypatch, _json({"state": "valid", "validate": True}))
    client = LicenseClient("http://bo:8080", "bk-token")
    await client.require_valid_license(_tok())  # no raise


async def test_invalid_blocks(monkeypatch):
    _patch_transport(monkeypatch, _json({"state": "invalid", "validate": False, "message": "未上传证书"}))
    client = LicenseClient("http://bo:8080", "bk-token")
    with pytest.raises(LicenseCheckFailed, match="未上传证书"):
        await client.require_valid_license(_tok())


async def test_unreachable_fails_open(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("refused")

    _patch_transport(monkeypatch, handler)
    client = LicenseClient("http://bo:8080", "bk-token")
    await client.require_valid_license(_tok())  # fail-open, no raise


async def test_not_configured_fails_open():
    client = LicenseClient("http://bo:8080", "")
    assert not client.is_configured()
    await client.require_valid_license(_tok())  # no raise


async def test_401_blocks(monkeypatch):
    def handler(request):
        return httpx.Response(401, json={"error": "missing_api_key"})

    _patch_transport(monkeypatch, handler)
    client = LicenseClient("http://bo:8080", "bk-token")
    with pytest.raises(LicenseCheckFailed, match="鉴权失败"):
        await client.require_valid_license(_tok())


async def test_result_cached_within_token_ttl(monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(200, json={"state": "valid", "validate": True})

    _patch_transport(monkeypatch, handler)
    client = LicenseClient("http://bo:8080", "bk-token")
    token = _tok()
    await client.require_valid_license(token)
    await client.require_valid_license(token)
    await client.require_valid_license(token)
    assert calls["n"] == 1


def test_config_reads_from_settings(monkeypatch):
    """license 配置经 Settings（读 .env），不直接 os.environ。"""
    from blade_hub import config

    monkeypatch.setattr(config.settings, "license_url", "", raising=False)
    monkeypatch.setattr(config.settings, "bo_internal_url", "http://bo:8080", raising=False)
    monkeypatch.setattr(config.settings, "license_service_token", "bk-token", raising=False)
    client = LicenseClient()
    assert client._base_url == "http://bo:8080"  # 回退到 bo_internal_url
    assert client.is_configured()

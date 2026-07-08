"""blade-hub license 门单测。"""

from __future__ import annotations

import time

import httpx
import jwt
import pytest

from blade_hub.auth.license import LicenseCheckFailed, LicenseClient

# 本文件验证真实 license 门逻辑，禁用 conftest 的 bypass_license_gate stub。
pytestmark = pytest.mark.real_license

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


async def test_unreachable_new_session_denied(monkeypatch):
    # fail-close：bo 不可达且无 valid 缓存 → 新会话拒。
    def handler(request):
        raise httpx.ConnectError("refused")

    _patch_transport(monkeypatch, handler)
    client = LicenseClient("http://bo:8080", "bk-token")
    with pytest.raises(LicenseCheckFailed, match="不可达"):
        await client.require_valid_license(_tok())


async def test_not_configured_denied():
    # fail-close：未配 token → validate 返回 unknown → 拒。
    client = LicenseClient("http://bo:8080", "")
    assert not client.is_configured()
    with pytest.raises(LicenseCheckFailed):
        await client.require_valid_license(_tok())


async def test_online_session_graced_then_denied(monkeypatch):
    # 已在线会话：valid 写缓存后 bo 转不可达，缓存有效期内宽限，过期后拒。
    reachable = {"v": True}

    def handler(request):
        if not reachable["v"]:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, json={"state": "valid", "validate": True})

    _patch_transport(monkeypatch, handler)
    client = LicenseClient("http://bo:8080", "bk-token")
    token = _tok(ttl=1)
    await client.require_valid_license(token)  # valid，写缓存
    reachable["v"] = False
    await client.require_valid_license(token)  # 宽限放行

    with client._lock:  # 强制缓存过期
        k = token or ""
        _, res = client._cache[k]
        client._cache[k] = (time.time() - 1, res)
    with pytest.raises(LicenseCheckFailed):
        await client.require_valid_license(token)


async def test_invalid_not_cached_recovers(monkeypatch):
    # invalid 不缓存：证书恢复后立即翻正。
    state = {"v": "invalid"}

    def handler(request):
        if state["v"] == "invalid":
            return httpx.Response(200, json={"state": "invalid", "validate": False, "message": "过期"})
        return httpx.Response(200, json={"state": "valid", "validate": True})

    _patch_transport(monkeypatch, handler)
    client = LicenseClient("http://bo:8080", "bk-token")
    token = _tok()
    with pytest.raises(LicenseCheckFailed):
        await client.require_valid_license(token)
    state["v"] = "valid"
    await client.require_valid_license(token)  # 立即放行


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

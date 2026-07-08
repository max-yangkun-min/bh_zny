"""dev_license_unlock —— 开发构建专用 license 门旁路（spec 260707-license-fail-close §5A
+ dev-unlock-passphrase-signer：带过期时间的签名密串）。与 blade-agent 对称。

测试自备一对临时 secp256k1 密钥（不依赖 license_server 真私钥），把模块内置公钥换成测试
公钥，自签密串覆盖各分支。全部走真实门（real_license）。
"""

import base64
import json
import sys
import time

import pytest
from ecdsa import SECP256k1, SigningKey

from blade_hub.auth import dev_license_unlock, license
from blade_hub.auth.license import LicenseCheckFailed, LicenseClient

pytestmark = pytest.mark.real_license

_TEST_SK = SigningKey.generate(curve=SECP256k1)
_TEST_PUB_PEM = _TEST_SK.get_verifying_key().to_pem().decode()


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _make_passphrase(*, exp, prefix="bdlu2", sk=_TEST_SK, tamper_exp=None) -> str:
    payload = {"exp": int(exp), "iss": "license_server", "v": 2}
    message = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False).encode("utf-8")
    sig = sk.sign(message)
    payload_out = payload if tamper_exp is None else {**payload, "exp": int(tamper_exp)}
    message_out = json.dumps(payload_out, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=False).encode("utf-8")
    return f"{prefix}.{_b64url(message_out)}.{_b64url(sig)}"


@pytest.fixture(autouse=True)
def _reset(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(dev_license_unlock, "_cached", None)
    monkeypatch.setattr(dev_license_unlock, "_PUBLIC_KEY_PEM", _TEST_PUB_PEM)
    monkeypatch.delenv("BLADE_DEV_LICENSE_UNLOCK", raising=False)
    monkeypatch.delenv("BLADE_ENV", raising=False)
    yield
    dev_license_unlock._cached = None


def _bare_client() -> LicenseClient:
    return LicenseClient(base_url="", service_token="")


async def test_valid_signed_passphrase_bypasses(monkeypatch):
    monkeypatch.setenv("BLADE_DEV_LICENSE_UNLOCK", _make_passphrase(exp=time.time() + 3600))
    await _bare_client().require_valid_license("tok")


async def test_expired_passphrase_fail_close(monkeypatch):
    monkeypatch.setenv("BLADE_DEV_LICENSE_UNLOCK", _make_passphrase(exp=time.time() - 1))
    with pytest.raises(LicenseCheckFailed):
        await _bare_client().require_valid_license("tok")


async def test_tampered_exp_fail_close(monkeypatch):
    p = _make_passphrase(exp=time.time() + 3600, tamper_exp=time.time() + 10 * 365 * 86400)
    monkeypatch.setenv("BLADE_DEV_LICENSE_UNLOCK", p)
    with pytest.raises(LicenseCheckFailed):
        await _bare_client().require_valid_license("tok")


async def test_wrong_key_fail_close(monkeypatch):
    other = SigningKey.generate(curve=SECP256k1)
    monkeypatch.setenv("BLADE_DEV_LICENSE_UNLOCK",
                       _make_passphrase(exp=time.time() + 3600, sk=other))
    with pytest.raises(LicenseCheckFailed):
        await _bare_client().require_valid_license("tok")


async def test_wrong_prefix_fail_close(monkeypatch):
    monkeypatch.setenv("BLADE_DEV_LICENSE_UNLOCK",
                       _make_passphrase(exp=time.time() + 3600, prefix="bdlu1"))
    with pytest.raises(LicenseCheckFailed):
        await _bare_client().require_valid_license("tok")


async def test_malformed_fail_close(monkeypatch):
    monkeypatch.setenv("BLADE_DEV_LICENSE_UNLOCK", "not-a-valid-passphrase")
    with pytest.raises(LicenseCheckFailed):
        await _bare_client().require_valid_license("tok")


async def test_no_passphrase_fail_close():
    with pytest.raises(LicenseCheckFailed):
        await _bare_client().require_valid_license("tok")


async def test_production_blocks_unlock(monkeypatch):
    monkeypatch.setenv("BLADE_ENV", "production")
    monkeypatch.setenv("BLADE_DEV_LICENSE_UNLOCK", _make_passphrase(exp=time.time() + 3600))
    with pytest.raises(LicenseCheckFailed):
        await _bare_client().require_valid_license("tok")


async def test_module_absent_fail_close(monkeypatch):
    """模拟镜像环境：模块不可导入 → ImportError → 恒 fail-close。"""
    monkeypatch.setenv("BLADE_DEV_LICENSE_UNLOCK", _make_passphrase(exp=time.time() + 3600))
    monkeypatch.setitem(sys.modules, "blade_hub.auth.dev_license_unlock", None)
    with pytest.raises(LicenseCheckFailed):
        await _bare_client().require_valid_license("tok")


async def test_cached_unlock_reverifies_after_exp(monkeypatch):
    """缓存的放行结果在密串 exp 之后必须失效并重新 fail-close（不因长跑进程一直放行）。"""
    exp = time.time() + 60
    monkeypatch.setenv("BLADE_DEV_LICENSE_UNLOCK", _make_passphrase(exp=exp))
    assert dev_license_unlock.is_dev_unlocked() is True
    monkeypatch.setattr(dev_license_unlock.time, "time", lambda: exp + 1)
    assert dev_license_unlock.is_dev_unlocked() is False
    with pytest.raises(LicenseCheckFailed):
        await _bare_client().require_valid_license("tok")


@pytest.mark.parametrize("bad", [
    "bdlu2.not!!base64.also!!bad",
    "bdlu2." + base64.urlsafe_b64encode(b"123").decode().rstrip("=") + ".x",
    "bdlu2." + base64.urlsafe_b64encode(b'"str"').decode().rstrip("=") + ".x",
    "bdlu2..",
])
def test_malformed_never_raises(monkeypatch, bad):
    """坏密串必须 fail-close（返回 False），绝不向上抛异常（否则请求 500 而非 403）。"""
    monkeypatch.setenv("BLADE_DEV_LICENSE_UNLOCK", bad)
    assert dev_license_unlock.is_dev_unlocked() is False


def test_gate_helper_false_on_import_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "blade_hub.auth.dev_license_unlock", None)
    assert license._dev_unlocked() is False

"""跨 app SSO cookie：verify_token 必须宽容地接受其他应用签的 JWT。

blade-os / blade-agent / skill-registry 共享同一个 HS256 secret 发 `blade_token`
cookie。三方 payload schema 必须兼容——只验证签名和过期，不挑 type 字段。
"""

from datetime import datetime, timedelta, timezone

import jwt as pyjwt

from skill_registry.auth.jwt import JWT_ALGORITHM, verify_token
from skill_registry.config import settings


def _encode(payload: dict) -> str:
    base = {"exp": datetime.now(timezone.utc) + timedelta(hours=1)}
    base.update(payload)
    return pyjwt.encode(base, settings.jwt_secret, algorithm=JWT_ALGORITHM)


def test_verify_accepts_own_login_token():
    token = _encode({"sub": "u1", "username": "a", "type": "login"})
    assert verify_token(token) is not None


def test_verify_accepts_blade_os_minimal_payload():
    # blade-os 签的 payload 没有 type 字段
    token = _encode({"sub": "u1", "username": "a"})
    assert verify_token(token) is not None


def test_verify_accepts_blade_agent_provider_token():
    # blade-agent 通过 casdoor 登录时 payload 可能带 type=login/provider + 附加字段
    token = _encode(
        {
            "sub": "u1",
            "username": "a",
            "type": "provider",
            "provider": "casdoor",
            "provider_token": "xxx",
        }
    )
    assert verify_token(token) is not None


def test_verify_accepts_token_with_aud_claim():
    token = _encode({"sub": "u1", "username": "a", "aud": "blade-agent"})
    assert verify_token(token) is not None


def test_verify_rejects_bad_signature():
    token = pyjwt.encode(
        {"sub": "u1", "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        "wrong-secret",
        algorithm=JWT_ALGORITHM,
    )
    assert verify_token(token) is None


def test_verify_rejects_expired():
    token = _encode(
        {"sub": "u1", "exp": datetime.now(timezone.utc) - timedelta(hours=1)}
    )
    assert verify_token(token) is None

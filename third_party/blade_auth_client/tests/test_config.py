from __future__ import annotations

import pytest
from pydantic import ValidationError
from pydantic_settings import SettingsConfigDict

from blade_auth_client.config import AuthConfig


def test_config_reads_env_without_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CASDOOR_ENDPOINT", "https://casdoor.example")
    monkeypatch.setenv("CASDOOR_CLIENT_ID", "blade-client")
    monkeypatch.setenv("CASDOOR_CLIENT_SECRET", "blade-secret")
    monkeypatch.setenv("CASDOOR_ORGANIZATION", "blade-hq")
    monkeypatch.setenv("CASDOOR_APPLICATION", "blade-agent")
    monkeypatch.setenv("ALLOWED_REDIRECT_ORIGINS", '["https://blade.example"]')
    monkeypatch.setenv("CALLBACK_BASE_URL", "https://blade.example/api/auth/callback")

    config = AuthConfig()

    assert config.casdoor_endpoint == "https://casdoor.example"
    assert config.allowed_redirect_origins == ["https://blade.example"]
    assert config.cookie_name == "blade_token"
    assert config.cookie_same_site == "lax"
    assert config.cookie_secure is False
    assert config.jwks_cache_ttl_seconds == 300


def test_config_allows_prefixed_env(monkeypatch: pytest.MonkeyPatch) -> None:
    class PrefixedAuthConfig(AuthConfig):
        model_config = SettingsConfigDict(env_prefix="BLADE_AUTH_", extra="ignore")

    monkeypatch.setenv("BLADE_AUTH_CASDOOR_ENDPOINT", "https://casdoor.example")
    monkeypatch.setenv("BLADE_AUTH_CASDOOR_CLIENT_ID", "blade-client")
    monkeypatch.setenv("BLADE_AUTH_CASDOOR_CLIENT_SECRET", "blade-secret")
    monkeypatch.setenv("BLADE_AUTH_CASDOOR_ORGANIZATION", "blade-hq")
    monkeypatch.setenv("BLADE_AUTH_CASDOOR_APPLICATION", "blade-agent")
    monkeypatch.setenv("BLADE_AUTH_CALLBACK_BASE_URL", "https://blade.example/api/auth/callback")

    config = PrefixedAuthConfig()

    assert config.casdoor_client_id == "blade-client"
    assert config.cookie_name == "blade_token"


def test_config_requires_mandatory_fields() -> None:
    with pytest.raises(ValidationError):
        AuthConfig()

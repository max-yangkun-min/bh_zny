"""bh 启动期 fail-close 守卫单测（spec 260707-license-fail-close, T2.2/T2.3）。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from blade_hub.auth.setup import _enforce_fail_close_startup_guards


def _cfg(mock: bool):
    return SimpleNamespace(oauth=SimpleNamespace(mock=mock))


def _configured(monkeypatch):
    from blade_hub import config

    monkeypatch.setenv("BLADE_SERVICE_OAUTH_URL", "http://bo:8080")
    monkeypatch.setattr(config.settings, "license_service_token", "bk-token", raising=False)


class TestMockProductionGuard:
    def test_production_mock_raises(self, monkeypatch):
        monkeypatch.setenv("BLADE_ENV", "production")
        _configured(monkeypatch)
        with pytest.raises(RuntimeError, match="mock"):
            _enforce_fail_close_startup_guards(_cfg(mock=True))

    def test_production_non_mock_ok(self, monkeypatch):
        monkeypatch.setenv("BLADE_ENV", "production")
        _configured(monkeypatch)
        _enforce_fail_close_startup_guards(_cfg(mock=False))  # no raise

    def test_dev_mock_allowed(self, monkeypatch):
        monkeypatch.delenv("BLADE_ENV", raising=False)
        _enforce_fail_close_startup_guards(_cfg(mock=True))  # no raise


class TestLicenseConfigGuard:
    def test_production_missing_url_raises(self, monkeypatch):
        from blade_hub import config

        monkeypatch.setenv("BLADE_ENV", "production")
        monkeypatch.delenv("BLADE_SERVICE_OAUTH_URL", raising=False)
        monkeypatch.setattr(config.settings, "license_service_token", "bk-token", raising=False)
        with pytest.raises(RuntimeError, match="BLADE_SERVICE_OAUTH_URL"):
            _enforce_fail_close_startup_guards(_cfg(mock=False))

    def test_production_missing_token_raises(self, monkeypatch):
        from blade_hub import config

        monkeypatch.setenv("BLADE_ENV", "production")
        monkeypatch.setenv("BLADE_SERVICE_OAUTH_URL", "http://bo:8080")
        monkeypatch.setattr(config.settings, "license_service_token", "", raising=False)
        with pytest.raises(RuntimeError, match="LICENSE_SERVICE_TOKEN"):
            _enforce_fail_close_startup_guards(_cfg(mock=False))

    def test_url_comes_from_service_table(self, monkeypatch):
        # license 门地址不再有独立变量，一律取内部投影的 oauth。
        from blade_hub import config

        monkeypatch.setenv("BLADE_ENV", "production")
        monkeypatch.setenv("BLADE_SERVICE_OAUTH_URL", "http://bo:8080")
        monkeypatch.setattr(config.settings, "license_service_token", "bk-token", raising=False)
        assert config.settings.license_base_url() == "http://bo:8080"
        _enforce_fail_close_startup_guards(_cfg(mock=False))  # no raise

    def test_dev_missing_config_allowed(self, monkeypatch):
        from blade_hub import config

        monkeypatch.delenv("BLADE_ENV", raising=False)
        monkeypatch.delenv("BLADE_SERVICE_OAUTH_URL", raising=False)
        monkeypatch.setattr(config.settings, "license_service_token", "", raising=False)
        _enforce_fail_close_startup_guards(_cfg(mock=False))  # no raise

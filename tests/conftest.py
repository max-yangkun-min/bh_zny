"""Pytest bootstrap — must run before `blade_hub` is imported."""

from __future__ import annotations

import os

os.environ.setdefault("BLADE_HUB_AUTH_CASDOOR_ENDPOINT", "")
os.environ.setdefault("BLADE_HUB_AUTH_CASDOOR_CLIENT_ID", "")
os.environ.setdefault("BLADE_HUB_AUTH_CASDOOR_CLIENT_SECRET", "")
os.environ.setdefault("BLADE_HUB_AUTH_INTERNAL_CASDOOR_ENDPOINT", "http://127.0.0.1:19000")
os.environ.setdefault("BLADE_HUB_AUTH_PUBLIC_CASDOOR_PORT", "19000")

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def bypass_license_gate(request, monkeypatch):
    """默认放行 license 门（spec 260707-license-fail-close）。

    改造后 license 门是 fail-close：未配置 / bo 不可达 → 拒。测试环境默认不配
    license，若不 stub，``require_valid_license`` 会把每个走鉴权的路由测试拦成 403。
    license 行为本身的测试用 ``@pytest.mark.real_license`` 标记，本 fixture 见到
    标记即不 stub。
    """
    if request.node.get_closest_marker("real_license") is not None:
        return

    from blade_hub.auth import license as license_module

    async def _allow(self, token=None):
        return None

    monkeypatch.setattr(license_module.LicenseClient, "require_valid_license", _allow)
    license_module.reset_license_client()


@pytest.fixture(autouse=True)
def hard_delete_by_default(monkeypatch):
    """删除默认进归档区（skill_archive）。老的删除用例测的是权限与清理，按真删跑；
    归档自己的用例（tests/test_skill_archive.py）再把期限打开。"""
    from blade_hub.config import settings

    monkeypatch.setattr(settings, "skill_archive_days", 0.0)

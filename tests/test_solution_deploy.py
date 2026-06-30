"""解决方案部署相关纯逻辑测试:deploy/meta.yaml 解析 + blade-os 状态投影。

不依赖 Gitea / blade-os 网络——用假 reader / 假 row。
"""

from __future__ import annotations

import pytest

from skill_registry.solutions.blade_os import deployment_name
from skill_registry.solutions.models import SolutionDeploymentStatus
from skill_registry.solutions.parser import parse_deploy_meta, pick_logo
from skill_registry.solutions.routers.solutions import _deployment_status_from_row


class _FakeReader:
    """只实现 parse_deploy_meta 用到的 get_text(path)。"""

    def __init__(self, files: dict[str, str]):
        self._files = files
        self.owner = "blade"
        self.repo = "solution--demo"

    async def get_text(self, path: str) -> str | None:
        return self._files.get(path)


@pytest.mark.asyncio
async def test_parse_deploy_meta_full():
    reader = _FakeReader({
        "deploy/meta.yaml": """
install_required: true
compose_file: docker-compose.yaml
service_url: http://localhost:8080
health_check:
  type: http
  target: http://localhost:8080/healthz
  expected_status: 200
  retries: 5
"""
    })
    meta = await parse_deploy_meta(reader)
    assert meta is not None
    assert meta.install_required is True
    assert meta.service_url == "http://localhost:8080"
    assert meta.health_check is not None
    assert meta.health_check.target == "http://localhost:8080/healthz"
    assert meta.health_check.retries == 5


@pytest.mark.asyncio
async def test_parse_deploy_meta_missing_returns_none():
    assert await parse_deploy_meta(_FakeReader({})) is None


@pytest.mark.asyncio
async def test_parse_deploy_meta_no_install():
    meta = await parse_deploy_meta(_FakeReader({"deploy/meta.yaml": "install_required: false"}))
    assert meta is not None
    assert meta.install_required is False
    assert meta.health_check is None


def test_deployment_name():
    assert deployment_name("blade", "cs-helper") == "blade/cs-helper"


def test_pick_logo_explicit_field_wins():
    paths = {"logo.png", "logo/logo.svg", "assets/brand.svg"}
    assert pick_logo(paths, {"logo": "assets/brand.svg"}) == "assets/brand.svg"


def test_pick_logo_root_candidate_order():
    assert pick_logo({"logo.png", "logo.webp"}, {}) == "logo.png"  # svg>png>webp, png 在前
    assert pick_logo({"logo.webp"}, {}) == "logo.webp"


def test_pick_logo_dir_prefers_svg():
    paths = {"logo/16.png", "logo/512.png", "logo/logo.svg"}
    assert pick_logo(paths, {}) == "logo/logo.svg"


def test_pick_logo_none():
    assert pick_logo({"solution.yaml", "README.md"}, {}) is None


def test_deployment_status_from_row_none_is_draft():
    st = _deployment_status_from_row(None)
    assert isinstance(st, SolutionDeploymentStatus)
    assert st.status == "draft"
    assert st.service_url is None


def test_deployment_status_from_row_maps_fields():
    st = _deployment_status_from_row({
        "id": "abc-123",
        "status": "running",
        "service_url": "http://localhost:8080",
        "last_error": None,
    })
    assert st.status == "running"
    assert st.service_url == "http://localhost:8080"
    assert st.blade_os_id == "abc-123"


def test_deployment_status_from_row_removed_maps_to_clean_draft():
    """blade-os 的 removed(已拆除)归一成干净 draft:status=draft 且不带 stale URL/error/id。

    否则前端 TERMINAL 不含 removed → 卡「部署中」;且透传的 service_url 会变成
    指向已拆除服务的死链接。
    """
    st = _deployment_status_from_row({
        "id": "abc-123",
        "status": "removed",
        "service_url": "http://localhost:8080",
        "last_error": "boom",
    })
    assert st.status == "draft"
    assert st.service_url is None
    assert st.last_error is None
    assert st.blade_os_id is None

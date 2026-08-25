"""`/api/health`（存活）与 `/api/ready`（就绪）探针语义测试。

readiness 必须如实反映后端可用性：
- gitea 模式：Gitea 不可达 → 503（部署验收据此红灯，而非 /api/health 永远 200 蒙混）。
- local 模式：不依赖 Gitea，配好本地目录即 200（no-gitea 是正常形态）。

liveness 不探后端——进程能应答就 200，免得 Gitea 抖动把容器整成 unhealthy。
"""

from __future__ import annotations

import os

import pytest
from fastapi import Response

import blade_hub.gitea.runtime as gitea_runtime
from blade_hub.config import settings
from blade_hub.gitea.models import GiteaUser
from blade_hub.main import health, ready

_GITEA_ENV = "BLADE_SERVICE_GITEA_URL"
_OAUTH_ENV = "BLADE_SERVICE_OAUTH_URL"


@pytest.fixture(autouse=True)
def _restore_gitea_state():
    """每个用例后还原服务表里的 gitea 地址 / admin token 并清掉 GiteaClient 单例缓存。"""
    orig_url = os.environ.get(_GITEA_ENV)
    orig_tok = settings.gitea_admin_token
    yield
    if orig_url is None:
        os.environ.pop(_GITEA_ENV, None)
    else:
        os.environ[_GITEA_ENV] = orig_url
    settings.gitea_admin_token = orig_tok
    gitea_runtime._client = None


def _set_mode(base_url: str) -> None:
    if base_url:
        os.environ[_GITEA_ENV] = base_url
    else:
        os.environ.pop(_GITEA_ENV, None)
    gitea_runtime._client = None  # 强制按新 base_url 重建/降级


async def test_ready_local_mode_ok_without_gitea(tmp_path, monkeypatch):
    _set_mode("")  # 没配 gitea → local 模式
    # 指向真实存在、可写的临时目录：local 就绪判定看 local_data_path 是目录或父目录可写，
    # 默认 ./data/local 依赖 CWD——CI 全新检出没有 ./data，会让 local_configured 误判 False
    # → 503。显式用 tmp_path 让用例不依赖工作目录状态。
    monkeypatch.setattr(settings, "local_data_path", str(tmp_path))
    resp = Response()
    body = await ready(resp)
    assert resp.status_code == 200
    assert body["mode"] == "local"
    assert body["status"] == "ok"
    assert body["local_configured"] is True


async def test_ready_gitea_unreachable_returns_503():
    _set_mode("http://127.0.0.1:59999")  # 没人监听 → 不可达
    resp = Response()
    body = await ready(resp)
    assert resp.status_code == 503
    assert body["mode"] == "gitea"
    assert body["status"] == "error"
    assert body["gitea_configured"] is True
    assert body["gitea_reachable"] is False


async def test_ready_gitea_reachable_but_empty_token_returns_503(monkeypatch):
    """可达但 admin token 空——匿名/预装路径仍会 503，就绪必须判失败（115 事故那一类）。"""
    _set_mode("http://127.0.0.1:59999")
    settings.gitea_admin_token = ""
    client = gitea_runtime.get_gitea_client()

    async def _ping_ok(self):
        return True

    monkeypatch.setattr(type(client), "ping", _ping_ok)
    resp = Response()
    body = await ready(resp)
    assert resp.status_code == 503
    assert body["gitea_reachable"] is True
    assert body["admin_token_valid"] is False


async def test_ready_gitea_reachable_and_token_valid_returns_200(monkeypatch):
    _set_mode("http://127.0.0.1:59999")
    settings.gitea_admin_token = "fake-token"
    client = gitea_runtime.get_gitea_client()

    async def _ping_ok(self):
        return True

    async def _auth_admin(self, *, token):
        return GiteaUser(id=1, login="admin", is_admin=True)  # admin token

    monkeypatch.setattr(type(client), "ping", _ping_ok)
    monkeypatch.setattr(type(client), "get_authenticated_user", _auth_admin)
    monkeypatch.setattr("blade_hub.main._pat_encryption_ready", lambda: True)
    resp = Response()
    body = await ready(resp)
    assert resp.status_code == 200
    assert body["status"] == "ok"
    assert body["admin_token_valid"] is True


async def test_ready_gitea_token_valid_but_not_admin_returns_503(monkeypatch):
    """token 能登录但不是 admin——后续 POST /admin/users 会失败，就绪必须判失败，
    不能让普通用户 token 蒙混（否则就是这个 PR 要消灭的"健康检查说谎"换了地方）。"""
    _set_mode("http://127.0.0.1:59999")
    settings.gitea_admin_token = "regular-user-token"
    client = gitea_runtime.get_gitea_client()

    async def _ping_ok(self):
        return True

    async def _auth_non_admin(self, *, token):
        return GiteaUser(id=2, login="alice", is_admin=False)

    monkeypatch.setattr(type(client), "ping", _ping_ok)
    monkeypatch.setattr(type(client), "get_authenticated_user", _auth_non_admin)
    resp = Response()
    body = await ready(resp)
    assert resp.status_code == 503
    assert body["gitea_reachable"] is True
    assert body["admin_token_valid"] is False


async def test_ready_delegated_bo_mode_ok_when_bo_reachable(monkeypatch):
    """委托 BO 模式：不配本地 admin token 是正常形态，gitea 可达 + BO 可达即就绪——
    不能因没有 admin token 把正确的委托部署误判 503。"""
    _set_mode("http://127.0.0.1:59999")
    settings.gitea_admin_token = ""
    monkeypatch.setenv(_OAUTH_ENV, "http://bo.internal:9000")
    monkeypatch.setattr(settings, "bo_internal_secret", "shared-secret")
    client = gitea_runtime.get_gitea_client()

    async def _ping_ok(self):
        return True

    async def _bo_ok():
        return True

    monkeypatch.setattr(type(client), "ping", _ping_ok)
    monkeypatch.setattr("blade_hub.main._bo_link_healthy", _bo_ok)
    monkeypatch.setattr("blade_hub.main._pat_encryption_ready", lambda: True)
    resp = Response()
    body = await ready(resp)
    assert resp.status_code == 200
    assert body["status"] == "ok"
    assert body["mode"] == "gitea"
    assert body["delegated"] is True
    assert body["bo_reachable"] is True
    assert body["admin_token_valid"] is False  # 委托模式下本就没有本地 admin token


async def test_ready_delegated_bo_mode_bo_unreachable_returns_503(monkeypatch):
    """委托模式但 BO 挂 / oauth 内部地址配错：供给会静默失败、随后请求 503，
    就绪必须判失败（不能 gitea 可达就报绿）。"""
    _set_mode("http://127.0.0.1:59999")
    settings.gitea_admin_token = ""
    monkeypatch.setenv(_OAUTH_ENV, "http://bo.internal:9000")
    monkeypatch.setattr(settings, "bo_internal_secret", "shared-secret")
    client = gitea_runtime.get_gitea_client()

    async def _ping_ok(self):
        return True

    async def _bo_down():
        return False

    monkeypatch.setattr(type(client), "ping", _ping_ok)
    monkeypatch.setattr("blade_hub.main._bo_link_healthy", _bo_down)
    resp = Response()
    body = await ready(resp)
    assert resp.status_code == 503
    assert body["delegated"] is True
    assert body["bo_reachable"] is False


async def test_ready_local_existing_dir_not_writable_returns_503(tmp_path, monkeypatch):
    """local 模式：local_data_path 已存在但只读——过门后建 skills/solutions 会写失败，
    就绪须判失败。"""
    ro = tmp_path / "ro_local"
    ro.mkdir()
    os.chmod(ro, 0o555)  # r-x，去掉写
    if os.access(ro, os.W_OK):
        pytest.skip("当前用户(如 root)忽略目录权限，无法测只读")
    _set_mode("")
    monkeypatch.setattr(settings, "local_data_path", str(ro))
    resp = Response()
    body = await ready(resp)
    assert resp.status_code == 503
    assert body["mode"] == "local"
    assert body["local_configured"] is False


async def test_ready_gitea_pat_encryption_not_ready_returns_503(monkeypatch):
    """OAuth 开启时 PAT 加密钥缺失/无效——登录供给会静默跳过、用户拿不到 gitea 凭证，
    就绪必须判失败（即便 gitea 可达、admin token 也有效）。"""
    _set_mode("http://127.0.0.1:59999")
    settings.gitea_admin_token = "fake-token"
    client = gitea_runtime.get_gitea_client()

    async def _ping_ok(self):
        return True

    async def _auth_admin(self, *, token):
        return GiteaUser(id=1, login="admin", is_admin=True)

    monkeypatch.setattr(type(client), "ping", _ping_ok)
    monkeypatch.setattr(type(client), "get_authenticated_user", _auth_admin)
    # gitea 模式下 auth_enabled() = oauth 配置文件存在；指向已存在的 mock 配置确保 auth 开启
    monkeypatch.setattr(settings, "oauth_config_yaml_path", "configs/oauth_config.mock.yaml")
    monkeypatch.setattr("blade_hub.main._pat_encryption_ready", lambda: False)
    resp = Response()
    body = await ready(resp)
    assert resp.status_code == 503
    assert body["admin_token_valid"] is True  # token 没问题
    assert body["pat_encryption_ready"] is False  # 是加密钥缺失导致的红


async def test_ready_route_registered_and_returns_503(monkeypatch):
    """通过真实 ASGI 路由打 GET /api/ready（而非直接调 ready()）——确保 @app.get 装在
    ready 上、状态码真会变 503，防"路由错挂到 helper、永远默认 200"这类回归。"""
    import httpx

    from blade_hub.main import app

    _set_mode("http://127.0.0.1:59999")  # gitea 不可达 → 应 503
    client = gitea_runtime.get_gitea_client()

    async def _ping_fail(self):
        return False

    monkeypatch.setattr(type(client), "ping", _ping_fail)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as cli:
        resp = await cli.get("/api/ready")
    assert resp.status_code == 503
    assert resp.json()["mode"] == "gitea"
    assert resp.json()["status"] == "error"


async def test_health_liveness_never_touches_gitea(monkeypatch):
    """存活探针绝不探后端：即便 ping 会爆，health 也不该调用它。"""
    _set_mode("http://127.0.0.1:59999")
    client = gitea_runtime.get_gitea_client()

    async def _ping_boom(self):
        raise AssertionError("/api/health 不应调用 gitea ping")

    monkeypatch.setattr(type(client), "ping", _ping_boom)
    body = await health()
    assert body["status"] == "ok"
    assert body["mode"] == "gitea"

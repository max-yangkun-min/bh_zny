"""服务地址查表——两个投影的取值与缺失语义（线上部署方案阶段一）。

只覆盖真实回归风险：投影选择、缺失时的行为、生产禁止投影、/config.json 不漏内部地址。
"""

from __future__ import annotations

import json
import os

import pytest

from blade_hub import endpoints
from blade_hub.endpoints import (
    ServiceNotConfigured,
    load_public_endpoints,
    optional_service_url,
    public_service_url,
    service_url,
)


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch, tmp_path):
    for name in endpoints.SERVICE_NAMES:
        monkeypatch.delenv(endpoints._env_key(name), raising=False)
    monkeypatch.delenv("BLADE_ENV", raising=False)
    # 指向一个不存在的文件，用例各自决定写不写
    monkeypatch.setenv("BLADE_ENDPOINTS_FILE", str(tmp_path / "endpoints.json"))
    monkeypatch.setattr(endpoints, "_dev_projection_warned", False)


def _write_public(monkeypatch, tmp_path, services):
    path = tmp_path / "public.json"
    path.write_text(json.dumps({"services": services}), encoding="utf-8")
    monkeypatch.setenv("BLADE_ENDPOINTS_FILE", str(path))


def test_internal_url_read_and_trailing_slash(monkeypatch):
    monkeypatch.setenv("BLADE_SERVICE_HUB_URL", "http://bh:8010/")
    assert service_url("hub") == "http://bh:8010"


def test_camel_service_name_maps_to_snake_env(monkeypatch):
    monkeypatch.setenv("BLADE_SERVICE_LLM_GATEWAY_URL", "http://gw:8000")
    assert service_url("llmGateway") == "http://gw:8000"


def test_missing_required_internal_raises():
    with pytest.raises(ServiceNotConfigured, match="BLADE_SERVICE_OS_URL"):
        service_url("os")


def test_missing_optional_internal_is_none():
    assert optional_service_url("os") is None


def test_unknown_service_name_rejected():
    with pytest.raises(ValueError):
        service_url("bh")  # compose 服务 ID 不是服务名


def test_malformed_url_is_unconfigured_not_crash(monkeypatch, tmp_path):
    """畸形值必须走「未配置」分支，绝不能让 urlparse 的 ValueError 冒出去。

    ``http://[bad`` 会让 urlparse 抛 ValueError——本模块 import 期就会跑
    （_load_dotenv），漏接会让进程起不来；公开表里出现同样的值则让 /config.json
    返 500。``http://:8080`` 的 netloc 非空但没有 hostname，也必须判掉。
    """
    # 端口畸形的两种：非数字、超范围。urllib 只在访问 .port 时才报，
    # 光判 hostname 会放行，下游 httpx 构造时才抛 InvalidURL。
    bad = [
        "http://[bad",
        "http://:8080",
        "http://",
        "://x",
        "http:///path",
        "http://gitea:bad",
        "http://gitea:99999",
        # 空白/控制字符：urlparse 不判非法，且换行会被它静默剥掉——查 hostname
        # 看不见，但返回的原始值里换行还在，会被带进下游 base_url。
        "http://bad host",
        "http://bad\nhost",
        "http://bad\thost",
        "http://ba\\d",
        # base URL 带 # 会静默打错端点：base + path 拼出来的请求 path 变成 "/"，
        # # 之后全被当 fragment 吞掉。三种形态都要判（空 fragment 也算）。
        "http://gitea:3000#frag",
        "http://gitea:3000/#",
        "http://gitea:3000#",
    ]
    for v in bad:
        monkeypatch.setenv("BLADE_SERVICE_GITEA_URL", v)
        assert optional_service_url("gitea") is None, f"{v!r} 应视为未配置"

    _write_public(monkeypatch, tmp_path, {"gitea": "http://[bad", "hub": "http://:8080"})
    assert load_public_endpoints() == {}


def test_normalize_keeps_ipv6_and_idn(monkeypatch):
    """黑名单只挡空白/控制字符，别误伤 IPv6 与 IDN——方案原文明确不为这类边界堆校验。"""
    # query 是故意支持的（_open_solution_url 保留 base 自带的 ?tenant=acme），
    # path 是反代子路径的正常形态——都不能被误判成非法。
    for good in [
        "http://[::1]:8080",
        "http://xn--fsq.com",
        "https://hub.example.com:443",
        "https://example.com/hub",
    ]:
        monkeypatch.setenv("BLADE_SERVICE_HUB_URL", good)
        assert optional_service_url("hub") == good, f"{good!r} 不该被判非法"


def test_query_allowed_only_on_public_projection(monkeypatch, tmp_path):
    """query 会被裸拼接吞掉，所以内部投影一律拒；公开投影放行。

    内部消费者（取 PAT / license 校验 / BO 探活）都是 base + path 字符串拼接：
    ``http://bo:8080?x=1`` + ``/api/v1/...`` 的请求 path 变成 "/"，整条 API 路径
    跑进 query 里。公开投影那边 agent 的 ?tenant=acme 由 _open_solution_url()
    用 URL 结构化合并，是有意支持的多租户地址。
    """
    monkeypatch.setenv("BLADE_SERVICE_OAUTH_URL", "http://bo:8080?tenant=x")
    assert optional_service_url("oauth") is None

    # 公开投影也不是一刀切放行：判据是「消费者是否结构化合并」，目前只有 agent。
    # os 的「上传镜像」跳转是 `${base}/#open-app?id=...` 裸拼接，base 带 query
    # 会被污染成 ?tenant=acme/。
    _write_public(
        monkeypatch,
        tmp_path,
        {
            "agent": "https://ba.example.com/agent?tenant=acme",
            "os": "https://os.example.com?tenant=acme",
        },
    )
    assert load_public_endpoints() == {"agent": "https://ba.example.com/agent?tenant=acme"}


def test_public_comes_from_file(monkeypatch, tmp_path):
    _write_public(monkeypatch, tmp_path, {"agent": "https://agent.example.com/"})
    assert public_service_url("agent") == "https://agent.example.com"


def test_public_ignores_unknown_keys(monkeypatch, tmp_path):
    _write_public(monkeypatch, tmp_path, {"agent": "https://a", "nope": "https://x"})
    assert load_public_endpoints() == {"agent": "https://a"}


@pytest.mark.parametrize("env", [None, "production", "prod", "online", "PRODUCTION"])
def test_public_missing_is_empty_unless_explicit_dev(monkeypatch, env):
    """默认（含未设、拼错）即不投影——内部地址会被原样发到浏览器，
    这个开关不能靠「没写 production」来打开。"""
    if env is None:
        monkeypatch.delenv("BLADE_ENV", raising=False)
    else:
        monkeypatch.setenv("BLADE_ENV", env)
    monkeypatch.setenv("BLADE_SERVICE_AGENT_URL", "http://ba:8020")
    assert load_public_endpoints() == {}
    assert public_service_url("agent") is None


@pytest.mark.parametrize("env", ["dev", "development", "local", "test"])
def test_public_missing_in_explicit_dev_projects_internal(monkeypatch, env):
    monkeypatch.setenv("BLADE_ENV", env)
    monkeypatch.setenv("BLADE_SERVICE_AGENT_URL", "http://ba:8020")
    assert public_service_url("agent") == "http://ba:8020"


def test_rejects_non_absolute_url(monkeypatch, tmp_path):
    """漏 scheme / 非 http(s) / 无 host 的值一律当「未配置」，
    否则会在下游拼成坏链或让调用方回退到内部地址。"""
    _write_public(
        monkeypatch,
        tmp_path,
        {
            "agent": "agent.example.com",   # 漏 scheme
            "hub": "ftp://h.example.com",   # 非 http(s)
            "os": "https://",               # 无 host
            "oauth": "https://ok.example.com",
        },
    )
    assert load_public_endpoints() == {"oauth": "https://ok.example.com"}
    monkeypatch.setenv("BLADE_SERVICE_HUB_URL", "bh:8010")  # 内部表同样校验
    assert optional_service_url("hub") is None


def test_malformed_public_file_is_empty(monkeypatch, tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("BLADE_ENDPOINTS_FILE", str(path))
    monkeypatch.setenv("BLADE_SERVICE_AGENT_URL", "http://ba:8020")
    # 坏文件不该悄悄退回内部表投影
    assert load_public_endpoints() == {}


def test_public_ignores_non_string_values(monkeypatch, tmp_path):
    """部署器渲染出的 null/false 是「未配置」，不能被 str() 变成 "None"/"False" 假地址。"""
    _write_public(monkeypatch, tmp_path, {"agent": None, "os": False, "hub": "https://h"})
    assert load_public_endpoints() == {"hub": "https://h"}


def test_dotenv_fills_service_vars(monkeypatch, tmp_path):
    """服务表变量不是 Settings 字段，pydantic 读 .env 不会回写环境——必须自己补。"""
    env = tmp_path / ".env"
    env.write_text(
        "# 注释\n"
        'BLADE_SERVICE_GITEA_URL="http://gitea:3000"  # 行尾注释\n'
        "BLADE_SERVICE_OS_URL=http://bos:80\n"
        "BLADE_HUB_PORT=9999\n",
        encoding="utf-8",
    )
    endpoints._load_dotenv(env)
    assert optional_service_url("gitea") == "http://gitea:3000"
    assert optional_service_url("os") == "http://bos:80"
    # 只认服务表相关的键，别把别的 .env 行也塞进环境（数组值等交给 pydantic 解析）
    assert "BLADE_HUB_PORT" not in os.environ


def test_dotenv_loads_blade_env(monkeypatch, tmp_path):
    """.env.example 把 BLADE_ENV=dev 记为开发投影的开关——不补读它，照文档配了也不生效，
    公开表恒为空、本地开发所有跨服务入口全隐藏。"""
    monkeypatch.delenv("BLADE_ENV", raising=False)
    monkeypatch.setenv("BLADE_SERVICE_AGENT_URL", "http://ba:8020")
    env = tmp_path / ".env"
    env.write_text("BLADE_ENV=dev\n", encoding="utf-8")
    endpoints._load_dotenv(env)
    assert os.environ.get("BLADE_ENV") == "dev"
    assert public_service_url("agent") == "http://ba:8020"


def test_dotenv_does_not_override_real_env(monkeypatch, tmp_path):
    monkeypatch.setenv("BLADE_SERVICE_GITEA_URL", "http://real:3000")
    env = tmp_path / ".env"
    env.write_text("BLADE_SERVICE_GITEA_URL=http://dotenv:3000\n", encoding="utf-8")
    endpoints._load_dotenv(env)
    assert optional_service_url("gitea") == "http://real:3000"


async def test_config_json_serves_public_only_with_no_store(monkeypatch, tmp_path):
    from blade_hub.main import public_config

    _write_public(monkeypatch, tmp_path, {"hub": "https://hub.example.com"})
    monkeypatch.setenv("BLADE_SERVICE_GITEA_URL", "http://gitea:3000")
    resp = await public_config()
    assert resp.headers["Cache-Control"] == "no-store"
    body = json.loads(resp.body)
    assert body == {"services": {"hub": "https://hub.example.com"}}
    assert "gitea:3000" not in resp.body.decode()

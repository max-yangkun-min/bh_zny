"""锁住 resource_tools 依赖的 mcp 1.x 客户端 API。

mcp 2.0 把 streamablehttp_client 改名成 streamable_http_client，并去掉了
headers / timeout 参数（改成传 httpx2 客户端）。镜像用 `pip install -e .` 构建、
不读 uv.lock，所以 pyproject 的 `<2` 上界是唯一防线——一旦有人放开上界，
注册 MCP server 时会 ImportError，而这个失败只有真去发现工具才看得见。
"""

import inspect

import pytest


def test_streamablehttp_client_name_is_1x():
    from mcp.client.streamable_http import streamablehttp_client

    assert callable(streamablehttp_client)


def test_streamablehttp_client_accepts_headers_and_timeout():
    """resource_tools._mcp_run 这样调用；2.0 的签名没有这两个参数。"""
    from mcp.client.streamable_http import streamablehttp_client

    params = inspect.signature(streamablehttp_client).parameters
    assert "headers" in params
    assert "timeout" in params


def test_sse_client_accepts_headers_and_timeout():
    from mcp.client.sse import sse_client

    params = inspect.signature(sse_client).parameters
    assert "headers" in params
    assert "timeout" in params
    assert "sse_read_timeout" in params


def test_installed_mcp_is_below_2():
    version = pytest.importorskip("importlib.metadata").version("mcp")
    major = int(version.split(".")[0])
    assert major < 2, f"装到了 mcp {version}，resource_tools.py 还是 1.x 写法"

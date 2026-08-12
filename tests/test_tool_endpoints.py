"""接口集 spec 生成与流式工具配置的单元测试（纯函数，无 IO）。"""

import json

import pytest

from blade_hub.tool_endpoints import (
    coerce_stream_body,
    endpoints_to_openapi,
    prepare_tool_config,
    stream_agent_usage,
    validate_stream_config,
)


def test_nested_request_schema_dict_list_and_depth_limit():
    schema = validate_stream_config({
        "url": "http://x/events",
        "method": "POST",
        "request_schema": {"properties": {"profile": {"type": "dict", "properties": {"age": {"type": "integer"}, "tags": {"type": "list", "items": {"type": "string"}}}, "required": ["age"]}}, "required": ["profile"]},
    })["request_schema"]
    assert schema["properties"]["profile"]["properties"]["tags"]["items"]["type"] == "string"
    assert coerce_stream_body(schema, {"profile": {"age": "7", "tags": [1, "x"]}}) == {"profile": {"age": 7, "tags": ["1", "x"]}}
    with pytest.raises(ValueError, match="最多支持 3 层"):
        validate_stream_config({"url": "http://x", "method": "POST", "request_schema": {"properties": {"a": {"type": "dict", "properties": {"b": {"type": "dict", "properties": {"c": {"type": "dict", "properties": {"d": {"type": "string"}}}}}}}}}})


def _ep(**kw):
    return {
        "name": "查询订单",
        "method": "GET",
        "path": "/orders",
        "description": "按状态查询订单",
        "query_params": [{"name": "status", "description": "订单状态", "required": True}],
        "body_example": "",
        **kw,
    }


def test_endpoints_to_openapi_basic():
    spec = endpoints_to_openapi(
        title="订单接口集",
        description="内部订单系统",
        base_url="http://192.168.1.1:8080/",
        endpoints=[_ep(), _ep(name="创建订单", method="POST", path="/orders", body_example='{"sku": "A1"}')],
    )
    assert spec["servers"] == [{"url": "http://192.168.1.1:8080"}]
    get_op = spec["paths"]["/orders"]["get"]
    assert get_op["summary"] == "查询订单"
    assert get_op["parameters"][0] == {
        "name": "status",
        "in": "query",
        "required": True,
        "description": "订单状态",
        "schema": {"type": "string"},
    }
    post_op = spec["paths"]["/orders"]["post"]
    assert post_op["requestBody"]["content"]["application/json"]["example"] == {"sku": "A1"}


@pytest.mark.parametrize(
    "bad, msg",
    [
        (_ep(method="TRACE"), "method 无效"),
        (_ep(path="orders"), "以 / 开头"),
        (_ep(body_example="{oops"), "不是合法 JSON"),
        # 裸标量是合法 JSON 但既不像请求体也生成不了有意义的 schema
        (_ep(body_example="123"), "JSON 对象或数组"),
        # NaN/Infinity 是 python json 方言，不能写进 spec
        (_ep(body_example='{"price": NaN}'), "非标准 JSON"),
        # 把 JSON 粘进查询参数框劈出的垃圾参数名
        (_ep(query_params=[{"name": "{"}]), "查询参数名不合法"),
        (_ep(query_params=[{"name": '"status": "x",'}]), "查询参数名不合法"),
        # 纯标点（粘贴 JSON 数组劈出的 [ / ]）也拦
        (_ep(query_params=[{"name": "["}]), "查询参数名不合法"),
    ],
)
def test_endpoints_to_openapi_rejects(bad, msg):
    with pytest.raises(ValueError, match=msg):
        endpoints_to_openapi(title="t", description="", base_url="http://x", endpoints=[bad])


def test_endpoints_to_openapi_allows_real_world_param_names():
    # OData 的 $filter、方括号、点号、中文都是真实存在的参数名，不发明封闭白名单
    ep = _ep(
        query_params=[
            {"name": "filter[status]", "required": True},
            {"name": "page.size"},
            {"name": "$filter"},
            {"name": "搜索词"},
        ]
    )
    spec = endpoints_to_openapi(title="t", description="", base_url="http://x", endpoints=[ep])
    names = [p["name"] for p in spec["paths"]["/orders"]["get"]["parameters"]]
    assert names == ["filter[status]", "page.size", "$filter", "搜索词"]


def test_endpoints_to_openapi_array_body_gets_array_schema():
    ep = _ep(method="POST", body_example='[{"sku": "A1"}]')
    spec = endpoints_to_openapi(title="t", description="", base_url="http://x", endpoints=[ep])
    body = spec["paths"]["/orders"]["post"]["requestBody"]["content"]["application/json"]
    assert body["schema"] == {"type": "array", "items": {"type": "object"}}
    assert body["example"] == [{"sku": "A1"}]
    # 空数组：items 必须存在（OpenAPI 3.0 要求），给空 Schema Object
    ep2 = _ep(method="POST", body_example="[]")
    spec2 = endpoints_to_openapi(title="t", description="", base_url="http://x", endpoints=[ep2])
    body2 = spec2["paths"]["/orders"]["post"]["requestBody"]["content"]["application/json"]
    assert body2["schema"] == {"type": "array", "items": {}}


def test_endpoints_to_openapi_rejects_duplicate_and_empty():
    with pytest.raises(ValueError, match="重复"):
        endpoints_to_openapi(title="t", description="", base_url="http://x", endpoints=[_ep(), _ep()])
    with pytest.raises(ValueError, match="至少"):
        endpoints_to_openapi(title="t", description="", base_url="http://x", endpoints=[])


def test_prepare_http_set_generates_spec():
    config = prepare_tool_config(
        "http", {"url": "http://x", "endpoints": [_ep()]}, name="订单", description="d"
    )
    spec = json.loads(config["openapi_spec"])
    assert "/orders" in spec["paths"]
    # 普通 http（无 endpoints）不动
    plain = {"url": "http://x"}
    assert prepare_tool_config("http", plain) is plain


def test_validate_stream_config_defaults_and_rejects():
    ok = validate_stream_config({"url": "http://x/events", "method": "POST", "body": '{"q": 1}'})
    assert ok["duration"] == "bounded"
    assert ok["expected_seconds"] == 60 and ok["body"] == {"q": 1}

    unbounded = validate_stream_config({"url": "http://x", "duration": "unbounded", "expected_seconds": 5})
    assert "expected_seconds" not in unbounded

    with pytest.raises(ValueError, match="http"):
        validate_stream_config({"url": "ftp://x"})
    with pytest.raises(ValueError, match="GET/POST"):
        validate_stream_config({"url": "http://x", "method": "DELETE"})


def test_stream_agent_usage_no_secret_values():
    config = validate_stream_config(
        {
            "url": "http://x/events",
            "headers": {"Authorization": "Bearer sk-secret-value"},
            "parse": ".delta",
            "expected_seconds": 120,
            "chunk_desc": "每条是一段增量文本",
        }
    )
    usage = prepare_tool_config("http_stream", config, name="日志流")["agent_usage"]
    assert "sk-secret-value" not in usage  # 说明书绝不落 secret 明文
    assert "$AUTHORIZATION" in usage and "Authorization" in usage
    assert "--max-time 150" in usage  # expected + 30
    assert "180000" in usage  # Bash timeout 建议 (expected+60)*1000 ms
    # data 行过滤 + fromjson? 容错（[DONE] 等非 JSON 行不打断 jq）
    assert "sed -un 's/^data: *//p'" in usage
    assert "fromjson? | (.delta) // empty" in usage
    assert "tee stream_output.log" in usage
    assert "每条是一段增量文本" in usage


def test_stream_agent_usage_unbounded_uses_observation_window():
    usage = stream_agent_usage(
        validate_stream_config({"url": "http://x/logs", "duration": "unbounded"}), name="日志"
    )
    assert "观察窗口" in usage and "--max-time 60" in usage


def test_stream_curl_shell_quoting_survives_hostile_input():
    # body 带单引号、parse 试图闭合引号注入——生成命令必须保持转义
    config = validate_stream_config(
        {
            "url": "http://x/events?a='b'",
            "method": "POST",
            "body": '{"customer": "O\'Reilly"}',
            "parse": ".a'; rm -rf /; echo '",
        }
    )
    usage = stream_agent_usage(config, name="t")
    assert "O'\\''Reilly" in usage  # POSIX 单引号转义
    # 用 shell 自己的词法验证：注入内容必须留在引号内，rm 不能成为独立 token
    import shlex

    cmd = next(line for line in usage.splitlines() if line.startswith("curl"))
    tokens = shlex.split(cmd)
    assert "rm" not in tokens and ";" not in tokens
    assert any("O'Reilly" in t for t in tokens)  # body 解引号后完整保留


def test_validate_stream_config_hardening():
    # GET 残留 body 会被丢弃（curl -d 会静默把 GET 变 POST）
    ok = validate_stream_config({"url": "http://x", "method": "GET", "body": '{"a": 1}'})
    assert ok["body"] is None
    # header 名要拼进 shell，非 token 字符直接拒绝
    with pytest.raises(ValueError, match="请求头名称"):
        validate_stream_config({"url": "http://x", "headers": {"X-Auth$(id)": "v"}})
    # Infinity 是 json.loads 能产出的合法值，必须转 400 而不是 500
    with pytest.raises(ValueError, match="整数秒"):
        validate_stream_config({"url": "http://x", "expected_seconds": float("inf")})


def test_endpoints_query_params_type_error():
    with pytest.raises(ValueError, match="query_params"):
        endpoints_to_openapi(
            title="t", description="", base_url="http://x",
            endpoints=[_ep(query_params=1)],
        )


def test_nested_header_secrets_split_and_merge():
    from blade_hub.secret_keys import merge_secrets, split_secrets

    config = {"url": "http://x", "headers": {"Authorization": "Bearer sk-1", "Accept": "text/event-stream"}}
    clean, secrets = split_secrets(config)
    assert "Authorization" not in clean["headers"]  # 明文 config_json 不含 token
    assert secrets == {"headers.Authorization": "Bearer sk-1"}
    assert clean["headers"]["Accept"] == "text/event-stream"

    restored = merge_secrets(clean, secrets)
    assert restored["headers"]["Authorization"] == "Bearer sk-1"
    masked = merge_secrets(clean, secrets, placeholder="***")
    assert masked["headers"]["Authorization"] == "***"
    # 顶层本身带点号的 secret key 不会被误还原成嵌套
    flat_clean, flat_secrets = split_secrets({"x-auth.token": "v", "url": "http://x"})
    assert merge_secrets(flat_clean, flat_secrets)["x-auth.token"] == "v"

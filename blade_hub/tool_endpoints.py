"""接口集与流式工具的 config 生成。

两种新的工具注册形态，都在 create/update 时把「用户表单」编译成「智能体可直接消费
的产物」，之后不再有运行时逻辑：

- 接口集（subtype=http + config.endpoints）：用户手填多个接口 → 生成最小 OpenAPI
  spec 存入 config.openapi_spec。下游全是现成链路：试调用面板走 openapi_spec，
  智能体在沙盒里 `mcp2cli --spec` 直接调用。
- 流式工具（subtype=http_stream）：单接口 + 可选 jq parse 表达式 → 生成
  config.agent_usage 调用说明（含命令模板、超时建议、呈现约定），智能体
  `blade resource get` 拿到即用。parse 在沙盒里以管道执行，平台无运行时逻辑。

注意：生成物一律不内联 header 值（headers 可能含密钥且 config_json 明文存储，
说明书只引用 header 名，值由智能体经 `blade resource get --reveal` 获取）。
"""

from __future__ import annotations

import json
import re
from typing import Any

_HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
# 查询参数名不做封闭白名单（$filter/中文都合法），只挡 JSON 粘贴的特征字符，
# 并要求至少含一个词字符（\w 含 CJK），把 `{`、`[]`、`"status": "x",` 这类碎片拦下
_QUERY_PARAM_FORBIDDEN_RE = re.compile(r'[\s{}",:]')
_WORD_CHAR_RE = re.compile(r"\w")
_STREAM_METHODS = {"GET", "POST"}
_SCHEMA_TYPES = {"string", "integer", "float", "dict", "list"}
_OP_ID_RE = re.compile(r"[^a-zA-Z0-9]+")


def prepare_tool_config(subtype: str, config: dict[str, Any], *, name: str = "", description: str = "") -> dict[str, Any]:
    """create/update 时的统一入口：校验并生成派生字段，返回新 config。

    非 tool/http(_stream) 或没有 endpoints 的普通 http 原样返回。
    校验失败抛 ValueError（router 转 400）。
    """
    if subtype == "http" and isinstance(config.get("endpoints"), list):
        spec = endpoints_to_openapi(
            title=name or "接口集",
            description=description,
            base_url=str(config.get("url") or ""),
            endpoints=config["endpoints"],
        )
        return {**config, "openapi_spec": json.dumps(spec, ensure_ascii=False)}
    if subtype == "http_stream":
        validated = validate_stream_config(config)
        return {**validated, "agent_usage": stream_agent_usage(validated, name=name)}
    return config


# ---------------------------------------------------------------------------
# 接口集 → OpenAPI
# ---------------------------------------------------------------------------


def _reject_json_constant(const: str) -> Any:
    raise ValueError(f"请求体示例包含非标准 JSON 值: {const}")


def _op_id(method: str, path: str) -> str:
    # 统一 method+path：接口名多为中文（归一化后为空），且 method+path 已做唯一性
    # 校验，天然不重复；名字进 summary 就够了（adversarial-review）
    slug = _OP_ID_RE.sub("_", path.strip("/")).strip("_").lower() or "root"
    return f"{method.lower()}_{slug}"


def endpoints_to_openapi(
    *,
    title: str,
    description: str,
    base_url: str,
    endpoints: list[Any],
) -> dict[str, Any]:
    """把接口表单条目编译成最小 OpenAPI 3 文档（纯函数）。

    endpoint 形状（前端表单产物）：
      {name, method, path, description, query_params: [{name, description, required}],
       body_example: JSON 字符串或空}
    """
    if not base_url.strip():
        raise ValueError("接口集缺少服务地址 url")
    if not endpoints:
        raise ValueError("接口集至少要有一个接口")

    paths: dict[str, dict[str, Any]] = {}
    for i, ep in enumerate(endpoints):
        if not isinstance(ep, dict):
            raise ValueError(f"第 {i + 1} 个接口不是对象")
        method = str(ep.get("method") or "").upper()
        path = str(ep.get("path") or "").strip()
        if method not in _HTTP_METHODS:
            raise ValueError(f"第 {i + 1} 个接口的 method 无效: {method or '(空)'}")
        if not path.startswith("/"):
            raise ValueError(f"第 {i + 1} 个接口的路径必须以 / 开头: {path or '(空)'}")

        op: dict[str, Any] = {
            "operationId": _op_id(method, path),
            "summary": str(ep.get("name") or ""),
            "description": str(ep.get("description") or ""),
            "responses": {"200": {"description": "成功"}},
        }

        raw_params = ep.get("query_params") or []
        if not isinstance(raw_params, list):
            raise ValueError(f"第 {i + 1} 个接口的 query_params 必须是数组")
        params = []
        for p in raw_params:
            if not isinstance(p, dict) or not str(p.get("name") or "").strip():
                continue
            pname = str(p["name"]).strip()
            if _QUERY_PARAM_FORBIDDEN_RE.search(pname) or not _WORD_CHAR_RE.search(pname):
                # 最常见的来源是把整段 JSON 粘进了「查询参数」框，逐行劈出 { 、"key": ... 这类名字
                raise ValueError(
                    f"第 {i + 1} 个接口的查询参数名不合法: {pname!r}——"
                    "请按「名称 | 说明 | 必填」每行一个填写，不要粘贴 JSON"
                )
            params.append(
                {
                    "name": pname,
                    "in": "query",
                    "required": bool(p.get("required")),
                    "description": str(p.get("description") or ""),
                    "schema": {"type": "string"},
                }
            )
        if params:
            op["parameters"] = params

        body_example = ep.get("body_example")
        if body_example is not None and not isinstance(body_example, str):
            raise ValueError(f"第 {i + 1} 个接口的请求体示例必须是字符串")
        if isinstance(body_example, str) and body_example.strip():
            try:
                # parse_constant：NaN/Infinity 是 python json 的方言，写进 spec 会让严格消费方解析失败
                example: Any = json.loads(body_example, parse_constant=_reject_json_constant)
            except json.JSONDecodeError as exc:
                raise ValueError(f"第 {i + 1} 个接口的请求体示例不是合法 JSON: {exc}") from exc
            if not isinstance(example, (dict, list)):
                # 裸标量（123 / "abc"）虽是合法 JSON，但既不像请求体，也没法生成有意义的 schema
                raise ValueError(f"第 {i + 1} 个接口的请求体示例必须是 JSON 对象或数组")
            if isinstance(example, list):
                # OpenAPI 3.0 要求 array 必须带 items；按首元素推断，空数组给空 Schema Object
                items: dict[str, Any] = {"type": "object"} if example and isinstance(example[0], dict) else {}
                body_schema: dict[str, Any] = {"type": "array", "items": items}
            else:
                body_schema = {"type": "object"}
            op["requestBody"] = {
                "content": {"application/json": {"schema": body_schema, "example": example}}
            }

        if method.lower() in paths.setdefault(path, {}):
            raise ValueError(f"接口重复: {method} {path}")
        paths[path][method.lower()] = op

    return {
        "openapi": "3.0.3",
        "info": {"title": title, "description": description, "version": "1.0.0"},
        "servers": [{"url": base_url.rstrip("/")}],
        "paths": paths,
    }


# ---------------------------------------------------------------------------
# 流式工具：校验 + 调用说明
# ---------------------------------------------------------------------------


_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]+$")


def validate_stream_config(config: dict[str, Any]) -> dict[str, Any]:
    url = str(config.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("流式工具的 url 必须以 http(s):// 开头")
    method = str(config.get("method") or "GET").upper()
    if method not in _STREAM_METHODS:
        raise ValueError(f"流式工具的 method 只支持 GET/POST: {method}")
    duration = str(config.get("duration") or "bounded")
    if duration not in ("bounded", "unbounded"):
        raise ValueError(f"duration 只支持 bounded/unbounded: {duration}")
    expected = config.get("expected_seconds")
    if duration == "bounded":
        try:
            expected = int(expected) if expected is not None else 60
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("expected_seconds 必须是整数秒") from exc
        if expected <= 0 or expected > 86_400:
            raise ValueError("expected_seconds 必须在 1 到 86400 之间")
    else:
        expected = None
    headers = config.get("headers")
    if headers is not None:
        if not isinstance(headers, dict):
            raise ValueError("headers 必须是对象")
        for key in headers:
            # header 名要拼进生成的 shell 命令，只放行 RFC token 字符（防注入）
            if not _HEADER_NAME_RE.match(str(key)):
                raise ValueError(f"请求头名称只能包含字母、数字和连字符: {key}")
    body = config.get("body")
    if isinstance(body, str) and body.strip():
        try:
            body = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ValueError(f"body 不是合法 JSON: {exc}") from exc
    elif isinstance(body, str):
        body = None
    if method == "GET":
        # GET 带 -d 会被 curl 静默转成 POST，预览与真实调用方法就不一致了
        body = None
    request_schema = config.get("request_schema")
    if request_schema is not None:
        request_schema = validate_request_schema(request_schema)
    if method == "GET":
        request_schema = None
    parse = str(config.get("parse") or "").strip() or None
    out = {**config, "url": url, "method": method, "duration": duration}
    out["parse"] = parse
    out["body"] = body
    if request_schema is not None:
        out["request_schema"] = request_schema
    else:
        out.pop("request_schema", None)
    if expected is not None:
        out["expected_seconds"] = expected
    else:
        out.pop("expected_seconds", None)
    return out


def validate_request_schema(schema: Any) -> dict[str, Any]:
    """Validate the compact request-body schema used by streaming POST tools."""
    # Accept the form-friendly list representation as well as JSON Schema.
    if isinstance(schema, list):
        properties: dict[str, Any] = {}
        required: list[str] = []
        for raw in schema:
            if not isinstance(raw, dict):
                raise ValueError("request_schema 字段必须是对象")
            name = str(raw.get("name") or "").strip()
            if not name:
                raise ValueError("request_schema 字段缺少名称")
            item = {k: raw[k] for k in ("type", "description", "default", "default_value", "const", "fixed_value") if k in raw}
            properties[name] = item
            if raw.get("required"):
                required.append(name)
        schema = {"type": "object", "properties": properties, "required": required}
    if not isinstance(schema, dict):
        raise ValueError("request_schema 必须是对象")
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        raise ValueError("request_schema.properties 必须是对象")
    required = schema.get("required", [])
    if not isinstance(required, list) or any(not isinstance(x, str) for x in required):
        raise ValueError("request_schema.required 必须是字符串数组")
    normalized: dict[str, Any] = {"type": "object", "properties": {}, "required": list(dict.fromkeys(required))}
    for name, raw in properties.items():
        normalized["properties"][name.strip()] = _validate_schema_field(name, raw, depth=1)
    unknown = set(normalized["required"]) - set(normalized["properties"])
    if unknown:
        raise ValueError(f"required 包含未定义字段: {', '.join(sorted(unknown))}")
    return normalized


def _validate_schema_field(name: Any, raw: Any, *, depth: int) -> dict[str, Any]:
    if depth > 3:
        raise ValueError("request_schema 最多支持 3 层嵌套")
    if not isinstance(name, str) or not name.strip() or not isinstance(raw, dict):
        raise ValueError("request_schema 字段必须是对象")
    typ = str(raw.get("type") or "string").lower().replace("interger", "integer")
    if typ not in _SCHEMA_TYPES:
        raise ValueError(f"请求字段类型不支持: {typ}")
    item: dict[str, Any] = {"type": typ}
    if raw.get("default_value") is not None and "default" not in raw:
        raw = {**raw, "default": raw["default_value"]}
    if raw.get("fixed_value") is not None and "const" not in raw:
        raw = {**raw, "const": raw["fixed_value"]}
    if "enum" in raw and "const" not in raw and isinstance(raw["enum"], list) and len(raw["enum"]) == 1:
        raw = {**raw, "const": raw["enum"][0]}
    if "description" in raw and raw["description"] is not None:
        item["description"] = raw["description"]
    if typ == "dict":
        child_properties = raw.get("properties", {})
        child_required = raw.get("required", [])
        if not isinstance(child_properties, dict):
            raise ValueError(f"请求字段 {name} 的 properties 必须是对象")
        if not isinstance(child_required, list) or any(not isinstance(x, str) for x in child_required):
            raise ValueError(f"请求字段 {name} 的 required 必须是字符串数组")
        item["properties"] = {str(child_name).strip(): _validate_schema_field(child_name, child_raw, depth=depth + 1) for child_name, child_raw in child_properties.items()}
        item["required"] = list(dict.fromkeys(child_required))
        unknown = set(item["required"]) - set(item["properties"])
        if unknown:
            raise ValueError(f"字段 {name} 的 required 包含未定义字段: {', '.join(sorted(unknown))}")
    elif typ == "list" and raw.get("items") is not None:
        item["items"] = _validate_schema_field("列表元素", raw["items"], depth=depth + 1)
    for key in ("default", "const"):
        if key in raw and raw[key] is not None:
            item[key] = _coerce_schema_value(raw[key], typ, str(name), item)
    return item


def _coerce_schema_value(value: Any, typ: str, name: str = "字段", spec: dict[str, Any] | None = None) -> Any:
    if typ == "string":
        return str(value)
    if typ == "integer":
        if isinstance(value, bool): raise ValueError(f"{name} 必须是 integer")
        try: return int(value)
        except (TypeError, ValueError, OverflowError) as exc: raise ValueError(f"{name} 必须是 integer") from exc
    if typ == "float":
        if isinstance(value, bool): raise ValueError(f"{name} 必须是 float")
        try: return float(value)
        except (TypeError, ValueError, OverflowError) as exc: raise ValueError(f"{name} 必须是 float") from exc
    if typ == "dict":
        if not isinstance(value, dict): raise ValueError(f"{name} 必须是 dict")
        return coerce_stream_body(spec, value) if spec else value
    if typ == "list":
        if not isinstance(value, list): raise ValueError(f"{name} 必须是 list")
        item_spec = spec.get("items") if spec else None
        return [_coerce_schema_value(item, str(item_spec.get("type") or "string"), f"{name}[{i}]", item_spec) if isinstance(item_spec, dict) else item for i, item in enumerate(value)]
    return value


def coerce_stream_body(schema: dict[str, Any] | None, body: Any) -> Any:
    """Apply defaults/const and convert LLM supplied values according to schema."""
    if not schema:
        return body
    values = body if isinstance(body, dict) else {}
    result: dict[str, Any] = {}
    for name, spec in schema.get("properties", {}).items():
        if "const" in spec:
            result[name] = spec["const"]
        elif name in values:
            result[name] = _coerce_schema_value(values[name], spec["type"], name, spec)
        elif "default" in spec:
            result[name] = spec["default"]
        elif name in schema.get("required", []):
            raise ValueError(f"缺少请求字段: {name}")
    return result


def _sq(text: str) -> str:
    """POSIX 单引号转义——生成的命令会被智能体原样执行，不能信任任何用户输入。"""
    return "'" + text.replace("'", "'\\''") + "'"


def _stream_curl(config: dict[str, Any], *, max_time: int | None, tee: bool = False) -> str:
    """生成 curl 命令模板。header 只列名，值用 shell 变量占位（不落明文）；
    其余用户输入一律 shell 转义（命令会被智能体原样执行）。"""
    parts = ["curl", "-sN"]
    if max_time is not None:
        parts.append(f"--max-time {max_time}")
    method = config.get("method", "GET")
    if method != "GET":
        parts.append(f"-X {method}")
    for key in (config.get("headers") or {}):
        # key 已在 validate_stream_config 校验为 token 字符，可安全内插
        var = re.sub(r"[^A-Za-z0-9]", "_", key).upper()
        parts.append(f'-H "{key}: ${var}"')
    body = config.get("body")
    if body is not None:
        parts.append("-H 'Content-Type: application/json'")
        parts.append(f"-d {_sq(json.dumps(body, ensure_ascii=False))}")
    parts.append(_sq(config["url"]))
    cmd = " ".join(parts)
    parse = config.get("parse")
    if parse:
        # sed -un '...p'：只保留 data 行并去前缀（兼容 data: / data:，丢 event:/id:/心跳）
        # jq -R + fromjson?：非 JSON 行（如 [DONE]）静默跳过而不是让 jq 退出
        # -u / --unbuffered：保持逐 chunk 流出，否则管道攒批、前端流式感消失
        jq_program = f"fromjson? | ({parse}) // empty"
        # -j / --join-output：不要为每个解析结果自动追加换行，保持文本连续输出；
        # --unbuffered 仍确保每个结果立即刷新到下游。
        cmd += f" | sed -un 's/^data: *//p' | jq --unbuffered -Rrj {_sq(jq_program)}"
    if tee:
        cmd += " | tee stream_output.log"
    return cmd


def stream_agent_usage(config: dict[str, Any], *, name: str = "") -> str:
    """生成给智能体看的调用说明（markdown，存 config.agent_usage）。"""
    bounded = config.get("duration") == "bounded"
    expected = config.get("expected_seconds") or 60
    headers = list((config.get("headers") or {}).keys())

    lines = [f"# {name or '流式接口'} 调用说明", ""]
    schema = config.get("request_schema")
    if schema:
        lines += ["## POST 请求体字段", "", "调用时请按字段类型传值（固定值不可覆盖）：", ""]
        def add_schema_lines(properties: dict[str, Any], required: list[str], indent: int = 0) -> None:
            for field, spec in properties.items():
                flags = []
                if field in required: flags.append("必填")
                if "const" in spec: flags.append(f"固定值={spec['const']!r}")
                elif "default" in spec: flags.append(f"默认值={spec['default']!r}")
                prefix = "  " * indent
                lines.append(f"{prefix}- `{field}` ({spec['type']})" + (f"：{spec.get('description', '')}" if spec.get('description') else "") + (f" [{', '.join(flags)}]" if flags else ""))
                if spec.get("type") == "dict": add_schema_lines(spec.get("properties", {}), spec.get("required", []), indent + 1)
                elif spec.get("type") == "list" and isinstance(spec.get("items"), dict):
                    item = spec["items"]
                    lines.append(f"{prefix}  - 列表元素 ({item.get('type', 'string')})")
                    if item.get("type") == "dict": add_schema_lines(item.get("properties", {}), item.get("required", []), indent + 2)
        add_schema_lines(schema.get("properties", {}), schema.get("required", []))
        example = {}
        for field, spec in schema.get("properties", {}).items():
            if "const" in spec: example[field] = spec["const"]
            elif "default" in spec: example[field] = spec["default"]
            else: example[field] = {"string": "", "integer": 0, "float": 0.0, "dict": {}, "list": []}[spec["type"]]
        lines += ["", "请求体示例：", "```json", json.dumps(example, ensure_ascii=False), "```", ""]
    if bounded:
        lines += [
            f"这是一个**长时间运行的流式接口**（SSE），预计运行约 {expected} 秒后自动结束。",
            "",
            "## 前台调用（推荐）",
            "",
            "```bash",
            _stream_curl(config, max_time=expected + 30, tee=True),
            "```",
            "",
            f"- 调用 Bash 工具时把 timeout 设为 {(expected + 60) * 1000}（毫秒），别用默认值，避免流没结束就被截断。",
            "- 输出同时保存在 stream_output.log；如果你拿到的结果显示被截断，读该文件再总结。",
        ]
    else:
        lines += [
            "这是一个**持续推送的流式接口**（SSE），不会自动结束。",
            "",
            "## 观察窗口模式（推荐）",
            "",
            "前台执行一个固定时长的观察窗口（下面模板是 60 秒，可按需调整 --max-time 和 Bash timeout），"
            "窗口内输出会实时展示，结束后基于收到的内容总结；需要继续观察就再开一个窗口：",
            "",
            "```bash",
            _stream_curl(config, max_time=60, tee=True),
            "```",
            "",
            "- 调用 Bash 工具时把 timeout 设为窗口时长 + 30 秒（毫秒）。",
            "- 需要长期收集时改用 Bash 后台执行并把输出重定向到文件，定期读文件查看增量，不需要时停止进程。",
        ]
    if headers:
        lines += [
            "",
            "## 鉴权",
            "",
            f"命令模板中的 header（{', '.join(headers)}）值不在本说明里。"
            "先用 `blade resource get <本资源ID> --reveal --json` 取到 headers 的实际值，"
            "通过环境变量传入命令，不要把值写进命令明文。",
        ]
    chunk_desc = str(config.get("chunk_desc") or "").strip()
    if chunk_desc:
        lines += ["", "## 输出内容", "", chunk_desc]
    if config.get("parse"):
        lines += [
            "",
            "命令已带解析管道（jq），你看到的每行是解析后的内容，不是原始 SSE 帧。",
        ]
    lines += [
        "",
        "## 呈现约定",
        "",
        "- 命令输出会**自动实时流式展示**给用户，执行期间你不需要做任何事，也不要提前中断。",
        "- 结束后基于完整输出做简短总结即可，**不要把逐条输出原样复述一遍**（用户已经看到了）。",
    ]
    return "\n".join(lines)

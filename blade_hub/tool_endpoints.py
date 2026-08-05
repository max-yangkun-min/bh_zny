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
_STREAM_METHODS = {"GET", "POST"}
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
            params.append(
                {
                    "name": str(p["name"]).strip(),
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
                example: Any = json.loads(body_example)
            except json.JSONDecodeError as exc:
                raise ValueError(f"第 {i + 1} 个接口的请求体示例不是合法 JSON: {exc}") from exc
            op["requestBody"] = {
                "content": {"application/json": {"schema": {"type": "object"}, "example": example}}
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
    parse = str(config.get("parse") or "").strip() or None
    out = {**config, "url": url, "method": method, "duration": duration}
    out["parse"] = parse
    out["body"] = body
    if expected is not None:
        out["expected_seconds"] = expected
    else:
        out.pop("expected_seconds", None)
    return out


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
        cmd += f" | sed -un 's/^data: *//p' | jq --unbuffered -Rrc {_sq(jq_program)}"
    if tee:
        cmd += " | tee stream_output.log"
    return cmd


def stream_agent_usage(config: dict[str, Any], *, name: str = "") -> str:
    """生成给智能体看的调用说明（markdown，存 config.agent_usage）。"""
    bounded = config.get("duration") == "bounded"
    expected = config.get("expected_seconds") or 60
    headers = list((config.get("headers") or {}).keys())

    lines = [f"# {name or '流式接口'} 调用说明", ""]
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

"""固定流程(DSL v1)的节点规则校验:skill 目录里 ``flows/*.yaml`` 发布时用(见 skill_flows.py)。纯函数,无 IO。

规则与 ba ``host/resources/flow.py`` 逐条一致——ba 运行时会再校验一遍,两边不一致就会
「bh 发布成功、ba 运行时失败」,改规则两边一起改。

引用 ``{{id}}``:
- prompt / result / else_output 里做文本替换。
- command 里展开成 ``"${BLADE_STEP_<id>}"`` 并通过 env 传值——shell 展开变量不再
  解析其内容,注入面在 shell 层关闭。
- 可达性:顶层前序步骤;parallel 完成后其所有分支步骤;choice 分支内步骤对外不可见,
  只能引用 choice 聚合值。
"""

from __future__ import annotations

import re
from typing import Any

from .kinds import STEP_ID_RE
from .limits import LIMITS

FLOW_VERSION = 1
REF_RE = re.compile(r"\{\{([a-z][a-z0-9_]{0,31})\}\}")
_ANY_REF_RE = re.compile(r"\{\{([^{}]*)\}\}")

# 字段白名单与 ba host/resources/flow.py 一致:多余字段 ba 运行时拒,发布时就得拦
_TOP_KEYS = {"version", "inputs", "steps", "result"}
_COMMON_KEYS = {"id", "type", "description"}
_STEP_KEYS = {
    "agent": _COMMON_KEYS | {"prompt", "skill"},
    "command": _COMMON_KEYS | {"command"},
    "parallel": _COMMON_KEYS | {"branches"},
    "choice": _COMMON_KEYS | {"prompt", "command", "then", "else", "else_stop", "else_output"},
    "end": _COMMON_KEYS | {"output"},
}


class FlowError(ValueError):
    pass


# ---------------------------------------------------------------- 校验 ----


def validate_flow_dict(data: Any) -> dict:
    """已反序列化的流程(JSON 或 YAML 都到这)→ 校验过的 dict;非法抛 FlowError。

    """
    if not isinstance(data, dict):
        raise FlowError("流程顶层必须是对象")
    unknown = sorted(map(str, set(data) - _TOP_KEYS))
    if unknown:
        raise FlowError(f"流程顶层有不认识的字段: {'、'.join(map(str, unknown))}(只能用 version / inputs / steps / result)")
    if type(data.get("version")) is not int or data["version"] != FLOW_VERSION:
        raise FlowError(f"流程的 version 必须是 {FLOW_VERSION}")
    steps = data.get("steps")
    if not isinstance(steps, list) or not steps:
        raise FlowError("流程必须包含非空 steps 数组")
    seen: set[str] = set()
    total = _validate_steps(steps, seen, nested=False)
    if total > LIMITS.flow_steps:
        raise FlowError(f"步骤总数超过上限 {LIMITS.flow_steps}")
    input_names = _validate_inputs(data.get("inputs"), seen)
    result = data.get("result")
    if result is not None and not isinstance(result, str):
        raise FlowError("result 必须是字符串")
    available = _check_references(steps, set(input_names))
    if isinstance(result, str):
        _check_template(result, available, "result")
    return data


def _validate_inputs(inputs: Any, step_ids: set[str]) -> list[str]:
    """顶层 inputs 声明(「开始」节点的参数):与步骤 id 同命名空间,同规则同上限。"""
    if inputs is None:
        return []
    if not isinstance(inputs, list) or len(inputs) > 16:
        raise FlowError("inputs 必须是数组(最多 16 个参数)")
    names: list[str] = []
    for item in inputs:
        if not isinstance(item, dict):
            raise FlowError("inputs 每项必须是对象")
        name = item.get("name")
        if not (isinstance(name, str) and STEP_ID_RE.fullmatch(name)):
            raise FlowError(f"输入参数名非法: {name!r}(小写字母开头,字母/数字/下划线,≤32)")
        if name in names:
            raise FlowError(f"输入参数名重复: {name}")
        if name in step_ids:
            raise FlowError(f"输入参数 {name} 与步骤 id 重名")
        unknown = sorted(map(str, set(item) - {"name", "description", "default", "required"}))
        if unknown:
            raise FlowError(f"输入参数 {name} 有不认识的字段: {'、'.join(map(str, unknown))}(只能用 name / description / default / required)")
        for key in ("description", "default"):
            value = item.get(key)
            if value is None:
                continue
            if not isinstance(value, str):
                raise FlowError(f"输入参数 {name} 的 {key} 必须是字符串")
            if len(value) > LIMITS.flow_text:
                raise FlowError(f"输入参数 {name} 的 {key} 过长")
        default = item.get("default")
        if isinstance(default, str) and len(default.encode("utf-8")) > LIMITS.flow_env_value_bytes:
            raise FlowError(f"输入参数 {name} 的默认值过大(上限 {LIMITS.flow_env_value_bytes} 字节)")
        if item.get("required") is not None and not isinstance(item["required"], bool):
            raise FlowError(f"输入参数 {name} 的 required 必须是布尔")
        names.append(name)
    return names


def _text(step: dict, key: str, sid: str, *, required: bool) -> str | None:
    value = step.get(key)
    if value is None:
        if required:
            raise FlowError(f"步骤 {sid} 缺少 {key}")
        return None
    if not isinstance(value, str):
        raise FlowError(f"步骤 {sid} 的 {key} 必须是字符串")
    if required and not value.strip():
        raise FlowError(f"步骤 {sid} 的 {key} 不能为空")
    if len(value) > LIMITS.flow_text:
        raise FlowError(f"步骤 {sid} 的 {key} 过长")
    return value


def _validate_steps(steps: list, seen: set[str], *, nested: bool, in_parallel: bool = False) -> int:
    total = 0
    for step in steps:
        if not isinstance(step, dict):
            raise FlowError("step 必须是对象")
        sid = step.get("id")
        if not (isinstance(sid, str) and STEP_ID_RE.fullmatch(sid)):
            raise FlowError(f"step id 非法: {sid!r}(小写字母开头,字母/数字/下划线,≤32)")
        if sid in seen:
            raise FlowError(f"step id 重复: {sid}")
        seen.add(sid)
        _text(step, "description", sid, required=False)
        stype = step.get("type")
        extra = sorted(map(str, set(step) - _STEP_KEYS.get(stype if isinstance(stype, str) else "", set(step))))
        if extra:
            raise FlowError(f"步骤 {sid} 有不认识的字段: {'、'.join(map(str, extra))}")
        total += 1
        if stype == "agent":
            _text(step, "prompt", sid, required=True)
            _text(step, "skill", sid, required=False)
        elif stype == "command":
            _text(step, "command", sid, required=True)
        elif stype in ("parallel", "choice"):
            if nested:
                raise FlowError(f"步骤 {sid}: 分支内不可再嵌套 {stype}")
            if stype == "parallel":
                branches = step.get("branches")
                lo, hi = LIMITS.flow_branches_min, LIMITS.flow_branches_max
                if not (isinstance(branches, list) and lo <= len(branches) <= hi):
                    raise FlowError(f"parallel 步骤 {sid} 需要 {lo}~{hi} 个分支")
                for branch in branches:
                    if not (isinstance(branch, list) and branch):
                        raise FlowError(f"parallel 步骤 {sid} 的分支必须是非空步骤数组")
                    total += _validate_steps(branch, seen, nested=True, in_parallel=True)
            else:
                total += _validate_choice(step, sid, seen)
        elif stype == "end":
            # 结束节点:到此终止整个工作流(编译成 return)。并行分支里的 return 只能
            # 退出该分支函数、无法终止全流程,语义骗人,禁掉;后续步骤永不可达,也禁。
            _text(step, "output", sid, required=False)
            if in_parallel:
                raise FlowError(f"步骤 {sid}: 结束节点不能放在并行分支里")
            if step is not steps[-1]:
                raise FlowError(f"步骤 {sid}: 结束节点后面不能再有步骤")
        else:
            raise FlowError(f"步骤 {sid} 的 type 未知: {stype!r}")
    return total


def _validate_choice(step: dict, sid: str, seen: set[str]) -> int:
    has_prompt = bool((_text(step, "prompt", sid, required=False) or "").strip())
    has_command = bool((_text(step, "command", sid, required=False) or "").strip())
    if has_prompt == has_command:
        raise FlowError(f"choice 步骤 {sid} 的条件必须二选一:prompt 或 command")
    then_steps = step.get("then")
    if not (isinstance(then_steps, list) and then_steps):
        raise FlowError(f"choice 步骤 {sid} 的 then 必须是非空步骤数组")
    total = _validate_steps(then_steps, seen, nested=True)
    else_steps = step.get("else")
    if else_steps is not None:
        if not isinstance(else_steps, list):
            raise FlowError(f"choice 步骤 {sid} 的 else 必须是步骤数组")
        total += _validate_steps(else_steps, seen, nested=True)
    else_stop = step.get("else_stop")
    if else_stop is not None and not isinstance(else_stop, bool):
        raise FlowError(f"choice 步骤 {sid} 的 else_stop 必须是布尔")
    if else_stop:
        if else_steps:
            raise FlowError(f"choice 步骤 {sid}: else_stop 与 else 分支不能同时给")
        _text(step, "else_output", sid, required=False)
    return total


def _check_template(template: str, available: set[str], where: str) -> None:
    for ref in _ANY_REF_RE.findall(template):
        if not STEP_ID_RE.fullmatch(ref):
            raise FlowError(f"{where} 的引用 {{{{{ref}}}}} 不是合法 step id")
        if ref not in available:
            raise FlowError(f"{where} 引用了尚不可用的步骤: {ref!r}")


def _check_references(steps: list, available: set[str]) -> set[str]:
    """按执行顺序校验引用,返回执行完后保证存在的 id 集合。"""
    current = set(available)
    for step in steps:
        sid = step["id"]
        stype = step["type"]
        if stype == "agent":
            _check_template(step["prompt"], current, f"步骤 {sid} 的 prompt")
        elif stype == "command":
            _check_template(step["command"], current, f"步骤 {sid} 的 command")
            shell_command(step["command"])
        elif stype == "end":
            if (step.get("output") or "").strip():
                _check_template(step["output"], current, f"步骤 {sid} 的 output")
            continue  # end 不产出值,sid 不进可引用集(否则 result 能引到一个永不存在的键)
        elif stype == "parallel":
            produced: set[str] = set()
            for branch in step["branches"]:
                produced |= _check_references(branch, current) - current
            current |= produced
        elif stype == "choice":
            cond = step.get("command") if (step.get("command") or "").strip() else step["prompt"]
            _check_template(cond, current, f"步骤 {sid} 的条件")
            if (step.get("command") or "").strip():
                shell_command(cond)
            _check_references(step["then"], current)
            if step.get("else"):
                _check_references(step["else"], current)
            if step.get("else_stop") and isinstance(step.get("else_output"), str):
                _check_template(step["else_output"], current, f"步骤 {sid} 的 else_output")
        current.add(sid)
    return current


# 结束标记:'WORD' / "WORD" / \\WORD / WORD,取 bash 去引号后的字面量
_HEREDOC_RE = re.compile(r"""<<(-?)[ \t]*(?:'([^'\n]+)'|"([^"\n]+)"|\\?([A-Za-z_][A-Za-z0-9_.-]*))""")


def shell_command(command: str) -> tuple[str, list[str]]:
    """``{{id}}`` → 变量展开;返回 (命令文本, 引用到的 id 列表)。与 ba host/resources/flow.py 同款。

    按引号上下文选替换形式,保证任何位置都是合法 shell 且值不被二次解析:
    - 无引号:``"${BLADE_STEP_id}"``
    - 双引号内:``${BLADE_STEP_id}``(已在引号里)
    - 单引号内:``'"${BLADE_STEP_id}"'``(关掉单引号、插入、再打开)
    ``$(…)`` 与反引号内部是全新的引号上下文,压栈处理。引号未闭合 → FlowError。
    ``$(( ))`` 与 heredoc 正文里不能引用 ``{{id}}``(值会被算术求值 / 带字面引号)。
    """
    out: list[str] = []
    stack: list[str | None] = [None]
    kinds: list[str] = [""]
    depth: list[int] = [0]
    ids: list[str] = []
    ticks = 0

    def _push(text: str) -> None:
        nonlocal ticks
        out.append(text)
        ticks += text.count("`")

    heredocs: list[tuple[str, bool]] = []
    i, n = 0, len(command)
    while i < n:
        ch = command[i]
        quote = stack[-1]
        if ch == "\n" and quote is None and heredocs:
            _push(ch)
            i += 1
            for delimiter, strip_tabs in heredocs:
                while i < n:
                    end = command.find("\n", i)
                    line = command[i:] if end == -1 else command[i:end]
                    i = n if end == -1 else end + 1
                    _push(line + ("" if end == -1 else "\n"))
                    if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                        break
                    if REF_RE.search(line):
                        raise FlowError(
                            f"heredoc 正文里不能直接引用 {{{{id}}}}(值会带上引号或不展开);改用 printf '%s' {{{{id}}}} 写文件: {command!r}"
                        )
            heredocs = []
            continue
        if quote is None and command.startswith("<<", i) and not command.startswith("<<<", i):
            m = _HEREDOC_RE.match(command, i)
            if m:
                heredocs.append((m.group(2) or m.group(3) or m.group(4), m.group(1) == "-"))
                _push(m.group(0))
                i = m.end()
                continue
        if quote != "'" and command.startswith("$((", i):
            parens, j = 0, i + 3
            while j < n:
                if command[j] == "(":
                    parens += 1
                elif command[j] == ")":
                    if parens:
                        parens -= 1
                    elif command.startswith("))", j):
                        break
                j += 1
            else:
                raise FlowError(f"命令的 $(( 未闭合: {command!r}")
            if REF_RE.search(command, i, j):
                raise FlowError(f"算术展开 $(( )) 里不能引用 {{{{id}}}};先赋给变量再算: {command!r}")
            _push(command[i : j + 2])
            i = j + 2
            continue
        if quote != "'" and ch == "\\" and i + 1 < n:
            _push(command[i : i + 2])
            i += 2
            continue
        if quote != "'" and command.startswith("$(", i):
            stack.append(None)
            kinds.append("$(")
            depth.append(0)
            _push("$(")
            i += 2
            continue
        if quote != "'" and ch == "`":
            if len(stack) > 1 and stack[-1] is None and kinds[-1] == "`" and ticks % 2 == 1:
                stack.pop()
                kinds.pop()
                depth.pop()
            else:
                stack.append(None)
                kinds.append("`")
                depth.append(0)
            _push(ch)
            i += 1
            continue
        if quote is None and ch == "(" and len(stack) > 1:
            depth[-1] += 1
            _push(ch)
            i += 1
            continue
        if quote is None and ch == ")" and len(stack) > 1:
            if depth[-1]:
                depth[-1] -= 1
            elif kinds[-1] == "$(":
                stack.pop()
                kinds.pop()
                depth.pop()
            _push(ch)
            i += 1
            continue
        if ch in ("'", '"') and (quote is None or quote == ch):
            stack[-1] = None if quote == ch else ch
            _push(ch)
            i += 1
            continue
        m = REF_RE.match(command, i)
        if m:
            var = f"${{BLADE_STEP_{m.group(1)}}}"
            _push(var if quote == '"' else f'"{var}"' if quote is None else f"'\"{var}\"'")
            if m.group(1) not in ids:
                ids.append(m.group(1))
            i = m.end()
            continue
        _push(ch)
        i += 1
    if stack[-1] is not None or len(stack) > 1:
        raise FlowError(f"命令的引号或 $( 未闭合: {command!r}")
    return "".join(out), ids

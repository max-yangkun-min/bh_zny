"""skill 目录里的固定流程 ``flows/<name>.yaml``：发布/上传时的校验。

「工作流并入 Skill」设计 §3 / §7：流程不是独立资源，是 skill 目录里的文件；
``flows/main.yaml`` 存在 ⇒ 这个 skill 的主体是固定流程（列表/详情打 ⚡）。

节点规则（agent / command / parallel / choice、``{{id}}`` 引用）与 8 月 DSL v1
完全一致，直接复用 ``registry.flow.validate_flow_dict``——这里只管 YAML 反序列化、
文件名、大小，以及「步骤 id 可省略」这一点 YAML 友好性。
"""

from __future__ import annotations

import re
from collections.abc import Iterable

import yaml

from .registry.flow import FLOW_VERSION, FlowError, validate_flow_dict

FLOWS_DIR = "flows/"
FLOW_MAIN_PATH = "flows/main.yaml"
FLOW_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_FLOW_BYTES = 256 * 1024

_STEP_LISTS = ("then", "else")


def flow_name_from_path(path: str) -> str:
    """``flows/<name>.yaml`` → name；不合规抛 FlowError（带路径与原因）。"""
    if not path.startswith(FLOWS_DIR):
        raise FlowError(f"{path}: 流程文件必须放在 flows/ 目录下")
    rest = path[len(FLOWS_DIR):]
    if rest.endswith(".yml"):
        raise FlowError(f"{path}: 流程文件请用 .yaml 后缀")
    if not rest.endswith(".yaml"):
        raise FlowError(f"{path}: flows/ 目录下只能放 .yaml 流程文件")
    name = rest[: -len(".yaml")]
    if not FLOW_NAME_RE.fullmatch(name):
        raise FlowError(
            f"{path}: 流程名非法（小写字母/数字开头，字母、数字、下划线、连字符，≤64，不能有子目录）"
        )
    return name


def validate_flow_yaml(path: str, text: str | bytes) -> dict:
    """校验一个流程文件，返回规范化后的 dict；非法抛 FlowError，消息带文件名。"""
    flow_name_from_path(path)
    raw = text if isinstance(text, bytes) else text.encode("utf-8")
    if len(raw) > MAX_FLOW_BYTES:
        raise FlowError(f"{path}: 流程文件过大（>{MAX_FLOW_BYTES // 1024} KiB）")
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise FlowError(f"{path}: 不是合法 YAML: {_yaml_reason(exc)}") from None
    except RecursionError:
        # PyYAML 的构造器是递归的：几千层嵌套的 [[[[…]]]] 会先在这里炸，不能让它变 500
        raise FlowError(f"{path}: 嵌套过深") from None
    if not isinstance(data, dict):
        raise FlowError(f"{path}: 流程顶层必须是键值对象")
    # YAML 写手不必再抄一行 version；只有显式写了才按规则校验
    data.setdefault("version", FLOW_VERSION)
    inputs = data.get("inputs")
    reserved = {
        item["name"] for item in inputs if isinstance(item, dict) and isinstance(item.get("name"), str)
    } if isinstance(inputs, list) else set()
    _fill_step_ids(data.get("steps"), reserved)
    try:
        return validate_flow_dict(data)
    except FlowError as exc:
        raise FlowError(f"{path}: {exc}") from None


def validate_skill_flows(files: dict[str, bytes]) -> bool:
    """对一个 skill 文件集合里的全部 ``flows/*`` 做校验；返回是否含 ``flows/main.yaml``。

    非法抛 FlowError（消息已带文件名）。``flows/`` 下混进非 .yaml 文件同样报错——
    那里只放流程，别的东西放错地方会让人以为是流程的一部分。
    """
    has_main = False
    for path in sorted(files):
        if not path.startswith(FLOWS_DIR):
            continue
        validate_flow_yaml(path, files[path])
        if path == FLOW_MAIN_PATH:
            has_main = True
    return has_main


def _fill_step_ids(steps: object, reserved: set[str] = frozenset()) -> None:
    """省略 ``id`` 的步骤按出现顺序补 ``s1, s2…``（跳过已被显式占用的名字与输入名——
    输入与步骤共用一个命名空间）。

    只补 id，不做别的校验——结构不对的留给 validate_flow_dict 报。
    """
    if not isinstance(steps, list):
        return
    taken = set(reserved) | {s.get("id") for s in _walk(steps) if isinstance(s.get("id"), str)}
    counter = 0
    for step in _walk(steps):
        if step.get("id") is not None:
            continue
        while True:
            counter += 1
            candidate = f"s{counter}"
            if candidate not in taken:
                break
        taken.add(candidate)
        step["id"] = candidate


def _walk(steps: Iterable[object], depth: int = 0):
    """顶层 + 一层分支（parallel 的 branches、choice 的 then/else）。

    规则本身就不允许分支里再嵌套（validate_flow_dict 会报），所以这里不往更深走——
    也免得一份故意套几千层的 YAML 把补 id 这一步递归炸成 500。
    """
    for step in steps:
        if not isinstance(step, dict):
            continue
        yield step
        if depth >= 1:
            continue
        branches = step.get("branches")
        if isinstance(branches, list):
            for branch in branches:
                if isinstance(branch, list):
                    yield from _walk(branch, depth + 1)
        for key in _STEP_LISTS:
            sub = step.get(key)
            if isinstance(sub, list):
                yield from _walk(sub, depth + 1)


def _yaml_reason(exc: yaml.YAMLError) -> str:
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None) or str(exc).splitlines()[0]
    if mark is not None:
        return f"第 {mark.line + 1} 行: {problem}"
    return str(problem)

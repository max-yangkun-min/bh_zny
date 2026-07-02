"""上传 solution 前的完整校验。

输入是解包后的文件字典(相对路径 → bytes,见 routers/solutions.py `_unpack_solution_zip`),
**一次性**收集**所有**问题,返回中文自然语言清单(空 = 通过)。上传端点据此整批返回,
让用户一次看到全部要改的地方,而不是改一个报一个。

校验项:solution.yaml 必填/枚举(type 必填,只能 embedded/custom) → embedded 必须带
ui.json(solution-app 还要三块齐全) → 角色目录/role.yaml/AGENTS.md.j2 可编译/local_skills →
每个 SKILL.md frontmatter → logo 路径 → type 与 deploy/ 一致性(custom 必须可部署)。
"""

from __future__ import annotations

import json
import posixpath
import re
from typing import Any

import yaml

ALLOWED_LAYOUT_TYPES = frozenset(
    {"default", "skill-editor", "blade-coa", "chat-preview", "chat-only", "solution-app"}
)
SOLUTION_TYPES = frozenset({"embedded", "custom"})
_IMG_EXT = (".svg", ".png", ".webp", ".jpg", ".jpeg")
_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\n(.*?\n)---[ \t]*\n", re.DOTALL)

_INVALID = object()  # _load_yaml 解析失败的哨兵(区别于「文件不存在」的 None)


def _load_yaml(files: dict[str, bytes], path: str) -> Any:
    raw = files.get(path)
    if raw is None:
        return None
    try:
        return yaml.safe_load(raw.decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError):
        return _INVALID


def _skill_exists(files: dict[str, bytes], skill_id: str) -> bool:
    # local skill 两种布局:skills/<id>/ 或 skills/builtin/<id>/(与 blade-agent 对齐)
    return (
        f"skills/{skill_id}/SKILL.md" in files
        or f"skills/builtin/{skill_id}/SKILL.md" in files
    )


def validate_solution_files(files: dict[str, bytes]) -> list[str]:
    """校验解包后的 solution 包,返回中文错误清单(空=通过)。"""
    # 1. 顶层 solution.yaml ——— 缺它无法继续
    if "solution.yaml" not in files:
        return ["缺少顶层 solution.yaml(解决方案清单,必需)"]
    raw = _load_yaml(files, "solution.yaml")
    if raw is _INVALID:
        return ["solution.yaml 不是合法的 YAML,无法解析"]
    if not isinstance(raw, dict) or not raw:
        return ["solution.yaml 内容为空或不是键值结构(应是顶层清单字段)"]

    errors: list[str] = []

    # 2. solution.yaml 必填 / 枚举
    if not (isinstance(raw.get("id"), str) and raw["id"].strip()):
        errors.append("solution.yaml 缺少非空的 id 字段")
    mv = raw.get("manifest_version")
    if mv is not None and mv != 3:
        errors.append(f"manifest_version 当前仅支持 3,你写的是 {mv!r}")
    layout = raw.get("layout_type")
    if layout is not None and layout not in ALLOWED_LAYOUT_TYPES:
        errors.append(
            f"layout_type 非法:{layout!r}(可选:{', '.join(sorted(ALLOWED_LAYOUT_TYPES))})"
        )
    # type 必填:显式声明 embedded(内嵌) / custom(自定义),不再从 deploy/ 推断默认。
    sol_type = raw.get("type")
    if sol_type is None or (isinstance(sol_type, str) and not sol_type.strip()):
        errors.append("solution.yaml 缺少 type 字段(必须显式声明,只能是 embedded 或 custom)")
        sol_type = None
    elif sol_type not in SOLUTION_TYPES:
        errors.append(f"type 非法:{sol_type!r}(只能是 embedded 或 custom)")
        sol_type = None

    # embedded 必须带 ui.json(内嵌方案的应用界面配置):平台据此渲染方案页,缺失会白屏。
    # solution-app 布局还要 branding/list/create 三块齐全——只写一半平台读到残缺配置会崩
    # (见 solution_dev_guide/embedded.md)。custom 自带前端,不看 ui.json。
    if sol_type == "embedded":
        if "ui.json" not in files:
            errors.append("type 为 embedded(内嵌)但缺少 ui.json(内嵌方案的应用界面配置,必需)")
        else:
            try:
                ui: Any = json.loads(files["ui.json"].decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                ui = _INVALID
            if ui is _INVALID:
                errors.append("ui.json 不是合法的 JSON,无法解析")
            elif not isinstance(ui, dict) or not ui:
                errors.append("ui.json 内容为空或不是 JSON 对象(应含 branding / list / create)")
            elif layout == "solution-app":
                missing = [k for k in ("branding", "list", "create") if k not in ui]
                if missing:
                    errors.append(
                        "ui.json 缺少必需的顶层块:" + "、".join(missing)
                        + "(solution-app 布局要 branding / list / create 三块齐全,缺了界面会崩)"
                    )

    logo = raw.get("logo")
    if isinstance(logo, str) and logo.strip():
        lp = logo.strip().lstrip("/")
        if not lp.lower().endswith(_IMG_EXT):
            errors.append(f"logo 必须是图片文件({'/'.join(_IMG_EXT)}),你写的是 {logo!r}")
        elif lp not in files:
            errors.append(f"logo 指向的文件 {logo!r} 不在包里")

    roles = raw.get("roles")
    if roles is not None and not isinstance(roles, list):
        errors.append("roles 应是角色 id 列表")
        roles = []
    roles = roles or []

    # 3. 角色:目录 / role.yaml / AGENTS.md.j2 可编译 / local_skills 存在
    for rid_raw in roles:
        rid = str(rid_raw)
        role_yaml_path = f"roles/{rid}/role.yaml"
        if role_yaml_path not in files:
            errors.append(f"角色 {rid!r} 缺少 roles/{rid}/role.yaml")
            continue
        role = _load_yaml(files, role_yaml_path)
        if role is _INVALID:
            errors.append(f"角色 {rid!r} 的 role.yaml 不是合法的 YAML")
            continue
        if not isinstance(role, dict):
            errors.append(f"角色 {rid!r} 的 role.yaml 应是键值结构")
            continue
        # AGENTS.md.j2:role 级优先,否则 solution 级;存在就要能 jinja 编译
        tpl = files.get(f"roles/{rid}/AGENTS.md.j2") or files.get("AGENTS.md.j2")
        if tpl is not None:
            try:
                import jinja2
            except ImportError:
                jinja2 = None  # 没装 jinja2 就跳过模板编译检查,不误报
            if jinja2 is not None:
                try:
                    jinja2.Environment(loader=jinja2.BaseLoader()).from_string(
                        tpl.decode("utf-8", "replace")
                    )
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"角色 {rid!r} 的 AGENTS.md.j2 模板编译失败:{exc}")
        for sk in role.get("local_skills") or []:
            if not _skill_exists(files, str(sk)):
                errors.append(
                    f"角色 {rid!r} 引用的本地技能 {sk!r} 找不到"
                    f"(应有 skills/{sk}/SKILL.md 或 skills/builtin/{sk}/SKILL.md)"
                )

    # 4. 每个 SKILL.md 的 frontmatter(name / description 必填)
    for path in sorted(files):
        if path != "SKILL.md" and not path.endswith("/SKILL.md"):
            continue
        sid = path[: -len("/SKILL.md")] or path
        text = files[path].decode("utf-8", "replace")
        m = _FRONTMATTER_RE.match(text)
        if not m:
            errors.append(f"技能 {sid} 的 SKILL.md 缺少 frontmatter(--- name/description ---)")
            continue
        try:
            fm = yaml.safe_load(m.group(1)) or {}
        except yaml.YAMLError:
            errors.append(f"技能 {sid} 的 SKILL.md frontmatter 不是合法 YAML")
            continue
        if not isinstance(fm, dict):
            errors.append(f"技能 {sid} 的 SKILL.md frontmatter 应是键值结构")
            continue
        for key in ("name", "description"):
            v = fm.get(key)
            if not (isinstance(v, str) and v.strip()):
                errors.append(f"技能 {sid} 的 SKILL.md frontmatter 缺少非空 {key}")

    # 5. type 与 deploy/ 一致性(custom 必须能真部署)
    meta = _load_yaml(files, "deploy/meta.yaml")
    if meta is _INVALID:
        errors.append("deploy/meta.yaml 不是合法的 YAML")
        meta = None
    elif meta is not None and not isinstance(meta, dict):
        errors.append("deploy/meta.yaml 应是键值结构")
        meta = None
    install_required = bool(isinstance(meta, dict) and meta.get("install_required"))
    effective = sol_type if sol_type in SOLUTION_TYPES else ("custom" if install_required else "embedded")
    if effective == "custom":
        if "deploy/meta.yaml" not in files:
            errors.append("type 为 custom(自定义,自带前端/服务)但缺少 deploy/meta.yaml,无法部署上线")
        elif not install_required:
            errors.append("custom 方案的 deploy/meta.yaml 需设 install_required: true 才能真正部署")
        elif isinstance(meta, dict):
            compose = str(meta.get("compose_file") or "docker-compose.yaml")
            compose_path = posixpath.normpath(posixpath.join("deploy", compose))
            compose_data = _load_yaml(files, compose_path)
            # compose_file 约定在 deploy/ 下;带 .. 逃出去会把包根下任意 YAML 当
            # compose 读(无 services 即静默通过,部署时才炸)——先拒(Codex PR #192 P2)。
            if not compose_path.startswith("deploy/"):
                errors.append(f"compose_file 越界 deploy/ 目录: {compose!r}")
            elif compose_path not in files:
                errors.append(f"deploy/ 缺少编排文件 {compose}")
            elif compose_data is _INVALID:
                errors.append(f"deploy/{compose} 不是合法的 YAML")
            else:
                # build context 按 docker 惯例相对 compose 文件所在目录解析——
                # compose_file 指到子目录(如 prod/docker-compose.yaml)时基准跟着走,
                # 不能写死 deploy/(Codex PR #192 P2)。
                errors.extend(
                    _check_build_dockerfiles(
                        compose_data, files, base_dir=posixpath.dirname(compose_path)
                    )
                )

    return errors


def _check_build_dockerfiles(
    compose: Any, files: dict[str, bytes], *, base_dir: str = "deploy"
) -> list[str]:
    """custom 静态校验:compose 里 build 的 service，其 build.context/Dockerfile 必须在包内。

    ``base_dir`` 是 compose 文件所在目录（方案内相对路径）,相对 context 以它为基准。
    只做静态检查（Dockerfile 是否齐全、context 是否越界），**不真构建**——真正的
    预编译由 CLI（``blade solution publish``）在发布前跑，服务端不背构建负担。
    """
    out: list[str] = []
    services = compose.get("services") if isinstance(compose, dict) else None
    if not isinstance(services, dict):
        return out
    for sname, svc in services.items():
        if not isinstance(svc, dict):
            continue
        build = svc.get("build")
        if build is None:
            continue
        inline = ""
        if isinstance(build, str):
            ctx, dockerfile = build, "Dockerfile"
        elif isinstance(build, dict):
            ctx, dockerfile = build.get("context"), str(build.get("dockerfile") or "Dockerfile")
            inline = str(build.get("dockerfile_inline") or "").strip()
        else:
            out.append(f"service {sname!r} 的 build 必须是字符串或映射")
            continue
        if not ctx:
            out.append(f"service {sname!r} 的 build 缺少 context")
            continue
        # context 相对 compose 文件所在目录解析成方案内相对路径
        rel = posixpath.normpath(posixpath.join(base_dir, str(ctx)))
        if rel == ".." or rel.startswith("../"):
            out.append(f"service {sname!r} 的 build context 越界方案目录: {ctx!r}")
            continue
        # dockerfile_inline:Dockerfile 内容直接写在 compose 里,包内无需实体文件
        # (compose 规范且与 dockerfile 互斥,Codex PR #192 P2)。
        if inline:
            continue
        df = posixpath.normpath(posixpath.join(rel, dockerfile))
        if df not in files:
            out.append(f"service {sname!r} 的 build 需要 {df}，但方案里没有")
    return out

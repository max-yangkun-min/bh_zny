"""上传 solution 完整校验器测试(validate_solution_files)。"""
import json

from blade_hub.solutions.validate import validate_solution_files


def _b(s: str) -> bytes:
    return s.encode()


_UI_JSON = _b(
    json.dumps(
        {
            "branding": {"name": "演示", "icon_text": "演"},
            "list": {"title": "项目"},
            "create": {"title": "新建", "sections": []},
        },
        ensure_ascii=False,
    )
)

GOOD = {
    "solution.yaml": _b(
        "id: demo\nname: 演示\nmanifest_version: 3\ntype: embedded\n"
        "layout_type: solution-app\nroles:\n  - default\n"
    ),
    "ui.json": _UI_JSON,
    "roles/default/role.yaml": _b("id: default\nname: 助手\nlocal_skills:\n  - hello\n"),
    "roles/default/AGENTS.md.j2": _b("你好 {{ workspace_dir }}"),
    "skills/builtin/hello/SKILL.md": _b("---\nname: 打招呼\ndescription: 示例\n---\n正文"),
}


def test_good_solution_passes():
    assert validate_solution_files(GOOD) == []


def test_type_is_required():
    sol = {
        "solution.yaml": _b("id: demo\nname: 演示\nmanifest_version: 3\nroles: []\n"),
    }
    errs = validate_solution_files(sol)
    assert any("缺少 type" in e for e in errs)


def test_type_must_be_embedded_or_custom():
    sol = {
        "solution.yaml": _b("id: demo\nname: 演示\ntype: whatever\nroles: []\n"),
    }
    errs = validate_solution_files(sol)
    assert any("type 非法" in e for e in errs)


def test_embedded_requires_ui_json():
    sol = dict(GOOD)
    sol.pop("ui.json")
    errs = validate_solution_files(sol)
    assert any("ui.json" in e for e in errs)


def test_embedded_ui_json_must_be_valid_json():
    sol = dict(GOOD)
    sol["ui.json"] = _b("{not valid json")
    errs = validate_solution_files(sol)
    assert any("ui.json" in e and "JSON" in e for e in errs)


def test_solution_app_ui_json_must_be_complete():
    sol = dict(GOOD)
    sol["ui.json"] = _b(json.dumps({"branding": {"name": "x", "icon_text": "x"}}))
    errs = validate_solution_files(sol)
    # 缺 list / create 两块
    assert any("ui.json" in e and "list" in e and "create" in e for e in errs)


def test_custom_does_not_need_ui_json():
    sol = {
        "solution.yaml": _b(
            "id: c\nname: c\nmanifest_version: 3\ntype: custom\nroles: []\n"
        ),
        "deploy/meta.yaml": _b("install_required: true\ncompose_file: docker-compose.yaml\n"),
        "deploy/docker-compose.yaml": _b("services: {}\n"),
    }
    errs = validate_solution_files(sol)
    assert not any("ui.json" in e for e in errs)
    assert errs == []


def test_missing_solution_yaml():
    errs = validate_solution_files({"README.md": _b("x")})
    assert errs and "solution.yaml" in errs[0]


def test_collects_all_problems_at_once():
    bad = {
        "solution.yaml": _b(
            "name: noid\nmanifest_version: 9\nlayout_type: weird\ntype: custom\n"
            "logo: .env\nroles:\n  - default\n  - missing\n"
        ),
        "roles/default/role.yaml": _b("id: default\nlocal_skills:\n  - nope\n"),
        "roles/default/AGENTS.md.j2": _b("{{ .bad"),
        "skills/builtin/hello/SKILL.md": _b("no frontmatter"),
        ".env": _b("x"),
    }
    errs = validate_solution_files(bad)
    joined = "\n".join(errs)
    # 一次性把多类问题都返回
    assert "id" in joined
    assert "manifest_version" in joined
    assert "layout_type" in joined
    assert "logo" in joined
    assert "missing" in joined  # 缺 role.yaml
    assert "nope" in joined  # local_skill 找不到
    assert "frontmatter" in joined
    assert "custom" in joined  # custom 缺 deploy
    assert len(errs) >= 7


def test_custom_needs_deploy():
    sol = {
        "solution.yaml": _b("id: c\nname: c\nmanifest_version: 3\ntype: custom\nroles: []\n"),
    }
    errs = validate_solution_files(sol)
    assert any("custom" in e and "deploy" in e for e in errs)


def _custom_with_build(dockerfile_present: bool, context: str = "../source_codes/frontend"):
    files = {
        "solution.yaml": _b("id: c\nname: c\nversion: \"0.1\"\nmanifest_version: 3\ntype: custom\n"),
        "deploy/meta.yaml": _b("install_required: true\ncompose_file: docker-compose.yaml\n"),
        "deploy/docker-compose.yaml": _b(
            "services:\n  app:\n    build:\n      context: " + context + "\n"
        ),
        "source_codes/frontend/package.json": _b("{}"),
    }
    if dockerfile_present:
        files["source_codes/frontend/Dockerfile"] = _b("FROM nginx")
    return files


def test_custom_build_ok_when_dockerfile_present():
    assert validate_solution_files(_custom_with_build(True)) == []


def test_custom_build_missing_dockerfile():
    errs = validate_solution_files(_custom_with_build(False))
    assert any("Dockerfile" in e and "app" in e for e in errs)


def test_custom_build_context_escape():
    errs = validate_solution_files(_custom_with_build(True, context="../../etc"))
    assert any("越界" in e for e in errs)


def test_custom_compose_file_escape_rejected():
    # compose_file 带 .. 逃出 deploy/ → 拒(否则包根任意 YAML 被当 compose 读,
    # 无 services 即静默通过,Codex PR #192 P2)。
    files = {
        "solution.yaml": _b("id: c\nname: c\nversion: \"0.1\"\nmanifest_version: 3\ntype: custom\n"),
        "deploy/meta.yaml": _b("install_required: true\ncompose_file: ../solution.yaml\n"),
    }
    errs = validate_solution_files(files)
    assert any("compose_file 越界" in e for e in errs)


def test_custom_build_dockerfile_inline_ok():
    # dockerfile_inline:Dockerfile 内容在 compose 里,包内无实体文件也合法。
    files = {
        "solution.yaml": _b("id: c\nname: c\nversion: \"0.1\"\nmanifest_version: 3\ntype: custom\n"),
        "deploy/meta.yaml": _b("install_required: true\ncompose_file: docker-compose.yaml\n"),
        "deploy/docker-compose.yaml": _b(
            "services:\n  app:\n    build:\n      context: .\n"
            "      dockerfile_inline: |\n        FROM nginx\n"
        ),
    }
    assert validate_solution_files(files) == []


def test_custom_build_compose_in_subdir():
    # compose_file 指到子目录时,build context 以 compose 所在目录为基准解析
    # (docker 惯例;不能写死 deploy/,Codex PR #192 P2)。
    files = {
        "solution.yaml": _b("id: c\nname: c\nversion: \"0.1\"\nmanifest_version: 3\ntype: custom\n"),
        "deploy/meta.yaml": _b("install_required: true\ncompose_file: prod/docker-compose.yaml\n"),
        "deploy/prod/docker-compose.yaml": _b("services:\n  app:\n    build: .\n"),
        "deploy/prod/Dockerfile": _b("FROM nginx"),
    }
    assert validate_solution_files(files) == []
    # 同样的包但 Dockerfile 缺失 → 报的是 deploy/prod/Dockerfile 而非 deploy/Dockerfile
    del files["deploy/prod/Dockerfile"]
    errs = validate_solution_files(files)
    assert any("deploy/prod/Dockerfile" in e for e in errs)

"""注册表(插件/工作流/Hook):准入门矩阵、DSL 编译、存储与路由曲线。

设计文档 docs/插件工作流Hook重写设计.md。表驱动:准入用例一行一个。
"""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from blade_hub.registry import archive
from blade_hub.registry.flow import FlowError, shell_command, validate_flow_dict
from blade_hub.registry.validate import HOOK, PLUGIN, ArtifactError, validate_artifact


def _j(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode()


def _flow(steps, **extra) -> dict:
    return {"version": 1, "steps": steps, **extra}


# ------------------------------------------------------------ 准入门 ----

PLUGIN_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
MCP_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"


def _manifest(**extra) -> bytes:
    return _j({"$schema": PLUGIN_SCHEMA, "name": "p1", **extra})


OK_PLUGIN = {"plugin.json": _manifest(), "skills/greet/SKILL.md": b"# greet"}
OK_HOOK = {"hook.json": _j({"name": "h1", "hooks": {"Stop": [{"hooks": [{"command": "true"}]}]}})}


@pytest.mark.parametrize(
    "kind,files,msg",
    [
        (PLUGIN, {}, "为空"),
        (PLUGIN, {"README.md": b"x"}, "缺少 plugin.json"),
        (PLUGIN, {"plugin.json": b"{"}, "JSON"),
        (PLUGIN, {"plugin.json": _j([])}, "顶层"),
        (PLUGIN, {"plugin.json": _j({"name": "Bad Name"})}, "name"),
        (PLUGIN, {"plugin.json": _manifest(description={})}, "字符串"),
        (PLUGIN, {"plugin.json": _manifest(keywords="x")}, "keywords"),
        (PLUGIN, {"plugin.json": _manifest(), "../x.md": b""}, "非法路径"),
        (PLUGIN, {"plugin.json": _manifest(), ".env": b"k=v"}, "非法路径"),
        (PLUGIN, {"plugin.json": _manifest(), "secrets.env": b"k=v"}, "不允许的文件"),
        (PLUGIN, {"plugin.json": _manifest(), "bin/tool": b"\0"}, "不允许的文件"),
        (PLUGIN, {"plugin.json": _manifest(), "x.md": b"a" * (3 * 1024 * 1024 + 1)}, "单文件上限"),
        # Agent Plugins 1.0.0:BH 放行而 ba 装不上的包,用户只会看到"装不上却查不出原因"
        (PLUGIN, {"plugin.json": _j({"name": "p1"})}, "\$schema"),
        (PLUGIN, {"plugin.json": _j({"$schema": PLUGIN_SCHEMA, "name": "bad_name"})}, "Agent Plugins"),
        # 下划线在通用 NAME_RE 里合法,但官方 name 字符集不收——放行就是 ba 装不上
        (PLUGIN, {"plugin.json": _j({"$schema": PLUGIN_SCHEMA, "name": "under_score"})}, "Agent Plugins"),
        (PLUGIN, {**OK_PLUGIN, "mcp.json": _j({"mcpServers": {"t": {"command": "uvx"}}})}, "mcp.json"),
        (PLUGIN, {**OK_PLUGIN, "mcp.json": _j({"$schema": MCP_SCHEMA, "mcpServers": {"t": {"command": "uvx"}}})}, "mcp.json"),
        (PLUGIN, {**OK_PLUGIN, "mcp.json": b"{"}, "mcp.json"),
        (HOOK, {"hook.json": _j({"name": "h1"})}, "hooks"),
        (HOOK, {"hook.json": _j({"name": "h1", "hooks": {"Nope": []}})}, "未知事件"),
        (HOOK, {"hook.json": _j({"name": "h1", "hooks": {"Stop": []}})}, "非空"),
        (HOOK, {"hook.json": _j({"name": "h1", "hooks": {"Stop": [{"hooks": [{"command": ""}]}]}})}, "command"),
        (HOOK, {"hook.json": _j({"name": "h1", "hooks": {"Stop": [{"hooks": [{"command": "x", "timeout": {}}]}]}})}, "timeout"),
        (HOOK, {"hook.json": _j({"name": "h1", "hooks": {"Stop": [{"hooks": [{"command": "x", "timeout": 999}]}]}})}, "timeout"),
        (HOOK, {"hook.json": _j({"name": "h1", "hooks": {"Stop": [{"hooks": [{"type": "python", "command": "x"}]}]}})}, "type=command"),
    ],
)
def test_validate_rejects(kind, files, msg):
    with pytest.raises(ArtifactError, match=msg):
        validate_artifact(kind, files)


def test_validate_accepts_and_extracts_extras():
    assert validate_artifact(PLUGIN, OK_PLUGIN).extras == {
        "skills": ["greet"], "has_mcp": False, "mcp_servers": [], "has_config": False, "has_app": False,
    }
    assert validate_artifact(PLUGIN, {**OK_PLUGIN, "skills/x/docs/SKILL.md": b""}).extras["skills"] == ["greet"]
    hook = validate_artifact(HOOK, OK_HOOK)
    assert hook.extras["events"] == ["Stop"] and hook.extras["can_deny"] is False
    assert hook.extras["rules"]["Stop"][0]["commands"][0]["timeout"] == 60
    assert validate_artifact(PLUGIN, {"plugin.json": _manifest()}).display_name == "p1"
    with pytest.raises(ArtifactError, match="一致"):
        validate_artifact(PLUGIN, OK_PLUGIN, name="other")


def test_plugin_carries_full_agent_plugins_package():
    """1.0.0 包的完整形态:扩展命名空间目录、MCP Apps 界面资源、命名空间里的显示名。"""
    files = {
        "plugin.json": _manifest(
            version="1.0.0",
            extensions={"cn.com.bladeai.agent": {"display_name": "业务数据"}, "com.example.other": {"x": 1}},
        ),
        "mcp.json": _j({"$schema": MCP_SCHEMA, "mcpServers": {"data": {"type": "stdio", "command": "python3", "args": ["${PLUGIN_ROOT}/server.py"]}}}),
        "server.py": b"print(1)",
        "app.html": b"<html></html>",
        "cn.com.bladeai.agent/config.schema.json": _j({"type": "object"}),
        "com.example.other/thing.json": _j({}),
        "skills/query/SKILL.md": b"# query",
    }
    manifest = validate_artifact(PLUGIN, files, name="p1")
    # 显示名在 extensions 命名空间里,不在顶层——顶层写 display_name 反而是非法字段
    assert manifest.display_name == "业务数据"
    assert manifest.extras == {
        "skills": ["query"], "has_mcp": True, "mcp_servers": ["data"], "has_config": True, "has_app": True,
    }


def test_plugin_app_badge_ignores_plain_docs_html():
    """docs/ 里的说明文档也是 .html,不能拿它在详情页承诺"带交互卡片"。"""
    assert validate_artifact(PLUGIN, {**OK_PLUGIN, "docs/readme.html": b"<html>"}).extras["has_app"] is False
    assert validate_artifact(PLUGIN, {**OK_PLUGIN, "ui/app.html": b"<html>"}).extras["has_app"] is True


def test_plugin_allows_author_organized_code_dirs():
    """插件作者可以自组织代码目录（server/、lib/、py/…），不用把 .py 全平铺在包根。"""
    for path in (
        "server/mcp_server.py",
        "server/client.py",
        "server/run.sh",
        "lib/util.py",
        "py/entry.py",
        "server/pkg/mod.py",
        "cn.com.bladeai.agent/config.schema.json",
    ):
        body = b"x = 1" if path.endswith(".py") else b"x"
        validate_artifact(PLUGIN, {**OK_PLUGIN, path: body})


@pytest.mark.parametrize(
    "path,fragment",
    [
        # 目录名放行 ≠ 文件类型放行：后缀白名单仍然是内容门槛
        ("secrets/token.exe", "不允许的文件"),
        ("lib/native.so", "不允许的文件"),
        # 只会增重的目录不放进包里
        ("node_modules/pkg.json", "不允许的文件"),
        ("dist/plugin.json", "不允许的文件"),
        # 目录名本身要合规（不以 . 或 _ 开头、不含空格）
        ("__pycache__/x.json", "非法路径"),
        (".venv/pyvenv.json", "非法路径"),
        ("a b/x.md", "非法路径"),
    ],
)
def test_plugin_free_dirs_still_enforce_rules(path, fragment):
    with pytest.raises(ArtifactError, match=fragment):
        validate_artifact(PLUGIN, {**OK_PLUGIN, path: b"x"})


def test_hook_dirs_stay_locked():
    """放宽只针对插件包：hook 仍然只认自己的目录白名单。"""
    with pytest.raises(ArtifactError, match="不允许的文件"):
        validate_artifact(HOOK, {**OK_HOOK, "server/main.py": b"x"})


# ------------------------------------------------------------ DSL ----


@pytest.mark.parametrize(
    "bad,msg",
    [
        ({"version": "1", "steps": [{"id": "a", "type": "agent", "prompt": "x"}]}, "version"),
        ({"version": True, "steps": [{"id": "a", "type": "agent", "prompt": "x"}]}, "version"),
        (_flow([]), "非空"),
        (_flow([{"id": "A-b", "type": "agent", "prompt": "x"}]), "非法"),
        (_flow([{"id": "a", "type": "agent", "prompt": "x"}, {"id": "a", "type": "agent", "prompt": "x"}]), "重复"),
        (_flow([{"id": "a", "type": "magic"}]), "未知"),
        (_flow([{"id": "a", "type": "agent", "prompt": ""}]), "不能为空"),
        (_flow([{"id": "a", "type": "agent", "prompt": "{{zzz}}"}]), "尚不可用"),
        (_flow([{"id": "a", "type": "agent", "prompt": "{{b}}"}, {"id": "b", "type": "agent", "prompt": "x"}]), "尚不可用"),
        (_flow([{"id": "a", "type": "command", "command": "echo {{Bad}}"}]), "不是合法"),
        (_flow([{"id": "p", "type": "parallel", "branches": [[{"id": "x", "type": "agent", "prompt": "x"}]]}]), "分支"),
        (_flow([{"id": "p", "type": "parallel", "branches": [
            [{"id": "q", "type": "parallel", "branches": [[], []]}], [{"id": "y", "type": "agent", "prompt": "x"}]]}]), "嵌套"),
        (_flow([{"id": "c", "type": "choice", "then": [{"id": "t", "type": "agent", "prompt": "x"}]}]), "二选一"),
        (_flow([{"id": "c", "type": "choice", "prompt": "p", "command": "x", "then": [{"id": "t", "type": "agent", "prompt": "x"}]}]), "二选一"),
        (_flow([{"id": "c", "type": "choice", "command": "x", "then": []}]), "then"),
        (_flow([{"id": "c", "type": "choice", "command": "x", "else_stop": "false",
                 "then": [{"id": "t", "type": "agent", "prompt": "x"}]}]), "布尔"),
        (_flow([{"id": "c", "type": "choice", "command": "x", "else_stop": True,
                 "then": [{"id": "t", "type": "agent", "prompt": "x"}], "else": [{"id": "e", "type": "agent", "prompt": "x"}]}]), "同时"),
        # choice 分支内步骤对外不可见
        (_flow([{"id": "c", "type": "choice", "command": "x", "then": [{"id": "t", "type": "agent", "prompt": "x"}]},
                {"id": "z", "type": "agent", "prompt": "{{t}}"}]), "尚不可用"),
        (_flow([{"id": "a", "type": "agent", "prompt": "x"}], result="{{nope}}"), "尚不可用"),
        # end 节点:并行分支里 return 退不出全流程,禁;end 之后的步骤永不可达,禁
        (_flow([{"id": "p", "type": "parallel", "branches": [
            [{"id": "x", "type": "end"}], [{"id": "y", "type": "agent", "prompt": "x"}]]}]), "并行分支"),
        (_flow([{"id": "e", "type": "end"}, {"id": "a", "type": "agent", "prompt": "x"}]), "后面不能再有步骤"),
    ],
)
def test_flow_rejects(bad, msg):
    with pytest.raises(FlowError, match=msg):
        validate_flow_dict((bad))


def test_flow_reference_reachability():
    validate_flow_dict((_flow([
        {"id": "a", "type": "command", "command": "date"},
        {"id": "p", "type": "parallel", "branches": [
            [{"id": "x", "type": "agent", "prompt": "{{a}}"}],
            [{"id": "y", "type": "agent", "prompt": "{{a}}"}],
        ]},
        {"id": "z", "type": "agent", "prompt": "{{x}} {{y}} {{p}}"},  # parallel 完成后分支步骤可引
        {"id": "c", "type": "choice", "prompt": "{{z}} 靠谱吗",
         "then": [{"id": "t", "type": "command", "command": "echo \"{{z}}\""}],
         "else_stop": True, "else_output": "停:{{z}}"},
    ], result="{{c}}")))


def test_flow_end_step_is_valid():
    # 条件否分支「跑完步骤再结束」:else=[介绍作者, end]——end 之前 DSL 表达不了
    validate_flow_dict((_flow([
        {"id": "s1", "type": "agent", "prompt": "出一句名言"},
        {"id": "c", "type": "choice", "command": "test $(printf '%s' \"{{s1}}\" | wc -m) -gt 15",
         "then": [{"id": "t", "type": "command", "command": "true"}],
         "else": [{"id": "who", "type": "agent", "prompt": "{{s1}} 是谁说的?"},
                  {"id": "e", "type": "end", "output": "作者:{{who}}"}]},
        {"id": "s6", "type": "agent", "prompt": "根据{{s1}}写诗"},
    ])))
    # 无 output 的 end、顶层末尾 end、分支首步就是 end 都合法
    validate_flow_dict(_flow([{"id": "a", "type": "agent", "prompt": "x"}, {"id": "e", "type": "end"}]))
    validate_flow_dict(_flow([
        {"id": "a", "type": "agent", "prompt": "x"},
        {"id": "c", "type": "choice", "command": "test -f x",
         "then": [{"id": "t", "type": "command", "command": "true"}],
         "else": [{"id": "e3", "type": "end"}]},
    ]))


@pytest.mark.parametrize(
    "inputs,msg",
    [
        ("no", "数组"),
        ([{"name": "Bad-Name"}], "参数名非法"),
        ([{"name": "topic"}, {"name": "topic"}], "重复"),
        ([{"name": "a"}], "重名"),  # 与步骤 id 撞
        ([{"name": "topic", "required": "yes"}], "布尔"),
    ],
)
def test_flow_inputs_rejects(inputs, msg):
    with pytest.raises(FlowError, match=msg):
        validate_flow_dict(({**_flow([{"id": "a", "type": "agent", "prompt": "x"}]), "inputs": inputs}))


def test_flow_inputs_are_referable():
    flow = validate_flow_dict(({**_flow([
        {"id": "s1", "type": "agent", "prompt": "以{{topic}}为题写诗,风格{{style}}"},
    ], result="{{s1}}"), "inputs": [
        {"name": "topic", "description": "诗的主题", "required": True},
        {"name": "style", "default": "现代"},
    ]}))
    assert [i["name"] for i in flow["inputs"]] == ["topic", "style"]


def test_shell_command_env_substitution():
    text, ids = shell_command("test $(printf '%s' \"{{joke}}\" | wc -c) -gt 20 && echo {{now}} '{{joke}}'")
    assert text == "test $(printf '%s' \"${BLADE_STEP_joke}\" | wc -c) -gt 20 && echo \"${BLADE_STEP_now}\" ''\"${BLADE_STEP_joke}\"''"
    assert ids == ["joke", "now"]


@pytest.mark.parametrize(
    "template,expected",
    [
        ("echo {{x}}", 'echo "${BLADE_STEP_x}"'),
        ('echo "hello {{x}}"', 'echo "hello ${BLADE_STEP_x}"'),
        ("echo 'hello {{x}}'", "echo 'hello '\"${BLADE_STEP_x}\"''"),
        ("foo{{x}}bar", 'foo"${BLADE_STEP_x}"bar'),
        ('printf "%s" "{{x}}" | grep -q "{{y}}"', 'printf "%s" "${BLADE_STEP_x}" | grep -q "${BLADE_STEP_y}"'),
        ("echo \\\"{{x}}", 'echo \\\""${BLADE_STEP_x}"'),
        ('echo "$(echo {{x}})"', 'echo "$(echo "${BLADE_STEP_x}")"'),
        ('echo "$(echo \'{{x}}\')"', 'echo "$(echo \'\'"${BLADE_STEP_x}"\'\')"'),
        ("echo `printf '%s' {{x}}`", "echo `printf '%s' \"${BLADE_STEP_x}\"`"),
        ('x="$(date) {{x}}"; echo "$x"', 'x="$(date) ${BLADE_STEP_x}"; echo "$x"'),
    ],
)
def test_shell_command_quote_contexts(template, expected):
    import subprocess
    text, _ = shell_command(template)
    assert text == expected
    assert subprocess.run(["/bin/sh", "-n", "-c", text]).returncode == 0  # 语法合法


@pytest.mark.parametrize("template", ["echo {{x}}", 'echo "hello {{x}}"', "echo 'hello {{x}}'", "echo foo{{x}}bar",
                                      'echo "$(echo {{x}})"', 'echo "$(echo \'{{x}}\')"'])
def test_shell_command_preserves_value_verbatim(template):
    import subprocess
    env = {"BLADE_STEP_x": "a  b $(echo PWNED) `id` ; rm"}
    text, _ = shell_command(template)
    out = subprocess.run(["/bin/sh", "-c", text], env=env, capture_output=True, text=True).stdout.rstrip("\n")
    assert "a  b $(echo PWNED) `id` ; rm" in out and "PWNED\n" not in out


@pytest.mark.parametrize("template", ['echo "{{x}}', "echo '{{x}}", "echo $(echo {{x}}"])
def test_shell_command_rejects_unbalanced(template):
    with pytest.raises(FlowError, match="未闭合"):
        shell_command(template)
    with pytest.raises(FlowError, match="未闭合"):
        validate_flow_dict((_flow([{"id": "x", "type": "command", "command": "date"}, {"id": "y", "type": "command", "command": template}])))


def test_env_substitution_neutralizes_injection():
    """步骤输出里的 $(…) 经 env 传值后是字面量,不会被 shell 执行。"""
    import subprocess
    env = {"BLADE_STEP_x": "$(echo PWNED); `id`"}
    text, _ = shell_command("printf '%s' \"{{x}}\"")
    out = subprocess.run(["/bin/sh", "-c", text], env=env, capture_output=True, text=True).stdout
    assert out == "$(echo PWNED); `id`"


# ------------------------------------------------------------ zip ----


def _zip(files: dict[str, bytes], root: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for p, d in files.items():
            zf.writestr(root + p, d)
    return buf.getvalue()


def test_unpack_strips_common_root_and_rejects_bad_paths():
    assert archive.unpack(_zip(OK_PLUGIN, root="pkg-1.0/")) == OK_PLUGIN
    assert archive.unpack(_zip({**OK_PLUGIN, "__MACOSX/x": b"", ".DS_Store": b""})) == OK_PLUGIN
    with pytest.raises(ArtifactError, match="非法路径"):
        archive.unpack(_zip({"../evil.md": b""}))
    with pytest.raises(ArtifactError, match="不是合法 zip"):
        archive.unpack(b"nope")
    with pytest.raises(ArtifactError, match="重复路径"):
        archive.unpack(_zip({"a/../x.md": b"1", "x.md": b"2"}))
    with pytest.raises(ArtifactError, match="非法路径"):
        archive.unpack(_zip({"x.md": b"1"}, root="../"))


def test_unpack_corrupt_entry_is_422_not_500():
    raw = bytearray(_zip({"plugin.json": b'{"name": "p1", "description": "0123456789"}'}))
    idx = raw.find(b"0123456789")
    raw[idx : idx + 4] = b"XXXX"  # 数据被改、CRC 不再匹配
    with pytest.raises(ArtifactError, match="损坏"):
        archive.unpack(bytes(raw))


def test_validate_rejects_file_dir_prefix_conflict_and_case_dupes():
    with pytest.raises(ArtifactError, match="既是文件又是目录"):
        validate_artifact(PLUGIN, {"plugin.json": _j({"name": "p1"}), "docs/x.md": b"", "docs/x.md/y.md": b""})
    # 隔层冲突:x.md 是 x.md/a/y.md 的祖先而非直接父目录,只看直接父会漏掉 → 落盘 500
    with pytest.raises(ArtifactError, match="既是文件又是目录"):
        validate_artifact(PLUGIN, {"plugin.json": _j({"name": "p1"}), "docs/x.md": b"", "docs/x.md/a/y.md": b""})
    with pytest.raises(ArtifactError, match="大小写重复"):
        validate_artifact(PLUGIN, {"plugin.json": _j({"name": "p1"}), "a.md": b"", "A.md": b""})
    with pytest.raises(ArtifactError, match="非法路径"):
        validate_artifact(PLUGIN, {"plugin.json": _j({"name": "p1"}), "a\nb.md": b""})


def test_swap_keep_old_and_restore_roundtrip(tmp_path, monkeypatch):
    # publish 先换目录后提交:提交失败必须能把旧目录完整换回,不能丢新旧两头
    from blade_hub.config import settings
    from blade_hub.registry import storage

    monkeypatch.setattr(settings, "registry_data_dir", str(tmp_path))
    target = storage.package_dir("alice", HOOK, "f1")
    target.mkdir(parents=True)
    (target / "flow.json").write_text("old")
    tmp = target.parent / ".f1.stage.tmp"
    tmp.mkdir()
    (tmp / "flow.json").write_text("new")

    old = storage._swap_in_keep_old(tmp, "alice", HOOK, "f1")
    assert old is not None and (target / "flow.json").read_text() == "new"
    assert (old / "flow.json").read_text() == "old"  # 旧目录保留待命

    storage._restore_old(old, "alice", HOOK, "f1")
    assert (target / "flow.json").read_text() == "old"  # 提交失败:旧版完整回位
    assert not old.exists()

    # 首次发布(无旧目录)提交失败:目录清空,不留半成品
    tmp2 = target.parent / ".f2.stage.tmp"
    tmp2.mkdir()
    (tmp2 / "flow.json").write_text("v1")
    old2 = storage._swap_in_keep_old(tmp2, "alice", HOOK, "f2")
    assert old2 is None
    storage._restore_old(old2, "alice", HOOK, "f2")
    assert not storage.package_dir("alice", HOOK, "f2").exists()


@pytest.mark.asyncio
async def test_reconcile_restores_old_package_after_precommit_crash(tmp_path, monkeypatch):
    # "换目录后、提交前"崩溃:磁盘=新内容/DB=旧 digest,启动对账必须用 .old 换回旧版
    from types import SimpleNamespace

    from blade_hub.config import settings
    from blade_hub.registry import storage

    monkeypatch.setattr(settings, "registry_data_dir", str(tmp_path))
    target = storage.package_dir("alice", HOOK, "f1")
    target.mkdir(parents=True)
    (target / "flow.json").write_text("new-uncommitted")
    old = target.parent / ".f1.deadbeef.old"
    old.mkdir()
    (old / "flow.json").write_text("committed")
    committed_digest = storage.digest({"flow.json": b"committed"})

    row = SimpleNamespace(owner="alice", kind="hooks", name="f1", digest=committed_digest)

    class FakeResult:
        def all(self):
            return [row]

    class FakeSession:
        async def exec(self, *_a, **_k):
            return FakeResult()

    fixed = await storage.reconcile_packages(FakeSession(), {"hooks": HOOK})
    assert fixed == 1
    assert (target / "flow.json").read_text() == "committed"  # 旧版回位
    assert not old.exists()

    # 状态一致时:多余 .old 被清掉,内容不动
    stale = target.parent / ".f1.cafebabe.old"
    stale.mkdir()
    (stale / "flow.json").write_text("ancient")
    assert await storage.reconcile_packages(FakeSession(), {"hooks": HOOK}) == 0
    assert (target / "flow.json").read_text() == "committed" and not stale.exists()


def test_republish_same_bytes_repairs_corrupted_package(client):
    # digest 命中不能只看目录存在:磁盘被破坏(对账无旧版可恢复)后,重发已知好的
    # 同样字节必须真正落盘修复,而不是静默跳过
    import pathlib

    from blade_hub.config import settings

    c, alice, _ = client
    files = {"hook.json": OK_HOOK["hook.json"].decode()}
    assert c.post("/api/hooks/create?name=h1", json={"files": files}, headers=alice).status_code == 200
    # 破坏磁盘内容(模拟"换目录后、提交前崩溃"且 .old 丢失的终态)
    root = pathlib.Path(settings.registry_data_dir)
    pkg = next(root.glob("*/hooks/h1"))
    (pkg / "hook.json").write_text('{"corrupted": true}')
    # 同样字节重发:digest 与 DB 一致,但磁盘不一致 → 必须重新落盘
    assert c.post("/api/hooks/create?name=h1", json={"files": files, "overwrite": True}, headers=alice).status_code == 200
    assert json.loads((pkg / "hook.json").read_text())["name"] == "h1"


@pytest.mark.asyncio
async def test_resource_locks_evict_when_idle():
    # 锁表按 (owner,kind,name) 无限增长会被"唯一名字反复提交"打爆堆:无人持有即回收
    from blade_hub.registry import storage

    before = len(storage._locks)
    async with storage._lock("evict-user", HOOK, "evict-name"):
        assert len(storage._locks) == before + 1
    assert len(storage._locks) == before and ("evict-user", "hooks", "evict-name") not in storage._locks


# ------------------------------------------------------------ 路由 ----


@pytest.fixture
def client(tmp_path, monkeypatch):
    from blade_hub import database as db
    from blade_hub.config import settings

    monkeypatch.setattr(settings, "registry_data_dir", str(tmp_path / "registry"))
    monkeypatch.setattr(settings, "database_url", "")
    monkeypatch.setattr(settings, "resources_db_path", str(tmp_path / "resources.db"))
    monkeypatch.setattr(settings, "auth_db_path", str(tmp_path / "auth.db"))
    monkeypatch.setattr(type(settings), "auth_enabled", lambda self: True)
    from blade_hub.main import app
    from tests.auth_helpers import install_mock_auth
    from blade_hub.auth.db import get_user_db

    _, header_for = install_mock_auth(monkeypatch)
    with TestClient(app) as c:  # lifespan:建库 + seed builtin
        udb = get_user_db()
        alice = udb.ensure_casdoor_user("sub-alice", "alice", None)
        bob = udb.ensure_casdoor_user("sub-bob", "bob", None)
        yield c, header_for(alice), header_for(bob)
    db.configure_database()


def test_builtin_visible_readonly_and_installable(client):
    c, alice, _ = client
    body = c.get("/api/plugins", headers=alice).json()
    assert "plugin-demo" in [r["name"] for r in body["builtin"]] and body["mine"] == []
    assert c.delete("/api/plugins/plugin-demo", headers=alice).status_code == 403
    assert c.post("/api/plugins/plugin-demo/install", headers=alice).status_code == 204
    assert c.get("/api/plugins/plugin-demo", headers=alice).json()["installed"] is True
    installed = c.get("/api/registry/installed", headers=alice).json()
    assert [r["name"] for r in installed["plugins"]] == ["plugin-demo"]
    assert c.delete("/api/plugins/plugin-demo/install", headers=alice).status_code == 204
    assert c.get("/api/registry/installed", headers=alice).json()["plugins"] == []


def test_v2_workflows_are_retired(client):
    """v2 独立工作流已并入 skill 的 flows/:路由下线,installed 不再带 workflows 键。"""
    c, alice, _ = client
    assert c.get("/api/workflows", headers=alice).status_code == 404
    assert "workflows" not in c.get("/api/registry/installed", headers=alice).json()


@pytest.mark.asyncio
async def test_purge_retired_kind_removes_rows_installs_and_dirs(tmp_path, monkeypatch):
    from blade_hub import database as db
    from blade_hub.config import settings
    from blade_hub.registry import storage
    from blade_hub.registry.models import RegistryInstall, RegistryResource
    from sqlmodel import select

    monkeypatch.setattr(settings, "registry_data_dir", str(tmp_path / "registry"))
    db.configure_database(tmp_path / "purge.db")
    try:
        await db.init_db()
        async with db.async_session_factory() as session:
            wf = RegistryResource(owner="alice", kind="workflows", name="aaa")
            keep = RegistryResource(owner="alice", kind="hooks", name="h1")
            session.add_all([wf, keep])
            await session.commit()
            session.add(RegistryInstall(user_id="alice", resource_id=wf.id))
            await session.commit()
            (tmp_path / "registry" / "alice" / "workflows" / "aaa").mkdir(parents=True)
            (tmp_path / "registry" / "builtin" / "workflows" / "demo-flow").mkdir(parents=True)
            (tmp_path / "registry" / "alice" / "hooks" / "h1").mkdir(parents=True)

            # 清理没跑成时(seed 抛错被吞),残留的安装记录不能让 /installed 500
            from blade_hub.registry.router import installed
            assert "workflows" not in await installed(user="alice", session=session)

            assert await storage.purge_retired_kind(session, "workflows") == 1
            rows = (await session.exec(select(RegistryResource))).all()
            assert [(r.kind, r.name) for r in rows] == [("hooks", "h1")]
            assert (await session.exec(select(RegistryInstall))).all() == []
            assert not (tmp_path / "registry" / "alice" / "workflows").exists()
            assert not (tmp_path / "registry" / "builtin" / "workflows").exists()
            assert (tmp_path / "registry" / "alice" / "hooks" / "h1").is_dir()
            # 幂等:再跑一遍什么也不做
            assert await storage.purge_retired_kind(session, "workflows") == 0
    finally:
        db.configure_database()


def test_personal_crud_isolated_per_user(client):
    c, alice, bob = client
    files = {"hook.json": OK_HOOK["hook.json"].decode()}
    r = c.post("/api/hooks/create?name=h1", json={"files": files}, headers=alice)
    assert r.status_code == 200 and r.json()["extras"]["events"] == ["Stop"]
    assert c.post("/api/hooks/create?name=h1", json={"files": files}, headers=alice).status_code == 409
    assert c.post("/api/hooks/create?name=h1", json={"files": files, "overwrite": True}, headers=alice).status_code == 200
    assert c.post("/api/hooks/create?name=h2", json={"files": files}, headers=alice).status_code == 422  # name 不一致
    assert c.post("/api/hooks/create?name=upload", json={"files": files}, headers=alice).status_code == 422
    assert c.post("/api/hooks/create?name=new", json={"files": files}, headers=alice).status_code == 422  # 前端建造器路由段

    detail = c.get("/api/hooks/h1", headers=alice).json()
    assert detail["editable"] is True
    # 完整规则集只在详情给;列表逐条返回时 200 个 3MiB 规则能吃干 worker
    assert "rules" in detail["extras"]
    listed = next(r for r in c.get("/api/hooks", headers=alice).json()["mine"] if r["name"] == "h1")
    assert "rules" not in listed["extras"] and listed["extras"]["events"] == ["Stop"]
    assert c.get("/api/hooks/h1", headers=bob).status_code == 404
    assert c.get("/api/hooks", headers=bob).json()["mine"] == []

    # 编辑:整包重准入,坏内容不落盘
    bad = c.put("/api/hooks/h1/files/hook.json", json={"content": "{"}, headers=alice)
    assert bad.status_code == 422
    assert json.loads(c.get("/api/hooks/h1/files/hook.json", headers=alice).json()["content"])["name"] == "h1"

    assert c.post("/api/hooks/h1/install", headers=alice).status_code == 204
    assert c.delete("/api/hooks/h1", headers=alice).status_code == 204
    assert c.get("/api/hooks/h1", headers=alice).status_code == 404
    assert c.get("/api/registry/installed", headers=alice).json()["hooks"] == []


def test_zip_upload_and_plugin_skills(client):
    c, alice, _ = client
    r = c.post("/api/plugins/upload?name=p1", files={"file": ("p.zip", _zip(OK_PLUGIN), "application/zip")}, headers=alice)
    assert r.status_code == 200 and r.json()["extras"]["skills"] == ["greet"]
    assert c.post("/api/plugins/p1/install", headers=alice).status_code == 204
    assert c.post("/api/plugins/plugin-demo/install", headers=alice).status_code == 204
    skills = c.get("/api/registry/installed/skills", headers=alice).json()["skills"]
    assert {"plugin": "p1", "name": "greet"} in skills and {"plugin": "plugin-demo", "name": "demo-greet"} in skills
    # 个人资源不得与 builtin 同名——安装/下载/installed 永远指向同一资源
    r = c.post("/api/plugins/upload?name=plugin-demo",
               files={"file": ("p.zip", _zip({"plugin.json": _j({"$schema": PLUGIN_SCHEMA, "name": "plugin-demo"})}), "application/zip")}, headers=alice)
    assert r.status_code == 409 and "内置" in r.json()["detail"]
    assert c.post("/api/plugins/create?name=installed", json={"files": {"plugin.json": json.dumps({"$schema": PLUGIN_SCHEMA, "name": "installed"})}}, headers=alice).status_code == 422


def test_unchanged_republish_keeps_updated_at(client):
    """seed 每次启动 overwrite;内容不变不能 bump updated_at,否则 ba 每次重启全量重装。"""
    c, alice, _ = client
    files = {"hook.json": OK_HOOK["hook.json"].decode()}
    first = c.post("/api/hooks/create?name=h1", json={"files": files}, headers=alice).json()
    again = c.post("/api/hooks/create?name=h1", json={"files": files, "overwrite": True}, headers=alice).json()
    assert again["updated_at"] == first["updated_at"] and again["digest"] == first["digest"]
    changed = c.put("/api/hooks/h1/files/hook.json", json={"content": json.dumps({"name": "h1", "description": "v2", "hooks": {"Stop": [{"hooks": [{"command": "true"}]}]}})}, headers=alice).json()
    assert changed["digest"] != first["digest"] and changed["updated_at"] >= first["updated_at"]
    builtin = c.get("/api/plugins/plugin-demo", headers=alice).json()
    assert builtin["digest"]


def test_read_file_cannot_escape_package(client):
    c, alice, _ = client
    for path in ["/etc/passwd", "%2Fetc%2Fpasswd", "..%2F..%2F..%2Fetc%2Fpasswd", "skills/../../../etc/passwd"]:
        r = c.get(f"/api/plugins/plugin-demo/files/{path}", headers=alice)
        assert r.status_code in (404, 422), path
    assert c.get("/api/plugins/plugin-demo/files/plugin.json", headers=alice).status_code == 200


def test_create_rejects_oversized_and_bad_unicode(client):
    c, alice, _ = client
    big = "x" * (3 * 1024 * 1024 + 10)
    r = c.post("/api/hooks/create?name=h9", json={"files": {"hook.json": big}}, headers=alice)
    assert r.status_code == 422
    r = c.post("/api/hooks/create?name=h9", headers={**alice, "Content-Length": str(500 * 1024 * 1024)},
               content=b"{}")
    assert r.status_code == 413
    r = c.post("/api/hooks/create?name=h9", headers={**alice, "Content-Type": "application/json"},
               content='{"files": {"hook.json": "\\ud800"}}'.encode())
    assert r.status_code == 422  # 孤代理:JSON 解析或编码阶段拒绝,不得 500


def test_write_file_bounds_body_like_create(client):
    # PUT 单文件更新也要边收边限流:不能让 FastAPI 先整段缓冲超大请求体
    c, alice, _ = client
    files = {"hook.json": OK_HOOK["hook.json"].decode()}
    assert c.post("/api/hooks/create?name=h1", json={"files": files}, headers=alice).status_code == 200
    r = c.put("/api/hooks/h1/files/hook.json",
              headers={**alice, "Content-Length": str(500 * 1024 * 1024)}, content=b"{}")
    assert r.status_code == 413
    r = c.put("/api/hooks/h1/files/hook.json",
              headers={**alice, "Content-Type": "application/json"}, content=b"not json")
    assert r.status_code == 422


def test_requires_login_when_auth_enabled(client):
    c, *_ = client
    assert c.get("/api/hooks").status_code == 401


def test_builtin_management_matches_role_on_list_and_detail(client, monkeypatch):
    from types import SimpleNamespace
    from blade_hub.auth.deps import caller_is_superadmin
    from blade_hub.registry import router

    c, alice, bob = client
    upload = c.post("/api/plugins/upload?name=p1", headers=alice,
                    files={"file": ("p.zip", _zip(OK_PLUGIN), "application/zip")})
    assert upload.status_code == 200
    url = "/api/plugins/p1"
    for headers in [alice, bob]:
        data = c.get("/api/plugins", headers=headers).json()
        assert data["can_manage_builtin"] is False and "others" not in data
        assert c.post(url + "/builtin", headers=headers).status_code == 403
    assert c.get(url, headers=alice).json()["can_manage_builtin"] is False
    assert c.get(url, headers=bob).status_code == 404
    assert "can_manage_builtin" not in c.get("/api/hooks", headers=bob).json()

    def has_role(roles):
        claims = SimpleNamespace(roles=roles, is_admin=True, preferred_username="superadmin")
        return caller_is_superadmin(SimpleNamespace(state=SimpleNamespace(blade_auth_claims=claims)))

    assert not has_role(["admin"])
    assert not has_role([])
    assert has_role([" SuperAdmin "])
    with monkeypatch.context() as m:
        m.setattr(router, "caller_is_superadmin", lambda request: has_role(["superadmin"]))
        admin = c.get("/api/plugins", headers=bob).json()
        assert admin["can_manage_builtin"] is True
        assert "p1" in [p["name"] for p in admin["others"]]
        assert c.get(url, headers=bob).json()["can_manage_builtin"] is True
        promoted = c.post(url + "/builtin", headers=bob)
        assert promoted.status_code == 200 and promoted.json()["builtin"] is True

    for headers in [alice, bob]:
        row = c.get(url, headers=headers).json()
        assert row["builtin"] and row["installed"] and not row["can_manage_builtin"]
        assert c.delete(url + "/builtin", headers=headers).status_code == 403

    with monkeypatch.context() as m:
        m.setattr(router, "caller_is_superadmin", lambda request: has_role(["superadmin"]))
        cleared = c.delete(url + "/builtin", headers=bob)
        assert cleared.status_code == 200 and cleared.json()["builtin"] is False
    assert c.get(url, headers=alice).json()["editable"] is True
    assert c.get(url, headers=bob).status_code == 404
    assert all(p["name"] != "p1" for p in c.get("/api/registry/installed", headers=bob).json()["plugins"])

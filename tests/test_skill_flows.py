"""skill 目录里的固定流程 flows/*.yaml：校验、has_flow、写入路径拦截（设计 §3 / §7）。"""

from __future__ import annotations

import base64
import io
import zipfile
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from blade_hub import skill_flows
from blade_hub.config import settings
from blade_hub.gitea import service as gitea_service
from blade_hub.gitea.access import SkillsAccess
from blade_hub.gitea.models import GiteaContent, GiteaRepo, GiteaUser
from blade_hub.registry.flow import FlowError
from blade_hub.routers import skills

GOOD = """\
version: 1
inputs:
  - name: week
    description: 自然周
    default: current
steps:
  - id: git
    type: command
    description: 拉取 Git 提交
    command: git log --since=monday --format=%s
  - type: parallel
    branches:
      - - id: dev
          type: agent
          prompt: 根据 {{git}} 归纳研发进展
      - - id: fb
          type: agent
          prompt: 归纳客户反馈
  - id: check
    type: choice
    command: test -s issues.md
    then:
      - id: flag
        type: agent
        prompt: 整理 issues.md
    else_stop: true
    else_output: 无异常
  - id: report
    type: agent
    skill: org-qa-a/report-writer
    prompt: 合成 {{dev}} {{fb}}，写入 周报-{{week}}.md
"""


# ---------------------------------------------------------------- 校验 ----


def test_good_flow_passes_and_fills_missing_ids():
    data = skill_flows.validate_flow_yaml("flows/main.yaml", GOOD)
    assert data["version"] == 1
    assert [s["id"] for s in data["steps"]] == ["git", "s1", "check", "report"]


def test_auto_ids_skip_names_already_taken():
    text = "steps:\n  - id: s1\n    type: command\n    command: ls\n  - type: command\n    command: ls\n"
    data = skill_flows.validate_flow_yaml("flows/a.yaml", text)
    assert [s["id"] for s in data["steps"]] == ["s1", "s2"]


@pytest.mark.parametrize(
    "text, needle",
    [
        ("steps:\n  - id: a\n    type: magic\n    prompt: x\n", "type 未知"),
        ("steps:\n  - id: a\n    type: agent\n    prompt: '{{b}}'\n  - id: b\n    type: command\n    command: ls\n", "尚不可用"),
        (
            "steps:\n  - id: p\n    type: parallel\n    branches:\n"
            "      - - id: q\n          type: parallel\n          branches: [[{id: x, type: command, command: ls}], [{id: y, type: command, command: ls}]]\n"
            "      - - id: z\n          type: command\n          command: ls\n",
            "不可再嵌套",
        ),
        ("steps:\n  - id: c\n    type: choice\n    then: [{id: t, type: command, command: ls}]\n", "二选一"),
        ("steps:\n  - id: c\n    type: choice\n    command: ls\n    prompt: 是吗\n    then: [{id: t, type: command, command: ls}]\n", "二选一"),
        ("steps: [\n", "不是合法 YAML"),
        ("- just\n- a list\n", "顶层必须是键值对象"),
        ("version: 2\nsteps:\n  - id: a\n    type: command\n    command: ls\n", "version 必须是 1"),
        ("steps: []\n", "非空 steps"),
        # 以下与 ba 运行时规则对齐:bh 放行而 ba 拒,会「发布成功、运行时失败」
        ("steps:\n  - type: command\n    command: ls\nreslt: x\n", "顶层有不认识的字段: reslt"),
        ("steps:\n  - type: command\n    command: ls\n    promt: x\n", "不认识的字段: promt"),
        ("inputs:\n  - name: a\n    requred: true\nsteps:\n  - type: command\n    command: ls\n", "requred"),
        ("inputs:\n  - name: n\nsteps:\n  - type: command\n    command: 'echo $(( {{n}} + 1 ))'\n", "算术展开"),
        ("inputs:\n  - name: a\nsteps:\n  - type: command\n    command: \"cat <<'EOF'\\n{{a}}\\nEOF\"\n", "heredoc"),
        (f"inputs:\n  - name: a\n    default: {'x' * (64 * 1024 + 1)}\nsteps:\n  - type: command\n    command: ls\n", "默认值过大"),
        # 格式错的输入要落成 FlowError(4xx),不能在白名单比对里炸成 TypeError(500)
        ("steps:\n  - type: []\n    command: ls\n", "type 未知"),
        ("steps:\n  - type: command\n    command: ls\n1: x\nfoo: y\n", "顶层有不认识的字段"),
    ],
)
def test_bad_flows_are_rejected_with_the_file_name(text, needle):
    with pytest.raises(FlowError) as exc:
        skill_flows.validate_flow_yaml("flows/main.yaml", text)
    assert str(exc.value).startswith("flows/main.yaml: ")
    assert needle in str(exc.value)


def test_oversized_flow_is_rejected():
    big = "steps:\n  - id: a\n    type: command\n    command: ls\n# " + "x" * skill_flows.MAX_FLOW_BYTES
    with pytest.raises(FlowError, match="过大"):
        skill_flows.validate_flow_yaml("flows/main.yaml", big)


@pytest.mark.parametrize(
    "path, needle",
    [
        ("flows/notes.txt", "只能放 .yaml"),
        ("flows/main.yml", ".yaml 后缀"),
        ("flows/Main.yaml", "流程名非法"),
        ("flows/sub/x.yaml", "流程名非法"),
        ("flows/.yaml", "流程名非法"),
        ("flows/" + "a" * 65 + ".yaml", "流程名非法"),
    ],
)
def test_flow_file_names(path, needle):
    with pytest.raises(FlowError) as exc:
        skill_flows.validate_flow_yaml(path, GOOD)
    assert needle in str(exc.value)


def test_validate_skill_flows_reports_main_and_ignores_other_dirs():
    files = {
        "SKILL.md": b"---\nname: x\n---\n",
        "flows/main.yaml": GOOD.encode(),
        "flows/risk-scan.yaml": b"steps:\n  - type: command\n    command: ls\n",
        "scripts/flows/main.yaml": b"not a flow",  # 不在顶层 flows/ 下，不管
    }
    assert skill_flows.validate_skill_flows(files) is True
    del files["flows/main.yaml"]
    assert skill_flows.validate_skill_flows(files) is False
    files["flows/readme.md"] = b"#"
    with pytest.raises(FlowError, match="flows/readme.md"):
        skill_flows.validate_skill_flows(files)


# ------------------------------------------------------- has_flow 映射 ----


def _repo(**kw) -> GiteaRepo:
    base = dict(
        id=1, name="skill--demo", full_name="alice/skill--demo",
        owner=GiteaUser(id=7, login="alice"),
        description="演示\n简介", private=False, default_branch="main",
        created_at=datetime(2026, 1, 1), updated_at=datetime(2026, 1, 2), stars_count=0,
    )
    base.update(kw)
    return GiteaRepo(**base)


def test_flow_outline_for_the_detail_tab():
    steps = skill_flows.flow_outline(GOOD)
    assert [(s["id"], s["type"], s["title"]) for s in steps] == [
        ("git", "command", "拉取 Git 提交"),
        ("s1", "parallel", "2 个分支同时执行"),
        ("check", "choice", "test -s issues.md"),
        ("report", "agent", "合成 {{dev}} {{fb}}，写入 周报-{{week}}.md"),
    ]
    assert [[b["id"] for b in branch] for branch in steps[1]["branches"]] == [["dev"], ["fb"]]
    assert steps[2]["then"][0]["id"] == "flag" and steps[2]["else"] == [] and steps[2]["else_stop"] is True
    assert steps[3]["skill"] == "org-qa-a/report-writer"
    # 不合法的流程不出步骤列表(详情页照常打开,看文件页签)
    assert skill_flows.flow_outline("steps: [") is None
    # 能解析但字段类型不对的 YAML(直接推到 Gitea 的老文件)同样只是不出页签,不能让详情页 500
    for text in ("steps: [{id: [], type: command, command: echo}]", "steps: [{id: a, type: [], command: echo}]"):
        assert skill_flows.flow_outline(text) is None


def test_detail_carries_flow_steps_only_when_the_file_exists():
    def view(text):
        return gitea_service.SkillView(
            repo=_repo(), topics=[], latest_release=None, skill_md_text="", skill_md_ref="main",
            has_tools_file=False, has_flow_file=bool(text), flow_main_text=text,
        )

    detail = lambda v: gitea_service.view_to_detail(v, gitea_username="alice", starred_repo_ids=set())  # noqa: E731
    assert detail(view(GOOD)).flow_steps[0]["title"] == "拉取 Git 提交"
    assert detail(view("")).flow_steps is None


def test_summary_has_flow_follows_topic():
    on = gitea_service.repo_to_summary(_repo(), topics=["has-flow"], gitea_username="alice", starred_repo_ids=set())
    off = gitea_service.repo_to_summary(_repo(), topics=[], gitea_username="alice", starred_repo_ids=set())
    assert on.has_flow is True and off.has_flow is False


def test_detail_has_flow_trusts_the_file():
    def view(topics, file_present):
        return gitea_service.SkillView(
            repo=_repo(), topics=topics, latest_release=None, skill_md_text="",
            skill_md_ref="main", has_tools_file=False, has_flow_file=file_present,
        )

    detail = lambda v, **kw: gitea_service.view_to_detail(v, gitea_username="alice", starred_repo_ids=set(), **kw)  # noqa: E731
    assert detail(view([], True)).has_flow is True
    # 删了流程但 topic 没撤掉(尽力同步失败):详情刚读过文件,不再挂 ⚡
    assert detail(view(["has-flow"], False)).has_flow is False
    assert detail(view([], False)).has_flow is False
    # 看历史版本同理：只信那个 tag 下的文件
    assert detail(view(["has-flow"], False), version="v1").has_flow is False
    assert detail(view([], True), version="v1").has_flow is True


async def test_fetch_skill_view_checks_flow_file():
    class C:
        async def get_repo(self, owner, name, *, token):
            return _repo()

        async def get_repo_topics(self, owner, name, *, token):
            return []

        async def get_latest_release(self, owner, name, *, token):
            return None

        async def get_file(self, owner, repo, path, *, ref=None, token=None):
            if path != "flows/main.yaml":
                return None
            raw = GOOD.encode("utf-8")
            return GiteaContent(name="main.yaml", path=path, size=len(raw), encoding="base64", content=base64.b64encode(raw).decode())

    view = await gitea_service.fetch_skill_view(C(), token="t", owner="alice", name="skill--demo")
    assert view.has_flow_file is True and view.has_tools_file is False
    assert view.flow_main_text == GOOD


# ------------------------------------------------------- 写入路径拦截 ----


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for path, text in files.items():
            z.writestr(path, text)
    return buf.getvalue()


class _Client:
    def __init__(self, topics: list[str] | None = None, deny_topics_for: str | None = None):
        self.topics = list(topics or [])
        self.deny_topics_for = deny_topics_for  # 用这个 token 改 topics 会 403
        self.calls: list[tuple] = []
        self.branch: set[str] = set()  # 分支上现有的文件路径

    async def get_tree(self, owner, repo, ref, *, token):
        return []

    async def batch_contents(self, owner, repo, *, files, message, branch, token):
        self.calls.append(("batch", sorted(f["path"] for f in files)))
        self.branch = {f["path"] for f in files if f["operation"] != "delete"}
        return {"commit": {"sha": "abc"}}

    async def get_file(self, owner, repo, path, *, ref=None, token=None):
        return b"x" if path in self.branch else None

    async def get_repo_topics(self, owner, name, *, token):
        return list(self.topics)

    async def add_repo_topic(self, owner, name, topic, *, token):
        self._guard(token)
        self.calls.append(("add", topic, token))
        self.topics.append(topic)

    async def remove_repo_topic(self, owner, name, topic, *, token):
        self._guard(token)
        self.calls.append(("remove", topic, token))
        self.topics.remove(topic)

    async def replace_repo_topics(self, *a, **kw):  # 整份替换会和开关预装互相覆盖，不该被调
        raise AssertionError("_sync_flow_topic 不应整份替换 topics")

    def _guard(self, token):
        if token == self.deny_topics_for:
            from blade_hub.gitea.errors import GiteaError

            raise GiteaError(403, "forbidden")


def _access(client) -> SkillsAccess:
    return SkillsAccess(
        client=client, token="USER", user=SimpleNamespace(id="u1"),
        gitea_username="alice", is_admin=False,
    )


async def _sync(access, files: dict[str, str]):
    return await skills._sync_skill_to_branch(
        access, org="alice", repo_name="skill--demo", zip_bytes=_zip(files),
    )


async def test_invalid_flow_blocks_the_write_with_400():
    client = _Client()
    with pytest.raises(HTTPException) as exc:
        await _sync(_access(client), {
            "SKILL.md": "---\nname: demo\n---\n",
            "flows/main.yaml": "steps:\n  - id: c\n    type: choice\n    then: [{id: t, type: command, command: ls}]\n",
        })
    assert exc.value.status_code == 400
    assert exc.value.detail.startswith("flows/main.yaml: ")
    assert "二选一" in exc.value.detail
    assert client.calls == []  # 没碰仓库


async def test_non_yaml_under_flows_is_rejected():
    with pytest.raises(HTTPException) as exc:
        await _sync(_access(_Client()), {"SKILL.md": "x", "flows/notes.txt": "hi"})
    assert exc.value.status_code == 400 and "flows/notes.txt" in exc.value.detail


async def test_valid_flow_is_written_and_topic_set():
    client = _Client(topics=["other"])
    sha = await _sync(_access(client), {"SKILL.md": "x", "flows/main.yaml": GOOD})
    assert sha == "abc"
    assert ("batch", ["SKILL.md", "flows/main.yaml"]) in client.calls
    assert client.topics == ["other", "has-flow"]


async def test_republish_without_main_clears_topic():
    client = _Client(topics=["has-flow", "other"])
    await _sync(_access(client), {"SKILL.md": "x", "flows/risk-scan.yaml": "steps:\n  - type: command\n    command: ls\n"})
    assert client.topics == ["other"]


async def test_topic_unchanged_is_not_rewritten():
    client = _Client(topics=["has-flow"])
    await _sync(_access(client), {"SKILL.md": "x", "flows/main.yaml": GOOD})
    assert not any(c[0] in ("add", "remove") for c in client.calls)


async def test_topic_write_falls_back_to_admin_token_on_403(monkeypatch):
    monkeypatch.setattr(settings, "gitea_admin_token", "ADMIN")
    client = _Client(deny_topics_for="USER")
    await _sync(_access(client), {"SKILL.md": "x", "flows/main.yaml": GOOD})
    assert ("add", "has-flow", "ADMIN") in client.calls


async def test_topic_follows_the_branch_not_the_zip():
    """两次发布交错：按分支现状定 topic，而不是按自己那份 zip。"""
    client = _Client()

    async def _batch(owner, repo, *, files, message, branch, token):
        # 模拟别人的发布在我们提交之后又覆盖了分支：分支上已经没有 main.yaml 了
        client.branch = {"SKILL.md"}
        return {"commit": {"sha": "abc"}}

    client.batch_contents = _batch
    await _sync(_access(client), {"SKILL.md": "x", "flows/main.yaml": GOOD})
    assert client.topics == []  # 没按自己的 zip 把 has-flow 加回去


async def test_create_rejects_a_bad_flow_before_creating_the_repo(monkeypatch):
    monkeypatch.setattr(skills, "_skill_presets", lambda: [])

    async def _no_company(access):
        return None

    monkeypatch.setattr(skills, "_company_org_for", _no_company)

    class C:
        async def create_user_repo(self, *a, **kw):
            raise AssertionError("坏流程不该走到建仓")

        async def create_repo_in_org(self, *a, **kw):
            raise AssertionError("坏流程不该走到建仓")

    async def _aread():
        return _zip({"SKILL.md": "x", "flows/main.yaml": "steps: []\n"})

    with pytest.raises(HTTPException) as exc:
        await skills.create_skill("demo", None, "", SimpleNamespace(read=_aread), _access(C()), None)
    assert exc.value.status_code == 400 and exc.value.detail.startswith("flows/main.yaml: ")


async def test_removing_an_already_gone_topic_is_fine():
    from blade_hub.gitea.errors import GiteaNotFound

    class C(_Client):
        async def get_repo_topics(self, owner, name, *, token):
            return ["has-flow"]  # 读到的是旧快照，真删时已经没了

        async def remove_repo_topic(self, owner, name, topic, *, token):
            raise GiteaNotFound(404, "topic not found")

    assert await _sync(_access(C()), {"SKILL.md": "x"}) == "abc"


async def test_topic_failure_does_not_fail_the_publish(monkeypatch):
    monkeypatch.setattr(settings, "gitea_admin_token", "")
    client = _Client(deny_topics_for="USER")
    sha = await _sync(_access(client), {"SKILL.md": "x", "flows/main.yaml": GOOD})
    assert sha == "abc"


def test_deeply_nested_yaml_is_a_400_not_a_crash():
    deep = "steps: " + "[" * 5000 + "]" * 5000 + "\n"
    with pytest.raises(FlowError) as exc:
        skill_flows.validate_flow_yaml("flows/main.yaml", deep)
    assert "flows/main.yaml" in str(exc.value)


def test_deep_then_nesting_is_rejected_by_rules_not_recursion():
    body = "{id: t, type: command, command: ls}"
    for _ in range(20):  # 再深 PyYAML 自己就先炸了（上面那条测的就是它）
        body = "{type: choice, command: ls, then: [" + body + "]}"
    with pytest.raises(FlowError, match="不可再嵌套"):
        skill_flows.validate_flow_yaml("flows/main.yaml", "steps:\n  - " + body + "\n")


async def test_concurrent_topic_syncs_do_not_write_a_stale_read():
    # A 读到"有流程"后停住;B 提交无流程的内容并对 topic;A 再写——若不串行,A 会把
    # 过期结论写回去,列表一直挂 ⚡。串行后 B 的对账排在 A 之后,读到的是最新分支。
    import asyncio

    client = _Client()
    client.branch = {"SKILL.md", "flows/main.yaml"}
    a_read = asyncio.Event()
    release_a = asyncio.Event()
    real_get_file = client.get_file
    calls = 0

    async def get_file(owner, repo, path, *, ref=None, token=None):
        nonlocal calls
        calls += 1
        result = await real_get_file(owner, repo, path, ref=ref, token=token)
        if calls == 1:  # A 的读取
            a_read.set()
            await release_a.wait()
        return result

    client.get_file = get_file
    access = _access(client)
    task_a = asyncio.create_task(skills._sync_flow_topic(access, "alice", "skill--demo", "main"))
    await a_read.wait()
    client.branch = {"SKILL.md"}  # B 的提交落地:流程没了
    task_b = asyncio.create_task(skills._sync_flow_topic(access, "alice", "skill--demo", "main"))
    await asyncio.sleep(0)
    release_a.set()
    await asyncio.gather(task_a, task_b)
    assert "has-flow" not in client.topics


def test_generated_step_ids_skip_input_names():
    from blade_hub import skill_flows

    data = skill_flows.validate_flow_yaml(
        "flows/main.yaml",
        "inputs:\n  - name: s1\nsteps:\n  - type: agent\n    prompt: 用 {{s1}}\n  - type: command\n    command: echo {{s2}}\n",
    )
    assert [step["id"] for step in data["steps"]] == ["s2", "s3"]


def test_seed_validator_rejects_bad_skill_flows():
    from blade_hub import bootstrap

    check = bootstrap._seed_validator(bootstrap.SKILL_REPO_PREFIX)
    assert check is not None
    check({"SKILL.md": b"x", "flows/main.yaml": b"steps:\n  - type: command\n    command: ls\n"})
    with pytest.raises(Exception):
        check({"SKILL.md": b"x", "flows/main.yaml": b"steps:\n  - type: loop\n"})


def test_local_upload_rejects_bad_flows(tmp_path):
    from blade_hub.local.scanner import _atomic_extract

    target = tmp_path / "demo"
    with pytest.raises(ValueError, match="flows/main.yaml"):
        _atomic_extract(target, _zip({"SKILL.md": "x", "flows/main.yaml": "steps:\n  - type: loop\n"}), require_filename="SKILL.md")
    assert not target.exists()
    _atomic_extract(target, _zip({"SKILL.md": "x", "flows/main.yaml": "steps:\n  - type: command\n    command: ls\n"}), require_filename="SKILL.md")
    assert (target / "flows" / "main.yaml").is_file()


def test_local_solution_upload_is_not_checked_as_skill_flows(tmp_path):
    from blade_hub.local.scanner import _atomic_extract

    target = tmp_path / "sol"
    _atomic_extract(target, _zip({"solution.yaml": "x", "flows/notes.txt": "anything"}), require_filename="solution.yaml")
    assert (target / "flows" / "notes.txt").is_file()


def test_arithmetic_shift_is_not_a_heredoc():
    # 数字开头不是 heredoc 结束标记:(( 1 << 2 )) 是移位,后面的引用照常展开(与 ba 一致)
    from blade_hub.registry.flow import shell_command

    text, ids = shell_command("(( x = 1 << 2 ))\necho {{a}}")
    assert text.endswith('echo "${BLADE_STEP_a}"') and ids == ["a"]

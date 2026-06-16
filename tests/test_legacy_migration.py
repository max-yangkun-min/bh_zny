"""legacy 扫描器 + 数据架构代 generation 机制的单元测试。"""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest

# build_legacy_fixture 在 scripts/ 下（非包），用 spec 加载。
_FIXTURE_PY = Path(__file__).resolve().parent.parent / "scripts" / "build_legacy_fixture.py"
_spec = importlib.util.spec_from_file_location("build_legacy_fixture", _FIXTURE_PY)
_fixture_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixture_mod)  # type: ignore[union-attr]
build_v1_fixture = _fixture_mod.build_v1_fixture

from skill_registry.migration import generation, ledger
from skill_registry.migration.scanner import scan_legacy


# --------------------------------------------------------------------------- #
# 扫描器
# --------------------------------------------------------------------------- #
@pytest.fixture
def legacy_root(tmp_path: Path) -> Path:
    return build_v1_fixture(tmp_path / "legacy")


def test_scan_finds_user_skills(legacy_root: Path):
    catalog = scan_legacy(legacy_root)
    names = {s.skill_name for s in catalog.skills if s.source == "user"}
    assert names == {"我的爬虫", "数据清洗", "报表生成"}


def test_scan_includes_shared_org_with_owner_row(legacy_root: Path):
    catalog = scan_legacy(legacy_root)
    shared = [s for s in catalog.skills if s.source == "shared_org"]
    assert len(shared) == 1
    assert shared[0].skill_name == "团队共享工具"
    assert shared[0].old_owner_id == "u2bbbb"  # 来自 skill_ownership
    assert shared[0].identified_by == "ownership_row"  # auth.db 在，走最权威信号


def test_scan_excludes_presets(legacy_root: Path):
    """共享 org 下没有 owner 行的（预置）必须被排除。"""
    catalog = scan_legacy(legacy_root)
    all_names = {s.skill_name for s in catalog.skills}
    assert "官方预置技能" not in all_names
    assert "另一个预置" not in all_names


def test_scan_reads_version_count_and_metadata(legacy_root: Path):
    catalog = scan_legacy(legacy_root)
    by_name = {s.skill_name: s for s in catalog.skills}
    assert by_name["数据清洗"].version_count == 2
    assert by_name["数据清洗"].latest_version == "1.1.0"
    assert by_name["我的爬虫"].description == "抓取网页数据"
    assert by_name["我的爬虫"].size_bytes > 0


def test_scan_resources(legacy_root: Path):
    catalog = scan_legacy(legacy_root)
    assert len(catalog.resources) == 3
    kinds = {(r.type, r.subtype) for r in catalog.resources}
    assert ("datasource", "db") in kinds
    assert all(r.owner_user_id is None for r in catalog.resources)  # 全局无主


def test_scan_recovers_shared_org_via_sha256sums_when_authdb_gone(tmp_path: Path):
    """auth.db 丢了（现实默认情形），但 SHA256SUMS 还在 → 共享 org 用户 skill 仍能识别。

    这是今天发现的核心修正：auth.db 在容器临时层默认焚毁，靠宿主盘的 SHA256SUMS
    差集（不在种子清单 = 用户发布）兜底。
    """
    root = build_v1_fixture(tmp_path / "legacy")
    (root / "auth.db").unlink()  # 模拟容器重建后 auth.db 没了
    catalog = scan_legacy(root)
    shared = [s for s in catalog.skills if s.source == "shared_org"]
    assert {s.skill_name for s in shared} == {"团队共享工具"}  # 用户发布的被救回
    assert shared[0].identified_by == "not_in_seed_manifest"
    assert shared[0].old_owner_id is None  # 归属还原不了，归当前用户
    # 预置（在 SHA256SUMS 里）仍被排除
    all_names = {s.skill_name for s in catalog.skills}
    assert "官方预置技能" not in all_names and "另一个预置" not in all_names
    # 告警说明改用了预置清单
    assert any("预置清单" in w for w in catalog.warnings)


def test_authdb_present_is_exclusive_ignores_incomplete_manifest(tmp_path: Path):
    """auth.db 可读时只认 owner 行——清单不全的预置不能被误判成用户 skill（Codex skeptic #2）。

    构造:auth.db 在(只有 团队共享工具 有 owner 行),但 SHA256SUMS 残缺(不含 官方预置技能)。
    旧逻辑会因"官方预置技能 不在清单"把它当用户;新逻辑应靠 auth.db 权威跳过它。
    """
    root = build_v1_fixture(tmp_path / "legacy")
    # 残缺清单:只列 default/另一个预置，故意漏掉 bladeai/官方预置技能
    keep = "\n".join(
        ln for ln in (root / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
        if "官方预置技能" not in ln
    )
    (root / "SHA256SUMS").write_text(keep + "\n", encoding="utf-8")
    catalog = scan_legacy(root)
    names = {s.skill_name for s in catalog.skills}
    assert "团队共享工具" in names          # 有 owner 行 → 用户
    assert "官方预置技能" not in names      # 无 owner 行 + auth.db 权威 → 预置，不误判


def test_empty_ownership_falls_back_to_manifest(tmp_path: Path):
    """auth.db 存在但 skill_ownership 为空（容器重建后的全新库）→ 不当权威,
    共享 org 用户 skill 仍靠 SHA256SUMS 救回（Codex P2 r6）。"""
    import sqlite3 as _s

    root = build_v1_fixture(tmp_path / "legacy")
    (root / "auth.db").unlink()
    c = _s.connect(str(root / "auth.db"))
    c.execute("CREATE TABLE skill_ownership(org TEXT, skill_name TEXT, owner_user_id TEXT, created_at TEXT)")
    c.commit()
    c.close()
    catalog = scan_legacy(root)
    shared = [s for s in catalog.skills if s.source == "shared_org"]
    assert {s.skill_name for s in shared} == {"团队共享工具"}
    assert shared[0].identified_by == "not_in_seed_manifest"
    assert "官方预置技能" not in {s.skill_name for s in catalog.skills}  # 预置仍排除


def test_scan_blind_when_no_signals(tmp_path: Path):
    """既无 auth.db 又无 SHA256SUMS/flags → 共享 org 无法区分，整体跳过 + 告警；users/ 不受影响。"""
    root = build_v1_fixture(tmp_path / "legacy")
    (root / "auth.db").unlink()
    (root / "SHA256SUMS").unlink()
    (root / "skill_flags.json").unlink()
    catalog = scan_legacy(root)
    assert all(s.source != "shared_org" for s in catalog.skills)
    assert any(s.source == "user" for s in catalog.skills)  # 私有 skill 仍在
    assert any("无法与预置区分" in w for w in catalog.warnings)


def test_scan_empty_manifest_is_not_a_signal(tmp_path: Path):
    """空预置清单(SHA256SUMS 无有效行 + skill_flags preinstalled=[])不能当信号——
    否则共享 org skill 会被全员误判为用户。应退化成"盲区":跳过 + 告警。"""
    import json as _json

    root = build_v1_fixture(tmp_path / "legacy")
    (root / "auth.db").unlink()
    (root / "SHA256SUMS").write_text("garbage-no-valid-lines\n", encoding="utf-8")
    (root / "skill_flags.json").write_text(
        _json.dumps({"preinstalled": [], "uninstall_disabled": []}), encoding="utf-8"
    )
    catalog = scan_legacy(root)
    assert all(s.source != "shared_org" for s in catalog.skills)  # 不误判
    assert any("无法与预置区分" in w for w in catalog.warnings)


def test_scan_warns_when_no_resource_source(tmp_path: Path):
    """既无 tool_registry.db 也无 resources-api.json 时 resource 为空 + 告警。"""
    root = build_v1_fixture(tmp_path / "legacy")
    (root / "tool_registry.db").unlink()
    catalog = scan_legacy(root)
    assert catalog.resources == []
    assert any("tool_registry.db" in w for w in catalog.warnings)


def test_scan_warns_when_tool_db_corrupt(tmp_path: Path):
    """tool_registry.db 存在但损坏/schema 不符 → 告警,而非静默 0 资源（Codex P2 r10）。"""
    root = build_v1_fixture(tmp_path / "legacy")
    (root / "tool_registry.db").write_bytes(b"not a sqlite db")  # 损坏
    catalog = scan_legacy(root)
    assert catalog.resources == []
    assert any("无法读取" in w or "schema" in w for w in catalog.warnings)


def test_scan_falls_back_to_api_dump(tmp_path: Path):
    """无 tool_registry.db 但有 resources-api.json 时,从 API dump 读出 resource（Codex P2）。"""
    import json as _json

    root = build_v1_fixture(tmp_path / "legacy")
    (root / "tool_registry.db").unlink()
    (root / "resources-api.json").write_text(
        _json.dumps([
            {"id": 1, "type": "datasource", "subtype": "db", "driver": "mysql",
             "name": "线上库", "description": "x", "tags": [],
             "config": {"host": "h", "password": "p"}},
        ]),
        encoding="utf-8",
    )
    catalog = scan_legacy(root)
    assert [r.name for r in catalog.resources] == ["线上库"]
    assert any("resources-api.json" in w for w in catalog.warnings)


def test_scan_api_dump_items_shape(tmp_path: Path):
    """API dump 为 {items,total} 形态（本仓 list 响应）也要认（Codex P2 r2）。"""
    import json as _json

    root = build_v1_fixture(tmp_path / "legacy")
    (root / "tool_registry.db").unlink()
    (root / "resources-api.json").write_text(
        _json.dumps({"items": [
            {"id": 1, "type": "tool", "subtype": "http", "name": "天气",
             "config": {"api_key": "k"}},
        ], "total": 1}),
        encoding="utf-8",
    )
    catalog = scan_legacy(root)
    assert [r.name for r in catalog.resources] == ["天气"]


def test_resource_ledger_key_is_content_based(tmp_path: Path):
    """resource 的 ledger_key 用内容身份,不含易撞的 old_id（Codex P2）。"""
    root = build_v1_fixture(tmp_path / "legacy")
    catalog = scan_legacy(root)
    import hashlib as _h
    import json as _j

    r = catalog.resources[0]
    ident = _j.dumps([r.type, r.subtype, r.driver, r.name], ensure_ascii=False)
    assert r.ledger_key == "resource:" + _h.sha1(ident.encode()).hexdigest()  # 无歧义编码
    assert r.item_key == f"resource:{r.old_id}"  # 前端选择键仍是 old_id
    # 歧义反例:不同 (driver,name) 不应撞同一 key
    from skill_registry.migration.scanner import LegacyResource
    a = LegacyResource(1, "datasource", "db", "mysql/prod", "ro", "", "", "{}", "{}", None)
    b = LegacyResource(2, "datasource", "db", "mysql", "prod/ro", "", "", "{}", "{}", None)
    assert a.ledger_key != b.ledger_key


def test_version_fallback_is_semver_aware(tmp_path: Path):
    """无 metadata.json 时,latest 按版本号语义选(1.10.0 > 1.9.0),非字典序（Codex P2 r8）。"""
    from skill_registry.migration.scanner import _read_metadata

    sk = tmp_path / "skill"
    for v in ("1.9.0", "1.10.0", "1.2.0"):
        (sk / "versions" / v).mkdir(parents=True)
        (sk / "versions" / v / "SKILL.md").write_text("x", encoding="utf-8")
    latest, vers = _read_metadata(sk)  # 无 metadata.json → 走目录名兜底
    assert latest == "1.10.0"


def test_skill_ledger_key_is_target_based(legacy_root: Path):
    """skill ledger_key 用目标 slug（pinyin），跨上传稳定；item_key 仍是旧路径（Codex P2 r7）。"""
    from skill_registry.gitea.service import pinyin_slug

    catalog = scan_legacy(legacy_root)
    s = next(s for s in catalog.skills if s.skill_name == "我的爬虫")
    assert s.ledger_key == f"skill:{pinyin_slug(s.display_name)}"
    assert s.item_key == f"{s.org}/{s.skill_name}"


def test_scan_missing_root(tmp_path: Path):
    catalog = scan_legacy(tmp_path / "nope")
    assert catalog.skills == []
    assert catalog.warnings


def test_scanner_never_writes_legacy(legacy_root: Path):
    """扫描器只读——旧 auth.db / tool_registry.db 的 mtime 不变。"""
    auth_mtime = (legacy_root / "auth.db").stat().st_mtime
    tool_mtime = (legacy_root / "tool_registry.db").stat().st_mtime
    scan_legacy(legacy_root)
    assert (legacy_root / "auth.db").stat().st_mtime == auth_mtime
    assert (legacy_root / "tool_registry.db").stat().st_mtime == tool_mtime


# --------------------------------------------------------------------------- #
# generation 机制
# --------------------------------------------------------------------------- #
@pytest.fixture
def conn() -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    # 模拟 V2 auth.db：oauth_accounts 带 gitea_username 列
    c.execute(
        "CREATE TABLE oauth_accounts (id INTEGER PRIMARY KEY, gitea_username TEXT)"
    )
    yield c
    c.close()


def test_classify_stamps_v2_on_fresh(conn: sqlite3.Connection):
    gen = generation.classify_and_stamp(conn, legacy_present=False)
    assert gen == generation.CURRENT_GENERATION == 2
    assert generation.read_generation(conn) == 2


def test_classify_idempotent(conn: sqlite3.Connection):
    generation.classify_and_stamp(conn, legacy_present=False)
    # 手动篡改成 99，再次 classify 不应覆盖（已有戳就原样返回）
    generation.stamp_generation(conn, 99)
    gen = generation.classify_and_stamp(conn, legacy_present=True)
    assert gen == 99


def test_migration_chain_noop_when_current(conn: sqlite3.Connection):
    generation.classify_and_stamp(conn, legacy_present=False)
    assert generation.run_migration_chain(conn, target=2) == 2


def test_migration_chain_runs_registered(conn: sqlite3.Connection, monkeypatch):
    generation.ensure_schema_meta_table(conn)
    generation.stamp_generation(conn, 2)
    ran = {}

    def migrate_2_to_3(c: sqlite3.Connection) -> None:
        ran["called"] = True
        c.execute("CREATE TABLE v3_marker (x INTEGER)")

    monkeypatch.setattr(
        generation,
        "MIGRATIONS",
        [generation.Migration(frm=2, to=3, fn=migrate_2_to_3, description="test")],
    )
    final = generation.run_migration_chain(conn, target=3)
    assert final == 3
    assert ran.get("called")
    assert generation.read_generation(conn) == 3


def test_precheck_downgrade_before_schema_init(tmp_path: Path):
    """precheck_downgrade 在任何建表前只读拦截更新代号的数据（Codex P2）。"""
    db = tmp_path / "auth.db"
    # 不存在 → 放行
    generation.precheck_downgrade(str(db))
    # 有 schema_meta 且代号更高 → 抛 DowngradeError
    c = sqlite3.connect(str(db))
    generation.ensure_schema_meta_table(c)
    generation.stamp_generation(c, 99)
    c.close()
    with pytest.raises(generation.DowngradeError):
        generation.precheck_downgrade(str(db))
    # 代号 == 当前 → 放行
    c = sqlite3.connect(str(db))
    generation.stamp_generation(c, generation.CURRENT_GENERATION)
    c.close()
    generation.precheck_downgrade(str(db))
    # 没有 schema_meta 表的库 → 放行
    db2 = tmp_path / "old.db"
    c = sqlite3.connect(str(db2))
    c.execute("CREATE TABLE users (id TEXT)")
    c.commit()
    c.close()
    generation.precheck_downgrade(str(db2))


def test_migration_chain_refuses_downgrade(conn: sqlite3.Connection):
    generation.ensure_schema_meta_table(conn)
    generation.stamp_generation(conn, 5)
    with pytest.raises(generation.DowngradeError):
        generation.run_migration_chain(conn, target=2)


def test_migration_chain_breaks_on_missing_step(conn: sqlite3.Connection, monkeypatch):
    generation.ensure_schema_meta_table(conn)
    generation.stamp_generation(conn, 2)
    monkeypatch.setattr(generation, "MIGRATIONS", [])  # 没有 2→3
    with pytest.raises(RuntimeError):
        generation.run_migration_chain(conn, target=3)


# --------------------------------------------------------------------------- #
# ledger
# --------------------------------------------------------------------------- #
def test_ledger_record_and_resume(conn: sqlite3.Connection):
    ledger.ensure_ledger_table(conn)
    kw = dict(generation_from=1, generation_to=2, item_kind="skill",
              item_key="bladeai/团队共享工具", target_owner="newuser")
    assert ledger.get_status(conn, **kw) is None
    ledger.record(conn, status=ledger.STATUS_DONE, **kw)
    assert ledger.is_done(conn, **kw)
    assert ledger.is_terminal(conn, **kw)
    # skipped 也算终态(不再重试),但不算 done（Codex P2 r4）
    kw2 = {**kw, "item_key": "resource:tool/http/x"}
    ledger.record(conn, status=ledger.STATUS_SKIPPED, **kw2)
    assert ledger.is_terminal(conn, **kw2) and not ledger.is_done(conn, **kw2)
    entries = ledger.list_entries(conn, target_owner="newuser")
    assert {e.status for e in entries} == {"done", "skipped"} and len(entries) == 2

"""构造一份 V1（重构前）形态的样本数据，供 legacy 扫描器 / 迁移流程测试。

真实集群里"用户自己发布、带归属"的 V1 数据已基本不存在（见
docs/legacy-data-migration-and-generation.md 的盘点），所以这里**构造**一份覆盖
全部分支的样本：
  - users/<id>/skills/...            用户私有 skill（source=user）
  - <shared_org>/skills/<有owner行>  用户发到共享 org 的 skill（source=shared_org，应迁）
  - <shared_org>/skills/<无owner行>  预置（应被扫描器排除）
  - auth.db.skill_ownership          归属来源
  - tool_registry.db.resources       resource 来源

用法：
    python scripts/build_legacy_fixture.py /tmp/legacy_v1
然后把 SKILL_REGISTRY_LEGACY_DATA_PATH=/tmp/legacy_v1 指过去即可让应用扫到。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path


def _skill_md(name: str, description: str) -> str:
    return f"""---
name: {name}
description: {description}
---

# {name}

{description}

## 用法

这是一份 V1 测试 skill。
"""


def _write_skill(skills_parent: Path, skill_name: str, *, display: str, desc: str,
                 versions: list[str]) -> None:
    skill_dir = skills_parent / skill_name
    for ver in versions:
        vdir = skill_dir / "versions" / ver
        vdir.mkdir(parents=True, exist_ok=True)
        (vdir / "SKILL.md").write_text(_skill_md(display, desc), encoding="utf-8")
        (vdir / "tools.py").write_text("def run():\n    return 'ok'\n", encoding="utf-8")
    meta = {
        "latest": versions[-1],
        "release": None,
        "versions": [
            {"version": v, "created_at": datetime.now(timezone.utc).isoformat()}
            for v in versions
        ],
    }
    (skill_dir / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                             encoding="utf-8")


def _build_auth_db(path: Path, ownership: list[tuple[str, str, str]]) -> None:
    """建旧形态 auth.db：users / oauth_accounts / skill_ownership。"""
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "CREATE TABLE users (id TEXT PRIMARY KEY, username TEXT, created_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE oauth_accounts (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id TEXT, provider TEXT, provider_user_id TEXT, created_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE skill_ownership (org TEXT, skill_name TEXT, "
            "owner_user_id TEXT, created_at TEXT)"
        )
        now = datetime.now(timezone.utc).isoformat()
        seen_users = set()
        for org, skill, uid in ownership:
            if uid not in seen_users:
                conn.execute("INSERT INTO users VALUES (?, ?, ?)", (uid, f"user_{uid}", now))
                conn.execute(
                    "INSERT INTO oauth_accounts (user_id, provider, provider_user_id, created_at) "
                    "VALUES (?, 'casdoor', ?, ?)",
                    (uid, f"sub-{uid}", now),
                )
                seen_users.add(uid)
            conn.execute(
                "INSERT INTO skill_ownership VALUES (?, ?, ?, ?)", (org, skill, uid, now)
            )
        conn.commit()
    finally:
        conn.close()


def _build_tool_registry(path: Path) -> None:
    """建旧 tool_registry.db：resources 表 + 几条样本（全局无主，含 secret）。"""
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            """
            CREATE TABLE resources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL, subtype TEXT NOT NULL, driver TEXT,
                name TEXT NOT NULL, description TEXT DEFAULT '' NOT NULL,
                tags TEXT DEFAULT '' NOT NULL,
                config_json TEXT DEFAULT '{}' NOT NULL,
                secrets_json TEXT DEFAULT '{}' NOT NULL,
                status TEXT DEFAULT 'unknown' NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                owner_user_id TEXT
            )
            """
        )
        now = datetime.now(timezone.utc).isoformat()
        samples = [
            ("datasource", "db", "mysql", "生产MySQL", "线上业务库",
             json.dumps({"host": "10.0.0.1", "port": 3306, "db": "prod"}),
             json.dumps({"password": "s3cret"})),
            ("tool", "http", "", "天气API", "外部天气查询",
             json.dumps({"base_url": "https://api.weather.example"}),
             json.dumps({"api_key": "wk-123"})),
            ("knowledgebase", "dify", "", "产品知识库", "dify 检索",
             json.dumps({"dataset_id": "ds-1"}),
             json.dumps({"token": "dify-xyz"})),
        ]
        for t, s, d, n, desc, cfg, sec in samples:
            conn.execute(
                "INSERT INTO resources (type, subtype, driver, name, description, "
                "tags, config_json, secrets_json, created_at, updated_at, owner_user_id) "
                "VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, ?, NULL)",
                (t, s, d, n, desc, cfg, sec, now, now),
            )
        conn.commit()
    finally:
        conn.close()


def build_v1_fixture(root: str | Path) -> Path:
    """在 root 下构造完整 V1 样本，返回 root。"""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)

    # A: 两个用户的私有 skill
    _write_skill(root / "users" / "u1aaaa" / "skills", "我的爬虫",
                 display="我的爬虫", desc="抓取网页数据", versions=["1.0.0"])
    _write_skill(root / "users" / "u1aaaa" / "skills", "数据清洗",
                 display="数据清洗", desc="清洗 CSV", versions=["1.0.0", "1.1.0"])
    _write_skill(root / "users" / "u2bbbb" / "skills", "报表生成",
                 display="报表生成", desc="生成日报", versions=["2.0.0"])

    # B: 共享 org 下，用户发布的 skill（有 owner 行）
    _write_skill(root / "bladeai" / "skills", "团队共享工具",
                 display="团队共享工具", desc="发到共享org的用户skill", versions=["1.0.0"])
    # C: 共享 org 下的预置（无 owner 行，应被排除）
    _write_skill(root / "bladeai" / "skills", "官方预置技能",
                 display="官方预置技能", desc="预置，不该被迁", versions=["1.0.0"])
    _write_skill(root / "default" / "skills", "另一个预置",
                 display="另一个预置", desc="预置，不该被迁", versions=["1.0.0"])

    # auth.db：只给"团队共享工具"一条 owner 行（u2bbbb 发布）
    _build_auth_db(root / "auth.db", ownership=[("bladeai", "团队共享工具", "u2bbbb")])

    # tool_registry.db
    _build_tool_registry(root / "tool_registry.db")

    # bd 种子产物：SHA256SUMS（只列预置文件）+ skill_flags.json。
    # 这是 auth.db 丢失后识别用户 skill 的兜底信号——预置在清单里，用户发布的不在。
    preset_dirs = [
        root / "bladeai" / "skills" / "官方预置技能",
        root / "default" / "skills" / "另一个预置",
    ]
    _build_sha256sums(root, preset_dirs)
    _build_skill_flags(root / "skill_flags.json",
                       preinstalled=["bladeai/官方预置技能", "default/另一个预置"])

    return root


def _build_sha256sums(root: Path, preset_dirs: list[Path]) -> None:
    """仿 bd：列出每个预置 skill 文件的 `<sha256>  ./{相对 root 路径}`。"""
    import hashlib

    lines = []
    for d in preset_dirs:
        for f in sorted(d.rglob("*")):
            if f.is_file():
                h = hashlib.sha256(f.read_bytes()).hexdigest()
                rel = f.relative_to(root).as_posix()
                lines.append(f"{h}  ./{rel}")
    (root / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _build_skill_flags(path: Path, *, preinstalled: list[str]) -> None:
    path.write_text(
        json.dumps({"preinstalled": preinstalled, "uninstall_disabled": []},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/legacy_v1"
    p = build_v1_fixture(out)
    print(f"V1 样本已构造到: {p}")
    print("用 SKILL_REGISTRY_LEGACY_DATA_PATH 指向它即可被扫描器发现。")

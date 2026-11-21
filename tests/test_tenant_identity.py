"""租户身份（P0）：users 表的 pool_id / org_id 随令牌同步；SkillsAccess.tenant 从 claims 抽取。"""

from __future__ import annotations

from pathlib import Path

from blade_auth_client import Assignment
from blade_auth_client.users import CasdoorClaims

from blade_hub.auth.db import UserDB
from blade_hub.gitea.access import Tenant, tenant_from_claims


def test_sync_user_tenant_writes_only_on_change(tmp_path: Path) -> None:
    db = UserDB(tmp_path / "auth.db")
    user = db.ensure_casdoor_user("sub-1", "alice", None)
    assert user.pool_id is None and user.org_id is None  # 老库/老令牌：没有就是 None

    synced = db.sync_user_tenant(user.id, "p1", "o28")
    assert synced is not None and synced.pool_id == "p1" and synced.org_id == "o28"

    # 令牌没带（None）不覆盖已有值；空串表示"有令牌但个人用户"，要写进去
    assert db.sync_user_tenant(user.id, None, None).org_id == "o28"
    assert db.sync_user_tenant(user.id, "p1", "").org_id == ""

    # 换公司 → 更新
    assert db.sync_user_tenant(user.id, "p1", "o15").org_id == "o15"
    assert db.get_by_id(user.id).org_id == "o15"
    assert db.sync_user_tenant("nobody", "p1", "o1") is None


def test_legacy_sqlite_gets_tenant_columns(tmp_path: Path) -> None:
    """存量 SQLite 库（建表时没有这两列）打开后要自动补列，否则一读就 no such column。"""
    import sqlite3

    path = tmp_path / "legacy.db"
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE users (id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE, "
        "password_hash TEXT NOT NULL DEFAULT '', avatar_url TEXT, created_at TEXT NOT NULL)"
    )
    con.execute("INSERT INTO users VALUES ('u-old', 'old', '', NULL, '2026-01-01T00:00:00+00:00')")
    con.commit()
    con.close()

    db = UserDB(path)
    old = db.get_by_id("u-old")
    assert old is not None and old.pool_id is None and old.org_id is None
    assert db.sync_user_tenant("u-old", "p1", "o28").org_id == "o28"


def test_org_id_index_is_created_exactly_once(tmp_path: Path) -> None:
    """模型的显式命名索引与 SQLite 补列逻辑用同一个名字，全新库和存量库都只有一个索引。"""
    import sqlite3

    UserDB(tmp_path / "fresh.db")
    con = sqlite3.connect(tmp_path / "fresh.db")
    names = [r[1] for r in con.execute("PRAGMA index_list(users)")]
    con.close()
    assert [n for n in names if "org_id" in n] == ["idx_users_org_id"]


def test_tenant_from_claims_only_trusts_assignments_on_own_scope() -> None:
    assert tenant_from_claims(None) == Tenant()

    plain = CasdoorClaims(sub="u1", pool_id="p1", org_id="o28")
    t = tenant_from_claims(plain)
    assert t == Tenant(pool_id="p1", org_id="o28")
    assert t.has_org

    individual = tenant_from_claims(CasdoorClaims(sub="u2", pool_id="p1", org_id=""))
    assert individual.has_org is False

    org_admin = CasdoorClaims(
        sub="u3", pool_id="p1", org_id="o28",
        assignments=[Assignment(role="org_admin", scope_type="org", scope_id="o28")],
    )
    assert tenant_from_claims(org_admin).is_org_admin and not tenant_from_claims(org_admin).is_pool_admin

    pool_admin = CasdoorClaims(
        sub="u4", pool_id="p1", org_id="",
        assignments=[Assignment(role="pool_admin", scope_type="pool", scope_id="p1")],
    )
    assert tenant_from_claims(pool_admin).is_pool_admin

    # 授权落在别的组织/渠道上（理论上 bo 不会发，防御一下）：不算
    foreign = CasdoorClaims(
        sub="u5", pool_id="p1", org_id="o28",
        assignments=[Assignment(role="org_admin", scope_type="org", scope_id="o15")],
    )
    assert tenant_from_claims(foreign) == Tenant(pool_id="p1", org_id="o28")

    # 老令牌：没有租户字段
    assert tenant_from_claims(CasdoorClaims(sub="u6")) == Tenant()


def test_repeated_oidc_profile_skips_writes_but_changes_still_sync(tmp_path):
    from sqlalchemy import event

    db = UserDB(tmp_path / "auth.db")
    try:
        initial = db.ensure_casdoor_user("stable-sub", "alice", "original-avatar")
        seen = []

        @event.listens_for(db._engine, "before_cursor_execute")
        def track(_conn, _cursor, statement, _params, _ctx, _many):
            seen.append(statement.split()[0].upper())

        assert db.ensure_casdoor_user("stable-sub", "alice", "original-avatar") == initial
        assert set(seen) == {"SELECT"}
        seen.clear()
        changed = db.ensure_casdoor_user("stable-sub", "alice-renamed", "new-avatar")
        assert (changed.id, changed.username, changed.avatar_url) == (initial.id, "alice-renamed", "new-avatar")
        assert "UPDATE" in seen
    finally:
        db.close()

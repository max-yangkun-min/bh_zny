"""迁移进度账本 (migration_ledger)。

代号戳是**粗门控**（这一代迁没迁）；账本是**细粒度断点**（迁到第几个）。
因为 Gitea 写入非事务、不可回滚，一次迁移中途失败必须能断点续跑：每个条目
（skill / resource）记 pending|done|skipped|failed，重跑只补未完成项。
存在 auth.db，与 schema_meta 同库，可查询、可与代号提升同事务。
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

STATUS_PENDING = "pending"
STATUS_DONE = "done"
STATUS_SKIPPED = "skipped"
STATUS_FAILED = "failed"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_ledger_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS migration_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            generation_from INTEGER NOT NULL,
            generation_to   INTEGER NOT NULL,
            item_kind TEXT NOT NULL,          -- skill | resource
            item_key  TEXT NOT NULL,          -- 如 org/skill_name 或 resource:<id>
            target_owner TEXT,                -- 迁移目标 owner（当前登录用户 user_id）
            status    TEXT NOT NULL,          -- pending | done | skipped | failed
            detail    TEXT,
            updated_at TEXT NOT NULL,
            UNIQUE(generation_from, generation_to, item_kind, item_key, target_owner)
        )
        """
    )
    conn.commit()


@dataclass(frozen=True)
class LedgerEntry:
    item_kind: str
    item_key: str
    target_owner: str | None
    status: str
    detail: str | None
    updated_at: str


def record(
    conn: sqlite3.Connection,
    *,
    generation_from: int,
    generation_to: int,
    item_kind: str,
    item_key: str,
    target_owner: str | None,
    status: str,
    detail: str | None = None,
    commit: bool = True,
) -> None:
    """UPSERT 一个条目的迁移态。"""
    conn.execute(
        """
        INSERT INTO migration_ledger
            (generation_from, generation_to, item_kind, item_key, target_owner,
             status, detail, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(generation_from, generation_to, item_kind, item_key, target_owner)
        DO UPDATE SET status = excluded.status,
                      detail = excluded.detail,
                      updated_at = excluded.updated_at
        """,
        (
            generation_from,
            generation_to,
            item_kind,
            item_key,
            target_owner,
            status,
            detail,
            _now_iso(),
        ),
    )
    if commit:
        conn.commit()


def get_status(
    conn: sqlite3.Connection,
    *,
    generation_from: int,
    generation_to: int,
    item_kind: str,
    item_key: str,
    target_owner: str | None,
) -> str | None:
    row = conn.execute(
        """
        SELECT status FROM migration_ledger
        WHERE generation_from = ? AND generation_to = ?
          AND item_kind = ? AND item_key = ?
          AND target_owner IS ?
        """,
        (generation_from, generation_to, item_kind, item_key, target_owner),
    ).fetchone()
    return row[0] if row else None


def is_done(conn: sqlite3.Connection, **kw) -> bool:
    return get_status(conn, **kw) == STATUS_DONE


def is_terminal(conn: sqlite3.Connection, **kw) -> bool:
    """已到终态（done 或 skipped）——续跑不该再处理。skipped 多为"目标已存在"，
    再跑只会重复触发 create/IntegrityError 且 UI 反复预选（Codex P2 r4）。"""
    return get_status(conn, **kw) in (STATUS_DONE, STATUS_SKIPPED)


def list_entries(
    conn: sqlite3.Connection,
    *,
    target_owner: str | None = None,
) -> list[LedgerEntry]:
    if target_owner is None:
        rows = conn.execute(
            "SELECT item_kind, item_key, target_owner, status, detail, updated_at "
            "FROM migration_ledger ORDER BY updated_at DESC"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT item_kind, item_key, target_owner, status, detail, updated_at "
            "FROM migration_ledger WHERE target_owner = ? ORDER BY updated_at DESC",
            (target_owner,),
        ).fetchall()
    return [LedgerEntry(*r) for r in rows]

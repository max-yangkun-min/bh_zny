"""kb.db：元数据 + FTS5，同库同事务。

裸 ``sqlite3``（不走 SQLModel/Alembic）：FTS5 虚表和触发器 ORM 只会碍事。所有方法是同步的，router/pipeline 用 ``asyncio.to_thread``
调；写走一把进程锁 + 一条常驻连接（SQLite 本来就单写者），读每次开新连接（WAL 不阻塞）。

# ponytail: 单文件单 writer、纯 BM25；bh 拆多实例或要向量时换 Manticore/Infinity，只动本文件。
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

import jieba

logger = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[\w一-鿿]+")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def tokenize(text: str) -> str:
    """jieba 搜索模式分词 → 空格串，喂 FTS5 unicode61。中英统一小写，去标点。"""
    toks = [t.lower() for t in jieba.lcut_for_search(text) if _TOKEN_RE.fullmatch(t)]
    return " ".join(toks)


def fts_query(text: str) -> str:
    """查询串：每个 token 加引号、OR 连接（召回优先，排序交给 bm25/RRF）。"""
    toks = [t for t in tokenize(text).split() if t]
    if not toks:
        return ""
    return " OR ".join(f'"{t}"' for t in dict.fromkeys(toks))


@dataclass
class Hit:
    chunk_id: int
    kb_id: int
    kb_name: str
    doc_id: int
    title: str
    path: str
    text: str
    meta: dict[str, Any]
    score: float
    bm25: float | None = None
    source_type: str = ""


@dataclass
class ChunkIn:
    ord: int
    text: str
    meta: dict[str, Any] = field(default_factory=dict)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS kb_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS kb_collections(
  id INTEGER PRIMARY KEY,
  owner_user_id TEXT,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  visibility TEXT NOT NULL DEFAULT 'private',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_kb_collections_owner_name
  ON kb_collections(COALESCE(owner_user_id, ''), name);
CREATE TABLE IF NOT EXISTS kb_shares(
  kb_id INTEGER NOT NULL REFERENCES kb_collections(id) ON DELETE CASCADE,
  recipient_user_id TEXT NOT NULL,
  sharer_user_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(kb_id, recipient_user_id)
);
CREATE INDEX IF NOT EXISTS idx_kb_shares_recipient ON kb_shares(recipient_user_id);
CREATE TABLE IF NOT EXISTS kb_sources(
  id INTEGER PRIMARY KEY,
  kb_id INTEGER NOT NULL REFERENCES kb_collections(id) ON DELETE CASCADE,
  type TEXT NOT NULL,
  root_path TEXT NOT NULL DEFAULT '',
  bos_subscription_id TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active',
  last_event_at TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kb_sources_kb ON kb_sources(kb_id);
CREATE INDEX IF NOT EXISTS idx_kb_sources_sub ON kb_sources(bos_subscription_id);
CREATE TABLE IF NOT EXISTS kb_documents(
  id INTEGER PRIMARY KEY,
  kb_id INTEGER NOT NULL REFERENCES kb_collections(id) ON DELETE CASCADE,
  source_id INTEGER NOT NULL REFERENCES kb_sources(id) ON DELETE CASCADE,
  path TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '',
  mtime INTEGER NOT NULL DEFAULT 0,
  size INTEGER NOT NULL DEFAULT 0,
  content_hash TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',
  error TEXT NOT NULL DEFAULT '',
  chunk_count INTEGER NOT NULL DEFAULT 0,
  content_url TEXT NOT NULL DEFAULT '',
  local_path TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL,
  UNIQUE(source_id, path)
);
CREATE INDEX IF NOT EXISTS idx_kb_documents_kb_status ON kb_documents(kb_id, status);
CREATE TABLE IF NOT EXISTS kb_chunks(
  id INTEGER PRIMARY KEY,
  kb_id INTEGER NOT NULL,
  doc_id INTEGER NOT NULL REFERENCES kb_documents(id) ON DELETE CASCADE,
  ord INTEGER NOT NULL,
  text TEXT NOT NULL,
  tokens TEXT NOT NULL,
  title_tokens TEXT NOT NULL DEFAULT '',
  heading_tokens TEXT NOT NULL DEFAULT '',
  meta_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_doc ON kb_chunks(doc_id);
CREATE INDEX IF NOT EXISTS idx_kb_chunks_kb ON kb_chunks(kb_id);
CREATE VIRTUAL TABLE IF NOT EXISTS kb_chunks_fts USING fts5(
  title_tokens, heading_tokens, tokens, content='kb_chunks', content_rowid='id', tokenize='unicode61'
);
CREATE TRIGGER IF NOT EXISTS kb_chunks_ai AFTER INSERT ON kb_chunks BEGIN
  INSERT INTO kb_chunks_fts(rowid, title_tokens, heading_tokens, tokens)
    VALUES (new.id, new.title_tokens, new.heading_tokens, new.tokens);
END;
CREATE TRIGGER IF NOT EXISTS kb_chunks_ad AFTER DELETE ON kb_chunks BEGIN
  INSERT INTO kb_chunks_fts(kb_chunks_fts, rowid, title_tokens, heading_tokens, tokens)
    VALUES ('delete', old.id, old.title_tokens, old.heading_tokens, old.tokens);
END;
"""


SCHEMA_VERSION = 2
# v1 → v2：去向量、FTS 加标题/小标题列。不做原地迁移——v1 只在 226/54 跑过 alpha 数据，直接重建。
_ALL_TABLES = ("kb_chunks_fts", "kb_chunks", "kb_documents", "kb_sources", "kb_shares", "kb_collections", "kb_meta")
# FTS5 bm25() 各列权重：标题 > 小标题 > 正文。
_BM25_WEIGHTS = "3.0, 2.0, 1.0"


class KBStore:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._lock = threading.RLock()
        self._local = threading.local()  # 每线程一条读连接（to_thread 线程池有界）
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._w = self._connect()
        with self._lock:
            self._reset_if_old_schema()
            self._w.executescript(_SCHEMA)
            self._w.commit()
            if self._get_meta("schema_version") is None:
                self._set_meta("schema_version", str(SCHEMA_VERSION))
            self._ensure_bos_subscription_unique()

    def _reset_if_old_schema(self) -> None:
        """schema_version 对不上就整库重建（数据丢弃）。只认 kb_meta 存在且版本不等的情况。

        重建靠**换掉数据库文件**，不逐表 DROP：v1 库里的 ``kb_chunks_vec`` 是 vec0 虚表，
        本版本已不再装 sqlite-vec，没有模块时连 DROP TABLE 都会报 ``no such module: vec0``，
        逐表删会在删了一半的地方炸掉、留下半残的库。删文件之前先把 ``local_path`` 指着的
        源文件清掉——行没了就再没人能找到这些文件（每份最多 50MB）。
        """
        has_meta = self._w.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='kb_meta'"
        ).fetchone()
        if not has_meta:
            return
        ver = self._get_meta("schema_version")
        if ver == str(SCHEMA_VERSION):
            return
        logger.warning("kb: kb.db schema v%s → v%d，重建（旧数据丢弃）", ver, SCHEMA_VERSION)
        try:
            rows = self._w.execute("SELECT local_path FROM kb_documents WHERE local_path != ''").fetchall()
        except sqlite3.Error:  # 老到连 kb_documents 都没有：没有文件可清
            rows = []
        for r in rows:
            try:
                Path(r["local_path"]).unlink(missing_ok=True)
            except OSError:
                pass
        if self.path == ":memory:":
            for t in _ALL_TABLES:
                self._w.execute(f"DROP TABLE IF EXISTS {t}")
            self._w.commit()
            return
        self._w.close()
        for suffix in ("", "-wal", "-shm"):
            Path(self.path + suffix).unlink(missing_ok=True)
        self._w = self._connect()

    # ------------------------------------------------------------------ conn
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        if self.path != ":memory:":
            conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _read(self) -> sqlite3.Connection:
        # :memory: 只有一个连接能看到数据（仅测试/单线程用）；文件库每线程复用一条读连接。
        if self.path == ":memory:":
            return self._w
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._connect()
            self._local.conn = conn
        return conn

    def _close_read(self, conn: sqlite3.Connection) -> None:
        # 线程级复用，不关；close() 时统一处理不了别的线程的连接——进程退出回收即可。
        return None

    def _get_meta(self, key: str) -> str | None:
        row = self._w.execute("SELECT value FROM kb_meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def _set_meta(self, key: str, value: str) -> None:
        self._w.execute(
            "INSERT INTO kb_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    # ------------------------------------------------------------ collections
    def create_collection(
        self, *, owner_user_id: str | None, name: str, description: str = "", visibility: str = "private"
    ) -> dict:
        now = _now()
        with self._lock:
            cur = self._w.execute(
                "INSERT INTO kb_collections(owner_user_id,name,description,visibility,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?)",
                (owner_user_id, name.strip(), description, visibility, now, now),
            )
        return self.get_collection(int(cur.lastrowid))  # type: ignore[arg-type]

    def get_collection(self, kb_id: int) -> dict | None:
        conn = self._read()
        try:
            row = conn.execute("SELECT * FROM kb_collections WHERE id=?", (kb_id,)).fetchone()
            return dict(row) if row else None
        finally:
            self._close_read(conn)

    def update_collection(self, kb_id: int, **fields: Any) -> dict | None:
        allowed = {k: v for k, v in fields.items() if k in {"name", "description", "visibility"} and v is not None}
        if "name" in allowed:
            # 和 create_collection 的 name.strip() 对齐：两边不一致的话 " foo " 能绕过
            # (owner, name) 唯一索引，落出肉眼重复的名字。schema 层已经归一化过，这里
            # 是给直接调 store 的调用方兜底（API 边界之外也保持同一套规则）。
            allowed["name"] = str(allowed["name"]).strip()
            if not allowed["name"]:
                raise ValueError("名称不能为空或纯空白")
        if not allowed:
            return self.get_collection(kb_id)
        allowed["updated_at"] = _now()
        sets = ", ".join(f"{k}=?" for k in allowed)
        with self._lock:
            self._w.execute(f"UPDATE kb_collections SET {sets} WHERE id=?", (*allowed.values(), kb_id))
        return self.get_collection(kb_id)

    def delete_collection(self, kb_id: int) -> list[str]:
        """级联删；返回需要通知 bos 撤销的 subscription_id 列表。"""
        with self._lock:
            subs = [
                r["bos_subscription_id"]
                for r in self._w.execute(
                    "SELECT bos_subscription_id FROM kb_sources WHERE kb_id=? AND type='bos_file'", (kb_id,)
                )
                if r["bos_subscription_id"]
            ]
            # 还没被 indexer 认领的上传文件在 DB 行级联删掉之后 worker 再也认领不到，得先
            # 把 local_path 收集出来，事务提交后再删（indexing 态照旧留给 worker 自己兜底）。
            pending_uploads = self._w.execute(
                "SELECT local_path, status FROM kb_documents WHERE kb_id=? AND local_path != ''", (kb_id,)
            ).fetchall()
            self._w.execute("BEGIN")
            try:
                self._w.execute("DELETE FROM kb_chunks WHERE kb_id=?", (kb_id,))
                self._w.execute("DELETE FROM kb_collections WHERE id=?", (kb_id,))
                self._w.execute("COMMIT")
            except Exception:
                self._w.execute("ROLLBACK")
                raise
            self._cleanup_local_paths(pending_uploads)
        return subs

    def visible_kb_ids(self, user_id: str | None) -> list[int]:
        """可见 = 自己的 + 公共 + （visibility='shared' 前提下）分享给我的。匿名（auth 关）：全部。

        share 行只在 ``visibility='shared'`` 时才算数：库被 PATCH 回 private 后，
        历史 share 行还留着，如果这里只看 kb_shares 就会出现"显示为私有、但所有历史
        被分享者仍能读能搜"的权限失效。改 visibility 是可逆操作（改回 shared 名单还在），
        所以选择在这里加条件、而不是在转私有时把名单删掉。
        """
        conn = self._read()
        try:
            if user_id is None:
                rows = conn.execute("SELECT id FROM kb_collections").fetchall()
            else:
                rows = conn.execute(
                    "SELECT id FROM kb_collections WHERE owner_user_id=? OR owner_user_id IS NULL"
                    " OR visibility='public'"
                    " OR (visibility='shared'"
                    "     AND id IN (SELECT kb_id FROM kb_shares WHERE recipient_user_id=?))",
                    (user_id, user_id),
                ).fetchall()
            return [int(r["id"]) for r in rows]
        finally:
            self._close_read(conn)

    def list_collections(self, user_id: str | None) -> list[dict]:
        ids = self.visible_kb_ids(user_id)
        if not ids:
            return []
        conn = self._read()
        try:
            q = ",".join("?" * len(ids))
            rows = conn.execute(
                f"SELECT c.*, "
                f"(SELECT COUNT(*) FROM kb_documents d WHERE d.kb_id=c.id) AS doc_count, "
                f"(SELECT COUNT(*) FROM kb_documents d WHERE d.kb_id=c.id AND d.status='ready') AS ready_count "
                f"FROM kb_collections c WHERE c.id IN ({q}) ORDER BY c.updated_at DESC",
                ids,
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            self._close_read(conn)

    def can_edit(self, kb: dict, user_id: str | None) -> bool:
        return user_id is None or kb["owner_user_id"] is None or kb["owner_user_id"] == user_id

    # ----------------------------------------------------------------- shares
    def add_shares(self, kb_id: int, recipient_ids: Iterable[str], sharer_id: str) -> None:
        """加分享名单；库还是 private 的话顺带翻成 shared。

        翻转必须和写 share 行在一起：``visible_kb_ids()`` 只在 ``visibility='shared'``
        时才认 share 行，把翻转留给调用方（早先只有路由层做）就会出现"名单写进去了、
        被分享者却看不见"的静默失效。
        """
        rows = [(kb_id, r, sharer_id, _now()) for r in recipient_ids]
        if not rows:
            return
        with self._lock:
            self._w.executemany(
                "INSERT OR IGNORE INTO kb_shares(kb_id,recipient_user_id,sharer_user_id,created_at) VALUES(?,?,?,?)",
                rows,
            )
            self._w.execute(
                "UPDATE kb_collections SET visibility='shared', updated_at=?"
                " WHERE id=? AND visibility='private'",
                (_now(), kb_id),
            )

    def remove_share(self, kb_id: int, recipient_id: str) -> None:
        with self._lock:
            self._w.execute("DELETE FROM kb_shares WHERE kb_id=? AND recipient_user_id=?", (kb_id, recipient_id))
            self._w.execute(
                "UPDATE kb_collections SET visibility='private' WHERE id=? AND visibility='shared'"
                " AND NOT EXISTS (SELECT 1 FROM kb_shares WHERE kb_id=?)",
                (kb_id, kb_id),
            )

    def list_shares(self, kb_id: int) -> list[dict]:
        conn = self._read()
        try:
            return [dict(r) for r in conn.execute("SELECT * FROM kb_shares WHERE kb_id=?", (kb_id,))]
        finally:
            self._close_read(conn)

    # ---------------------------------------------------------------- sources
    def _ensure_bos_subscription_unique(self) -> None:
        """(kb_id, bos_subscription_id) 上建部分唯一索引，先清掉历史重复行。

        没有这个约束时 bos 并发重试会各自"查不到→插入"，产出两条活跃 source；之后按
        subscription 删只删掉一条并返回 204，另一条继续收事件。索引是部分索引（只约束
        ``bos_subscription_id != ''``）——upload 类型的 source 该列恒为空串，一个库允许多条。
        """
        dupes = self._w.execute(
            "SELECT kb_id, bos_subscription_id, MIN(id) AS keep_id, COUNT(*) AS n FROM kb_sources"
            " WHERE bos_subscription_id != '' GROUP BY kb_id, bos_subscription_id HAVING n > 1"
        ).fetchall()
        for d in dupes:
            # 保留最早那条，其余删掉——bos 侧会按 last_pushed_at 对账补推，内容会重新落到
            # 保留的那条 source 上，不会永久少数据。
            logger.warning(
                "kb: 清理重复 source（kb_id=%s subscription=%s 共 %s 条，保留 id=%s）",
                d["kb_id"], d["bos_subscription_id"], d["n"], d["keep_id"],
            )
            # 先逐个文档清索引再删 source（源文件要跟着删，级联管不到文件）。
            doomed = self._w.execute(
                "SELECT d.id AS id, d.local_path AS local_path, d.status AS status FROM kb_sources s"
                " JOIN kb_documents d ON d.source_id = s.id"
                " WHERE s.kb_id=? AND s.bos_subscription_id=? AND s.id!=?",
                (d["kb_id"], d["bos_subscription_id"], d["keep_id"]),
            ).fetchall()
            for doc in doomed:
                self._delete_doc_index(int(doc["id"]))
            self._w.execute(
                "DELETE FROM kb_sources WHERE kb_id=? AND bos_subscription_id=? AND id!=?",
                (d["kb_id"], d["bos_subscription_id"], d["keep_id"]),
            )
            self._cleanup_local_paths(doomed, force=True)  # 启动阶段，无 worker 可接手
        self._w.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_kb_sources_kb_sub"
            " ON kb_sources(kb_id, bos_subscription_id) WHERE bos_subscription_id != ''"
        )
        # upload source 每个库只该有一条（bos_subscription_id 恒为空串，上面那个部分索引
        # 管不到它）。两个上传请求并发时都可能先查到"没有"再各插一条，之后同名文件并发
        # 上传就落成两份内容冲突的文档，而不是覆盖语义。
        up_dupes = self._w.execute(
            "SELECT kb_id, MIN(id) AS keep_id, COUNT(*) AS n FROM kb_sources"
            " WHERE type='upload' GROUP BY kb_id HAVING n > 1"
        ).fetchall()
        for d in up_dupes:
            # 把重复 source 上的文档并到保留的那条，再删空壳——upload 的原文件索引完就删了，
            # 直接删 source 会连带删掉用户已经索引好的文档，不能像 bos 那样靠对账补回来。
            logger.warning(
                "kb: 合并重复的 upload source（kb_id=%s 共 %s 条，保留 id=%s）",
                d["kb_id"], d["n"], d["keep_id"],
            )
            dup_ids = [
                r["id"] for r in self._w.execute(
                    "SELECT id FROM kb_sources WHERE kb_id=? AND type='upload' AND id!=?",
                    (d["kb_id"], d["keep_id"]),
                )
            ]
            for dup in dup_ids:
                discarded = []
                for doc in self._w.execute(
                    "SELECT id, path, local_path, status FROM kb_documents WHERE source_id=?", (dup,)
                ).fetchall():
                    clash = self._w.execute(
                        "SELECT id FROM kb_documents WHERE source_id=? AND path=?",
                        (d["keep_id"], doc["path"]),
                    ).fetchone()
                    if clash:  # 保留侧已有同名：丢掉重复那份（含索引与源文件）
                        self._delete_doc_index(int(doc["id"]))
                        self._w.execute("DELETE FROM kb_documents WHERE id=?", (doc["id"],))
                        discarded.append(doc)
                    else:
                        self._w.execute(
                            "UPDATE kb_documents SET source_id=? WHERE id=?", (d["keep_id"], doc["id"])
                        )
                self._w.execute("DELETE FROM kb_sources WHERE id=?", (dup,))
                # 被丢弃的文档如果还是 pending / 残留的 indexing，local_path 上挂着源文件；
                # 删掉行就抹掉了唯一的引用，而这是**启动阶段**——还没有任何 worker 能来兜底
                # 清理，不在这里删就永久泄漏（每份最多 50MB）。
                self._cleanup_local_paths(discarded, force=True)
        self._w.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_kb_sources_kb_upload"
            " ON kb_sources(kb_id) WHERE type='upload'"
        )

    def add_source(self, kb_id: int, *, type: str, root_path: str = "", subscription_id: str = "") -> dict:
        with self._lock:
            cur = self._w.execute(
                "INSERT INTO kb_sources(kb_id,type,root_path,bos_subscription_id,created_at) VALUES(?,?,?,?,?)",
                (kb_id, type, root_path, subscription_id, _now()),
            )
        return self.get_source(int(cur.lastrowid))  # type: ignore[arg-type]

    def get_or_create_upload_source(self, kb_id: int) -> dict:
        """取该库的 upload source，没有就建——靠唯一索引 + ON CONFLICT 裁决并发。

        不能"先 list 再 add"：两个并发上传请求会双双查到"没有"然后各插一条。
        """
        with self._lock:
            self._w.execute(
                "INSERT INTO kb_sources(kb_id,type,root_path,bos_subscription_id,created_at)"
                " VALUES(?,'upload','','',?)"
                " ON CONFLICT(kb_id) WHERE type='upload' DO NOTHING",
                (kb_id, _now()),
            )
            row = self._w.execute(
                "SELECT * FROM kb_sources WHERE kb_id=? AND type='upload'", (kb_id,)
            ).fetchone()
        return dict(row)

    def add_bos_source_idempotent(self, kb_id: int, *, root_path: str, subscription_id: str) -> dict:
        """建 bos_file source，同 (kb_id, subscription_id) 已存在就返回现有那条。

        用 INSERT ON CONFLICT DO NOTHING + 回读，而不是"先查后插"：后者两个并发请求
        会双双查到"不存在"然后都插入。唯一索引 + 单条语句让竞争在库里裁决。
        """
        with self._lock:
            self._w.execute(
                "INSERT INTO kb_sources(kb_id,type,root_path,bos_subscription_id,created_at)"
                " VALUES(?,'bos_file',?,?,?)"
                " ON CONFLICT(kb_id, bos_subscription_id) WHERE bos_subscription_id != ''"
                " DO NOTHING",
                (kb_id, root_path, subscription_id, _now()),
            )
            row = self._w.execute(
                "SELECT * FROM kb_sources WHERE kb_id=? AND bos_subscription_id=?",
                (kb_id, subscription_id),
            ).fetchone()
        return dict(row)

    def get_source(self, source_id: int) -> dict | None:
        conn = self._read()
        try:
            row = conn.execute("SELECT * FROM kb_sources WHERE id=?", (source_id,)).fetchone()
            return dict(row) if row else None
        finally:
            self._close_read(conn)

    def find_source_by_subscription(self, kb_id: int, subscription_id: str) -> dict | None:
        conn = self._read()
        try:
            row = conn.execute(
                "SELECT * FROM kb_sources WHERE kb_id=? AND bos_subscription_id=? AND status='active'",
                (kb_id, subscription_id),
            ).fetchone()
            return dict(row) if row else None
        finally:
            self._close_read(conn)

    def list_sources(self, kb_id: int) -> list[dict]:
        conn = self._read()
        try:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT s.*, (SELECT COUNT(*) FROM kb_documents d WHERE d.source_id=s.id) AS doc_count"
                    " FROM kb_sources s WHERE s.kb_id=? ORDER BY s.id",
                    (kb_id,),
                )
            ]
        finally:
            self._close_read(conn)

    def delete_source(self, source_id: int) -> None:
        with self._lock:
            rows = self._w.execute(
                "SELECT id, local_path, status FROM kb_documents WHERE source_id=?", (source_id,)
            ).fetchall()
            self._w.execute("BEGIN")
            try:
                for r in rows:
                    self._delete_doc_index(int(r["id"]))
                self._w.execute("DELETE FROM kb_sources WHERE id=?", (source_id,))
                self._w.execute("COMMIT")
            except Exception:
                self._w.execute("ROLLBACK")
                raise
            self._cleanup_local_paths(rows)

    def touch_source(self, source_id: int) -> None:
        with self._lock:
            self._w.execute("UPDATE kb_sources SET last_event_at=? WHERE id=?", (_now(), source_id))

    def lookup_paths(self, user_id: str | None, paths: Sequence[str]) -> dict[str, list[dict]]:
        """哪些 path 已在（我可见的库的）bos_file 来源里：精确文档命中或落在 root_path 下。"""
        ids = self.visible_kb_ids(user_id)
        out: dict[str, list[dict]] = {}
        if not ids or not paths:
            return out
        conn = self._read()
        try:
            q = ",".join("?" * len(ids))
            srcs = conn.execute(
                f"SELECT s.id, s.kb_id, s.root_path, c.name AS kb_name FROM kb_sources s"
                f" JOIN kb_collections c ON c.id=s.kb_id"
                f" WHERE s.type='bos_file' AND s.status='active' AND s.kb_id IN ({q})",
                ids,
            ).fetchall()
            for p in paths:
                norm = p.strip("/")
                hits = []
                for s in srcs:
                    root = s["root_path"].strip("/")
                    if norm == root or norm.startswith(root + "/") or root == "":
                        hits.append({"kb_id": s["kb_id"], "kb_name": s["kb_name"], "source_id": s["id"]})
                if hits:
                    out[p] = hits
            return out
        finally:
            self._close_read(conn)

    # -------------------------------------------------------------- documents
    def upsert_document(
        self,
        *,
        kb_id: int,
        source_id: int,
        path: str,
        title: str,
        mtime: int,
        size: int,
        content_url: str = "",
        local_path: str = "",
        content_hash: str = "",
        force: bool = False,
    ) -> tuple[int, bool]:
        """幂等：同 (source,path) 且 mtime+size 未变 → 不重排（返回 changed=False）；force 忽略此判定。"""
        with self._lock:
            row = self._w.execute(
                "SELECT id, mtime, size, status, local_path FROM kb_documents WHERE source_id=? AND path=?",
                (source_id, path),
            ).fetchone()
            now = _now()
            if (
                row
                and not force
                and row["mtime"] == mtime
                and row["size"] == size
                and row["status"] in ("ready", "pending", "indexing")
            ):
                return int(row["id"]), False
            if row:
                self._w.execute(
                    "UPDATE kb_documents SET title=?, mtime=?, size=?, content_url=?, local_path=?, content_hash=?,"
                    " status='pending', error='', updated_at=? WHERE id=?",
                    (title, mtime, size, content_url, local_path, content_hash, now, row["id"]),
                )
                # 旧源文件在**行更新成功之后**才删：反过来的话 UPDATE 失败（库满 / 进程退出）
                # 会留下一行指着已删文件的记录，唯一的重建来源就没了。indexing 态由 worker
                # 用自己 claim() 时拿到的快照兜底删除，这里不重复删；其余状态没人再引用旧文件，
                # 不删就永久泄漏磁盘。
                old_local = row["local_path"]
                if old_local and old_local != local_path and row["status"] != "indexing":
                    try:
                        Path(old_local).unlink(missing_ok=True)
                    except OSError:
                        pass
                return int(row["id"]), True
            cur = self._w.execute(
                "INSERT INTO kb_documents(kb_id,source_id,path,title,mtime,size,content_url,local_path,content_hash,"
                "status,updated_at) VALUES(?,?,?,?,?,?,?,?,?,'pending',?)",
                (kb_id, source_id, path, title, mtime, size, content_url, local_path, content_hash, now),
            )
            return int(cur.lastrowid), True  # type: ignore[arg-type]

    def _displace_destination(
        self, source_id: int, new_path: str, *, exclude_path: str | None = None, exclude_id: int | None = None
    ) -> None:
        """重命名前腾空目标路径：把目标位置已有的那份文档连同索引一起删掉。

        bos 的 rename 覆盖已有文件是合法操作（目录移动时子孙路径也可能撞上目标下已有的
        文件）。不先腾位置的话 UPDATE 会撞 ``UNIQUE(source_id, path)``，events 接口直接
        500，而且源和目标两边都留下脏行。必须在**重命名所在的同一个事务里**做，中途失败
        整体回滚。语义上等价于 bos 侧那条 rename-over-existing 改成 delete + upsert。
        """
        row = self._w.execute(
            "SELECT id, path FROM kb_documents WHERE source_id=? AND path=?", (source_id, new_path)
        ).fetchone()
        if not row:
            return
        if exclude_path is not None and row["path"] == exclude_path:
            return  # 改成自己现在的名字，不用动
        if exclude_id is not None and int(row["id"]) == exclude_id:
            return
        self._delete_doc_index(int(row["id"]))
        self._w.execute("DELETE FROM kb_documents WHERE id=?", (row["id"],))

    def rename_document(self, source_id: int, old_path: str, new_path: str) -> bool:
        """文件重命名走精确匹配；bos 目录重命名事件传的是目录路径，不会精确等于任何一份
        文档的 path，退化成对旧目录前缀做批量替换（一个事务原子提交）。前缀比较用
        ``substr(path,1,n)=?`` 而不是 LIKE：SQLite 的 LIKE 默认对 ASCII 大小写不敏感，
        在大小写敏感的 bos 文件系统上会把 ``Foo/`` 下的文档一起卷进 ``foo/`` 的操作里，
        且与同函数里大小写敏感的精确路径比较自相矛盾；substr 走 BINARY collation，
        顺带也不用再转义 LIKE 通配符。
        重命名的正好是这个 source 自己的 root_path 时 root_path 也要跟着改——单文件订阅场景
        被订阅的文件本身就是 root_path，这时候走的是精确匹配分支，不能提前 return 漏掉。"""
        with self._lock:
            now = _now()
            src_row = self._w.execute("SELECT root_path FROM kb_sources WHERE id=?", (source_id,)).fetchone()
            root_matches = bool(src_row) and src_row["root_path"].rstrip("/") == old_path.rstrip("/")
            self._w.execute("BEGIN")
            try:
                self._displace_destination(source_id, new_path, exclude_path=old_path)
                cur = self._w.execute(
                    "UPDATE kb_documents SET path=?, title=?, updated_at=? WHERE source_id=? AND path=?",
                    (new_path, Path(new_path).name, now, source_id, old_path),
                )
                matched = cur.rowcount > 0
                if not matched:
                    old_prefix = old_path.rstrip("/") + "/"
                    rows = self._w.execute(
                        "SELECT id, path FROM kb_documents WHERE source_id=?"
                        " AND substr(path, 1, ?) = ?",
                        (source_id, len(old_prefix), old_prefix),
                    ).fetchall()
                    if rows:
                        matched = True
                        new_prefix = new_path.rstrip("/") + "/"
                        for r in rows:
                            new_p = new_prefix + r["path"][len(old_prefix):]
                            self._displace_destination(source_id, new_p, exclude_id=int(r["id"]))
                            self._w.execute(
                                "UPDATE kb_documents SET path=?, title=?, updated_at=? WHERE id=?",
                                (new_p, Path(new_p).name, now, r["id"]),
                            )
                if not matched and not root_matches:
                    self._w.execute("ROLLBACK")
                    return False
                if root_matches:
                    self._w.execute("UPDATE kb_sources SET root_path=? WHERE id=?", (new_path.rstrip("/"), source_id))
                self._w.execute("COMMIT")
            except Exception:
                self._w.execute("ROLLBACK")
                raise
            return True

    def delete_document_by_path(self, source_id: int, path: str) -> bool:
        with self._lock:
            row = self._w.execute(
                "SELECT id, local_path, status FROM kb_documents WHERE source_id=? AND path=?", (source_id, path)
            ).fetchone()
            if not row:
                # 目录删除：删前缀下全部
                prefix = path.rstrip("/") + "/"
                rows = self._w.execute(
                    "SELECT id, local_path, status FROM kb_documents WHERE source_id=?"
                    " AND substr(path, 1, ?) = ?",
                    (source_id, len(prefix), prefix),
                ).fetchall()
                if not rows:
                    return False
                self._w.execute("BEGIN")
                try:
                    for r in rows:
                        self._delete_doc_index(int(r["id"]))
                        self._w.execute("DELETE FROM kb_documents WHERE id=?", (r["id"],))
                    self._w.execute("COMMIT")
                except Exception:
                    self._w.execute("ROLLBACK")
                    raise
                self._cleanup_local_paths(rows)
                return True
            self._w.execute("BEGIN")
            try:
                self._delete_doc_index(int(row["id"]))
                self._w.execute("DELETE FROM kb_documents WHERE id=?", (row["id"],))
                self._w.execute("COMMIT")
            except Exception:
                self._w.execute("ROLLBACK")
                raise
            self._cleanup_local_paths([row])
            return True

    @staticmethod
    def _cleanup_local_paths(rows: Iterable[sqlite3.Row], *, force: bool = False) -> None:
        """删文档行时顺手删还没被 worker 认领的本地源文件（indexing 态留给 worker 自己
        claim() 拿到的快照在 finally 里兜底删，这里删了可能跟它正在读的文件抢跑）。

        ``force=True`` 连 indexing 态也删——只给**启动迁移**用：那时进程里还没有任何
        worker，``indexing`` 只可能是上次没跑完留下的残迹，没人会来接手清理。
        """
        for r in rows:
            local_path = r["local_path"]
            if local_path and (force or r["status"] != "indexing"):
                try:
                    Path(local_path).unlink(missing_ok=True)
                except OSError:
                    pass

    def get_document(self, doc_id: int) -> dict | None:
        conn = self._read()
        try:
            row = conn.execute("SELECT * FROM kb_documents WHERE id=?", (doc_id,)).fetchone()
            return dict(row) if row else None
        finally:
            self._close_read(conn)

    def count_documents(self, kb_id: int, *, status: str | None = None) -> int:
        conn = self._read()
        try:
            if status:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM kb_documents WHERE kb_id=? AND status=?", (kb_id, status)
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) AS n FROM kb_documents WHERE kb_id=?", (kb_id,)).fetchone()
            return int(row["n"])
        finally:
            self._close_read(conn)

    def list_documents(
        self, kb_id: int, *, status: str | None = None, limit: int = 200, offset: int = 0
    ) -> list[dict]:
        """按 updated_at 倒序分页。

        排序补了 ``id DESC`` 做次级键：``updated_at`` 会大量并列（同一批 bos 事件写进来的
        时间戳相同），只按它排的话翻页时行的相对顺序不稳定，会出现某些行在两页里重复、
        另一些一次都不出现。
        """
        conn = self._read()
        try:
            if status:
                rows = conn.execute(
                    "SELECT * FROM kb_documents WHERE kb_id=? AND status=?"
                    " ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
                    (kb_id, status, limit, offset),
                )
            else:
                rows = conn.execute(
                    "SELECT * FROM kb_documents WHERE kb_id=? ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?",
                    (kb_id, limit, offset),
                )
            return [dict(r) for r in rows]
        finally:
            self._close_read(conn)

    def status_counts(self, kb_id: int) -> dict[str, int]:
        conn = self._read()
        try:
            out = {"pending": 0, "indexing": 0, "ready": 0, "failed": 0}
            for r in conn.execute("SELECT status, COUNT(*) AS n FROM kb_documents WHERE kb_id=? GROUP BY status", (kb_id,)):
                out[r["status"]] = int(r["n"])
            return out
        finally:
            self._close_read(conn)

    def claim(self, doc_id: int) -> dict | None:
        """pending → indexing（原子）。返回快照（含 mtime/size/updated_at）供完成时 CAS；已被别人改走返回 None。"""
        with self._lock:
            cur = self._w.execute(
                "UPDATE kb_documents SET status='indexing', updated_at=? WHERE id=? AND status='pending'",
                (_now(), doc_id),
            )
            if cur.rowcount == 0:
                return None
            row = self._w.execute("SELECT * FROM kb_documents WHERE id=?", (doc_id,)).fetchone()
            return dict(row) if row else None

    def _still_claimed(self, snap: dict) -> bool:
        row = self._w.execute("SELECT status, mtime, size FROM kb_documents WHERE id=?", (snap["id"],)).fetchone()
        return bool(row and row["status"] == "indexing" and row["mtime"] == snap["mtime"] and row["size"] == snap["size"])

    def mark_ready(self, doc_id: int, content_hash: str) -> None:
        with self._lock:
            self._w.execute(
                "UPDATE kb_documents SET content_hash=?, status='ready', error='', updated_at=?"
                " WHERE id=? AND status='indexing'",
                (content_hash, _now(), doc_id),
            )

    def set_document_status(self, doc_id: int, status: str, error: str = "", *, only_if_indexing: bool = False) -> None:
        with self._lock:
            sql = "UPDATE kb_documents SET status=?, error=?, updated_at=? WHERE id=?"
            if only_if_indexing:
                sql += " AND status='indexing'"
            self._w.execute(sql, (status, error[:2000], _now(), doc_id))

    def next_pending(self, exclude_owner_ids: Sequence[str] = ()) -> dict | None:
        """按 owner 轮转取一份待索引文档：先跳过刚服务过的 owner，没别人再回头。"""
        conn = self._read()
        try:
            base = (
                "SELECT d.*, c.owner_user_id FROM kb_documents d JOIN kb_collections c ON c.id=d.kb_id"
                " WHERE d.status='pending'"
            )
            if exclude_owner_ids:
                q = ",".join("?" * len(exclude_owner_ids))
                row = conn.execute(
                    base + f" AND COALESCE(c.owner_user_id,'') NOT IN ({q}) ORDER BY d.updated_at LIMIT 1",
                    list(exclude_owner_ids),
                ).fetchone()
                if row:
                    return dict(row)
            row = conn.execute(base + " ORDER BY d.updated_at LIMIT 1").fetchone()
            return dict(row) if row else None
        finally:
            self._close_read(conn)

    def reset_stuck_indexing(self) -> int:
        """进程重启后把上次没做完的 indexing 打回 pending。"""
        with self._lock:
            cur = self._w.execute("UPDATE kb_documents SET status='pending' WHERE status='indexing'")
            return cur.rowcount

    # ----------------------------------------------------------------- chunks
    def _delete_doc_index(self, doc_id: int) -> None:
        self._w.execute("DELETE FROM kb_chunks WHERE doc_id=?", (doc_id,))

    def replace_chunks(
        self,
        doc_id: int,
        kb_id: int,
        chunks: Sequence[ChunkIn],
        *,
        snapshot: dict | None = None,
    ) -> bool:
        """一份文档的切片整体替换：删旧 + 插新在**一个事务**里（读者要么看到旧的、要么看到新的）。

        snapshot 给了就做 CAS：文档在索引期间又被新事件改回 pending / 换了 mtime → 放弃写入返回 False，
        让下一轮拿新内容重做（避免旧内容覆盖新内容）。"""
        with self._lock:
            self._w.execute("BEGIN IMMEDIATE")
            try:
                if snapshot is not None and not self._still_claimed(snapshot):
                    self._w.execute("ROLLBACK")
                    return False
                row = self._w.execute("SELECT title FROM kb_documents WHERE id=?", (doc_id,)).fetchone()
                title_tokens = tokenize(row["title"] if row else "")
                self._delete_doc_index(doc_id)
                for ch in chunks:
                    self._w.execute(
                        "INSERT INTO kb_chunks(kb_id,doc_id,ord,text,tokens,title_tokens,heading_tokens,meta_json)"
                        " VALUES(?,?,?,?,?,?,?,?)",
                        (
                            kb_id, doc_id, ch.ord, ch.text, tokenize(ch.text), title_tokens,
                            tokenize(str(ch.meta.get("heading") or "")), json.dumps(ch.meta, ensure_ascii=False),
                        ),
                    )
                self._w.execute(
                    "UPDATE kb_documents SET chunk_count=?, updated_at=? WHERE id=?", (len(chunks), _now(), doc_id)
                )
                self._w.execute("COMMIT")
            except Exception:
                self._w.execute("ROLLBACK")
                raise
        return True

    # ----------------------------------------------------------------- search
    def search(
        self,
        *,
        kb_ids: Sequence[int],
        query: str,
        top_k: int = 8,
        candidates: int = 0,
        doc_ids: Sequence[int] | None = None,
        path_prefix: str = "",
    ) -> list[Hit]:
        """FTS5 BM25（标题 3 / 小标题 2 / 正文 1 加权），按分降序返回 top_k。"""
        if not kb_ids:
            return []
        if candidates <= 0:
            candidates = max(30, top_k)
        fq = fts_query(query)
        if not fq:
            return []
        conn = self._read()
        try:
            q = ",".join("?" * len(kb_ids))
            # doc_ids/path_prefix 和 ready 过滤下推到 LIMIT 之前：排名靠前但不在范围内的候选
            # 先占满候选池的话，真正匹配的 chunk 会在 Python 层被整体挤掉。
            extra_where: list[str] = []
            extra_params: list[Any] = []
            if doc_ids:
                extra_where.append(f"d.id IN ({','.join('?' * len(doc_ids))})")
                extra_params.extend(doc_ids)
            if path_prefix:
                extra_where.append("substr(d.path, 1, ?) = ?")
                extra_params.extend((len(path_prefix), path_prefix))
            extra_sql = (" AND " + " AND ".join(extra_where)) if extra_where else ""
            rows = conn.execute(
                f"SELECT ch.id, ch.kb_id, ch.doc_id, ch.text, ch.meta_json, d.title, d.path, c.name AS kb_name,"
                f" s.type AS source_type, bm25(kb_chunks_fts, {_BM25_WEIGHTS}) AS s"
                f" FROM kb_chunks_fts JOIN kb_chunks ch ON ch.id = kb_chunks_fts.rowid"
                f" JOIN kb_documents d ON d.id = ch.doc_id JOIN kb_collections c ON c.id = ch.kb_id"
                f" JOIN kb_sources s ON s.id = d.source_id"
                f" WHERE kb_chunks_fts MATCH ? AND ch.kb_id IN ({q}) AND d.status='ready'{extra_sql}"
                f" ORDER BY s LIMIT ?",
                (fq, *kb_ids, *extra_params, min(candidates, top_k)),
            ).fetchall()
            return [
                Hit(
                    chunk_id=int(r["id"]),
                    kb_id=int(r["kb_id"]),
                    kb_name=r["kb_name"],
                    doc_id=int(r["doc_id"]),
                    title=r["title"],
                    path=r["path"],
                    text=r["text"],
                    meta=json.loads(r["meta_json"] or "{}"),
                    score=-float(r["s"]),  # FTS5 bm25() 越小越相关（负数），取负成「越大越好」
                    bm25=float(r["s"]),
                    source_type=r["source_type"],
                )
                for r in rows
            ]
        finally:
            self._close_read(conn)

    def close(self) -> None:
        with self._lock:
            self._w.close()

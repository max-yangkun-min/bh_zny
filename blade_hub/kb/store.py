"""kb.db：元数据 + FTS5，同库同事务。

裸 ``sqlite3``（不走 SQLModel/Alembic）：FTS5 虚表和触发器 ORM 只会碍事。所有方法是同步的，router/pipeline 用 ``asyncio.to_thread``
调；写走一把进程锁 + 一条常驻连接（SQLite 本来就单写者），读每次开新连接（WAL 不阻塞）。

# 本地语义检索也在同一 SQLite 内；推理和同步 IO 均由调用方移到线程。
"""

from __future__ import annotations

import functools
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


def dict_words(user_dict: str) -> tuple[str, ...]:
    """库的专有名词词典：一行一个词，# 开头是注释。去重、排序，好当缓存键。

    只收「一个词」——字母、数字、汉字、下划线，不含空格和标点：词会原样进 FTS 查询串的引号里，
    带引号或空格的条目要么把 MATCH 表达式弄坏，要么被拆成几个独立词，都不是用户要的。"""
    words = {ln.strip() for ln in (user_dict or "").splitlines()}
    return tuple(sorted(w for w in words if w and not w.startswith("#") and _TOKEN_RE.fullmatch(w)))


@functools.lru_cache(maxsize=256)
def _dict_pattern(words: tuple[str, ...]) -> "re.Pattern[str]":
    """整份词典编成一个正则，一次扫描全文。用零宽前瞻取匹配：重叠的词（ProjectABC / ABC123 在
    ProjectABC123 里）都能各自命中，不会被先匹配到的长词吃掉。"""
    alt = "|".join(re.escape(w.lower()) for w in sorted(words, key=len, reverse=True))
    return re.compile(f"(?=({alt}))")


def tokenize(text: str, words: tuple[str, ...] = ()) -> str:
    """jieba 搜索模式分词 → 空格串，喂 FTS5 unicode61。中英统一小写，去标点。

    words 是库的专有名词：不另起 jieba.Tokenizer（每个实例都要加载整份主词典，几十 MB，
    按词表缓存几个就能把小盒子吃满），而是在默认分词之外把文本里出现的整词追加进 token 串。
    FTS 这边 token 顺序和位置无所谓（查询是 OR、不做短语），整词能命中就够了。
    """
    toks = [t.lower() for t in jieba.lcut_for_search(text) if _TOKEN_RE.fullmatch(t)]
    if words:
        toks += _dict_pattern(words).findall(text.lower())  # 一次扫描，不按词逐个 in
    return " ".join(toks)


def fts_query(text: str, words: tuple[str, ...] = ()) -> str:
    """查询串：每个 token 加引号、OR 连接（召回优先，排序交给 bm25）。

    跨库搜时 words 是各库词典的并集：某个词只在库 A 的词典里，查询串同时含整词和拆开的碎词，
    A 的切片按整词命中、其他库按碎词命中，两边都不漏。"""
    toks = tokenize(text, words).split()  # 默认碎词 + 命中的整词
    if not toks:
        return ""
    return " OR ".join(f'"{t}"' for t in dict.fromkeys(t for t in toks if t))


def _worker_held(row: Any) -> bool:
    """这一行的源文件是不是正被 worker 拿着（claim 后还没跑完）：indexing 且没在平台侧。
    外部引擎的行传到平台后 worker 就走了，行还是 indexing 但只是在等巡检——(远端 id, hash) 成对就是这种，
    源文件没人再读，删行时要一起删。"""
    return row["status"] == "indexing" and not (row["external_doc_id"] and row["content_hash"])


class PlatformChanged(RuntimeError):
    """建外部库时平台在中途被改 / 被删。"""


class RemoteRollingBack(RuntimeError):
    """要认领的远端库正被另一个请求回滚删除。"""


@dataclass
class Hit:
    chunk_id: int | str  # 本地是 kb_chunks 整数 id；外部是 "<engine>:<external_doc_id>:<chunk>"
    kb_id: int
    kb_name: str
    doc_id: int
    title: str
    path: str
    text: str
    meta: dict[str, Any]
    score: float
    bm25: float | None = None


@dataclass
class ChunkIn:
    ord: int
    text: str
    meta: dict[str, Any] = field(default_factory=dict)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS kb_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- 外部平台登记（v7，管理员）：config_json 里的 key 类字段加密存（见 platform_config 读写）
CREATE TABLE IF NOT EXISTS kb_platforms(
  id INTEGER PRIMARY KEY,
  engine TEXT NOT NULL,
  name TEXT NOT NULL UNIQUE,
  config_json TEXT NOT NULL DEFAULT '{}',
  probe_ok INTEGER NOT NULL DEFAULT 0,
  probe_version TEXT NOT NULL DEFAULT '',
  probe_error TEXT NOT NULL DEFAULT '',
  probed_at TEXT,
  created_by TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kb_collections(
  id INTEGER PRIMARY KEY,
  owner_user_id TEXT,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  -- private：只有主人；pending：主人申请公开、等管理员审；public：已上架，所有人可见可安装
  visibility TEXT NOT NULL DEFAULT 'private',
  reviewed_by TEXT NOT NULL DEFAULT '',
  reviewed_at TEXT,
  reject_reason TEXT NOT NULL DEFAULT '',
  -- 库级设置（v6）：auto_search=主人的库是否进对话默认检索范围；agent_hint=给智能助手的使用说明；
  -- chunk_mode=section(按页/按标题) | fixed(固定长度)；user_dict=专有名词词典（一行一个词，喂 jieba）
  auto_search INTEGER NOT NULL DEFAULT 1,
  agent_hint TEXT NOT NULL DEFAULT '',
  retrieval_mode TEXT NOT NULL DEFAULT 'keyword',
  keyword_weight_percent INTEGER CHECK(keyword_weight_percent BETWEEN 0 AND 100),
  semantic_rerank INTEGER NOT NULL DEFAULT 0 CHECK(semantic_rerank IN (0, 1)),
  chunk_mode TEXT NOT NULL DEFAULT 'section',
  user_dict TEXT NOT NULL DEFAULT '',
  -- 引擎（v7）：local = 内嵌 FTS5；其余是外部平台（weknora…），external_kb_id 是平台侧的库 id，
  -- platform_id 指向 kb_platforms。user_key 是库级用户自己的 key（加密，第一版不暴露入口）。
  engine TEXT NOT NULL DEFAULT 'local',
  platform_id INTEGER REFERENCES kb_platforms(id),
  external_kb_id TEXT NOT NULL DEFAULT '',
  user_key TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_kb_collections_owner_name
  ON kb_collections(COALESCE(owner_user_id, ''), name);
-- 市场「安装」：装了的库进对话默认检索范围
CREATE TABLE IF NOT EXISTS kb_installs(
  kb_id INTEGER NOT NULL REFERENCES kb_collections(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY(kb_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_kb_installs_user ON kb_installs(user_id);
-- ponytail: 每个库最多两条内部 source 行（type='upload' / 'bos'），不对外暴露。留着是因为 kb_documents
-- 的唯一键 (source_id, path) 挂在它上——上传件的文件名和网盘路径分属两个 source，同名不互相覆盖。
CREATE TABLE IF NOT EXISTS kb_sources(
  id INTEGER PRIMARY KEY,
  kb_id INTEGER NOT NULL REFERENCES kb_collections(id) ON DELETE CASCADE,
  type TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(kb_id, type)
);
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
  index_stage TEXT NOT NULL DEFAULT '',
  processed_pages INTEGER NOT NULL DEFAULT 0,
  total_pages INTEGER NOT NULL DEFAULT 0,
  local_path TEXT NOT NULL DEFAULT '',
  -- 来源：upload=手动上传；bos=从 Blade OS 网盘拉的，source_path 是网盘路径，mtime/size 是拉取时网盘上的值
  -- （刷新时按 mtime+size 判断有没有变）。status 多一个 source_missing：刷新时网盘里已不存在。
  source_type TEXT NOT NULL DEFAULT 'upload',
  source_path TEXT NOT NULL DEFAULT '',
  -- 外部引擎侧的文档 id（v7）；本地引擎为空
  external_doc_id TEXT NOT NULL DEFAULT '',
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
CREATE TABLE IF NOT EXISTS kb_embeddings(
  chunk_id INTEGER PRIMARY KEY REFERENCES kb_chunks(id) ON DELETE CASCADE,
  model TEXT NOT NULL,
  embedding BLOB NOT NULL CHECK(length(embedding)=1536)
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


SCHEMA_VERSION = 11
# v5 → v6 是纯加列，原地迁移（_ADDITIVE_MIGRATIONS）；更早的版本才整库重建。
_ADDITIVE_MIGRATIONS: dict[int, list[str]] = {
    10: ["ALTER TABLE kb_collections ADD COLUMN semantic_rerank INTEGER NOT NULL DEFAULT 0 CHECK(semantic_rerank IN (0, 1))"],
    9: ["ALTER TABLE kb_collections ADD COLUMN keyword_weight_percent INTEGER CHECK(keyword_weight_percent BETWEEN 0 AND 100)"],
    8: [
        "ALTER TABLE kb_documents ADD COLUMN index_stage TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE kb_documents ADD COLUMN processed_pages INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE kb_documents ADD COLUMN total_pages INTEGER NOT NULL DEFAULT 0",
    ],
    7: ["ALTER TABLE kb_collections ADD COLUMN retrieval_mode TEXT NOT NULL DEFAULT 'keyword'"],
    6: [
        "CREATE TABLE IF NOT EXISTS kb_platforms("
        " id INTEGER PRIMARY KEY, engine TEXT NOT NULL, name TEXT NOT NULL UNIQUE,"
        " config_json TEXT NOT NULL DEFAULT '{}', probe_ok INTEGER NOT NULL DEFAULT 0,"
        " probe_version TEXT NOT NULL DEFAULT '', probe_error TEXT NOT NULL DEFAULT '', probed_at TEXT,"
        " created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)",
        "ALTER TABLE kb_collections ADD COLUMN engine TEXT NOT NULL DEFAULT 'local'",
        "ALTER TABLE kb_collections ADD COLUMN platform_id INTEGER REFERENCES kb_platforms(id)",
        "ALTER TABLE kb_collections ADD COLUMN external_kb_id TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE kb_collections ADD COLUMN user_key TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE kb_documents ADD COLUMN external_doc_id TEXT NOT NULL DEFAULT ''",
    ],
    5: [
        "ALTER TABLE kb_collections ADD COLUMN auto_search INTEGER NOT NULL DEFAULT 1",
        "ALTER TABLE kb_collections ADD COLUMN agent_hint TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE kb_collections ADD COLUMN chunk_mode TEXT NOT NULL DEFAULT 'section'",
        "ALTER TABLE kb_collections ADD COLUMN user_dict TEXT NOT NULL DEFAULT ''",
    ],
}
# v1 → v2：去向量、FTS 加标题/小标题列；v2 → v3：去 bos 来源；v3 → v4：去按人分享、加市场安装/审核字段；
# v4 → v5：文档加网盘来源字段（source_type / source_path）。
# 不做原地迁移——都只在 226/54 跑过 alpha 数据，版本不等直接重建。
_ALL_TABLES = ("kb_chunks_fts", "kb_embeddings", "kb_chunks", "kb_documents", "kb_sources", "kb_installs", "kb_shares", "kb_collections", "kb_platforms", "kb_meta")
# FTS5 bm25() 各列权重：标题 > 小标题 > 正文。
_BM25_WEIGHTS = "3.0, 2.0, 1.0"


class KBStore:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._lock = threading.RLock()
        self._rollback_reserved: set[tuple[int | None, str]] = set()  # 正在回滚删除的远端库，见 reserve_remote_rollback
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
        if ver is not None and ver.isdigit() and int(ver) in _ADDITIVE_MIGRATIONS:
            cur = int(ver)
            while cur in _ADDITIVE_MIGRATIONS:
                logger.info("kb: kb.db schema v%d → v%d（加列，数据保留）", cur, cur + 1)
                # 连接是 isolation_level=None（自动提交），加列和版本号必须显式包成一个事务：
                # 中途断掉会留下「版本还是旧的、列已经加了一半」，之后每次启动都撞 duplicate column
                self._w.execute("BEGIN")
                try:
                    for stmt in _ADDITIVE_MIGRATIONS[cur]:
                        self._w.execute(stmt)
                    cur += 1
                    self._set_meta("schema_version", str(cur))
                    self._w.execute("COMMIT")
                except Exception:
                    self._w.execute("ROLLBACK")
                    raise
            if cur == SCHEMA_VERSION:
                return
            ver = str(cur)
        if ver is not None and ver.isdigit() and int(ver) > SCHEMA_VERSION:
            # 比本版本还新：多半是回滚了 bh 镜像。删库重建会把新版本的数据全丢，拒绝启动让人来处理。
            raise RuntimeError(f"kb.db schema v{ver} 比本版本支持的 v{SCHEMA_VERSION} 新，拒绝启动（请升级 bh 或备份后删除 kb.db）")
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
        self, *, owner_user_id: str | None, name: str, description: str = "", auto_search: bool = True,
        agent_hint: str = "", chunk_mode: str = "section", user_dict: str = "", retrieval_mode: str = "keyword",
        engine: str = "local", platform_id: int | None = None, external_kb_id: str = "",
        platform_snapshot: tuple[str, str] | None = None, keyword_weight_percent: int | None = None,
        semantic_rerank: bool = False,
    ) -> dict:
        """platform_snapshot=(config_json, created_at) 给了就在同一把写锁里核对平台还是那一个、配置没变，
        否则抛 PlatformChanged（远端库是在旧配置下建的，插了行也够不着）。"""
        now = _now()
        with self._lock:
            if platform_snapshot is not None:
                p = self._w.execute("SELECT config_json, created_at FROM kb_platforms WHERE id=?", (platform_id,)).fetchone()
                if not p or (p["config_json"], p["created_at"]) != tuple(platform_snapshot):
                    raise PlatformChanged("平台配置刚被修改，请重试")
            if external_kb_id and (platform_id, external_kb_id) in self._rollback_reserved:
                raise RemoteRollingBack("远端库正在被另一个请求回滚，请重试")
            cur = self._w.execute(
                "INSERT INTO kb_collections(owner_user_id,name,description,auto_search,agent_hint,chunk_mode,user_dict,"
                "engine,platform_id,external_kb_id,retrieval_mode,keyword_weight_percent,semantic_rerank,created_at,updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    owner_user_id, name.strip(), description, int(auto_search), agent_hint, chunk_mode, user_dict,
                    engine, platform_id, external_kb_id, retrieval_mode, keyword_weight_percent, int(semantic_rerank), now, now,
                ),
            )
        return self.get_collection(int(cur.lastrowid))  # type: ignore[arg-type]

    def get_collection(self, kb_id: int) -> dict | None:
        conn = self._read()
        try:
            row = conn.execute(
                "SELECT c.*, (SELECT p.name FROM kb_platforms p WHERE p.id=c.platform_id) AS platform_name"
                " FROM kb_collections c WHERE c.id=?",
                (kb_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            self._close_read(conn)

    def update_collection(self, kb_id: int, *, reindex: bool = False, **fields: Any) -> dict | None:
        """reindex=True 时把该库文档打回 pending，和设置更新同一个事务：改了切片方式 / 词典却没
        打回（中途断掉）会让旧切片永久留下，且重试同样的 PATCH 因为「值没变」不会再触发重建。"""
        allowed = {
            k: v for k, v in fields.items()
            if k in {
                "name", "description", "auto_search", "agent_hint", "chunk_mode", "user_dict",
                "external_kb_id", "retrieval_mode", "keyword_weight_percent", "semantic_rerank",
            }
            and (v is not None or k == "keyword_weight_percent")
        }
        if "auto_search" in allowed:
            allowed["auto_search"] = int(bool(allowed["auto_search"]))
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
            self._w.execute("BEGIN")
            try:
                self._w.execute(f"UPDATE kb_collections SET {sets} WHERE id=?", (*allowed.values(), kb_id))
                if reindex:
                    # 外部引擎的库：切片 / 词典是本地的事，改了也不重排（远端不会因此变）
                    self._w.execute(
                        "UPDATE kb_documents SET status='pending', error='', updated_at=?"
                        " WHERE kb_id=? AND local_path != '' AND status != 'source_missing'"
                        " AND (SELECT engine FROM kb_collections WHERE id=?) = 'local'",
                        (_now(), kb_id, kb_id),
                    )
                self._w.execute("COMMIT")
            except Exception:
                self._w.execute("ROLLBACK")
                raise
        return self.get_collection(kb_id)

    def delete_collection(self, kb_id: int) -> None:
        """级联删文档、切片、源文件（indexing 态的文件留给 worker 收尾）。"""
        with self._lock:
            pending_uploads = self._w.execute(
                "SELECT local_path, status, external_doc_id, content_hash FROM kb_documents WHERE kb_id=? AND local_path != ''",
                (kb_id,),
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

    def visible_kb_ids(self, user_id: str | None, *, admin: bool = False) -> list[int]:
        """可见（能读、能搜、能点开原文）= 自己的 + 无主的 + 已上架(public)。匿名（auth 关）：全部。
        pending 只有主人可见；管理员（admin=True）全部可见——审核前得能点开看文档。"""
        conn = self._read()
        try:
            if user_id is None or admin:
                rows = conn.execute("SELECT id FROM kb_collections").fetchall()
            else:
                rows = conn.execute(
                    "SELECT id FROM kb_collections WHERE owner_user_id=? OR owner_user_id IS NULL OR visibility='public'",
                    (user_id,),
                ).fetchall()
            return [int(r["id"]) for r in rows]
        finally:
            self._close_read(conn)

    def default_scope_kb_ids(self, user_id: str | None) -> list[int]:
        """对话里没 @ 时的默认检索范围 = 自己的 + 无主的 + 已安装且仍上架的，且 auto_search 开着。
        匿名（auth 关）：所有 auto_search 开着的库。"""
        conn = self._read()
        try:
            if user_id is None:
                rows = conn.execute("SELECT id FROM kb_collections WHERE auto_search=1").fetchall()
            else:
                rows = conn.execute(
                    "SELECT id FROM kb_collections WHERE ((owner_user_id=? OR owner_user_id IS NULL) AND auto_search=1)"
                    " OR (visibility='public' AND id IN (SELECT kb_id FROM kb_installs WHERE user_id=?))",
                    (user_id, user_id),
                ).fetchall()
            return [int(r["id"]) for r in rows]
        finally:
            self._close_read(conn)

    _LIST_SELECT = (
        "SELECT c.*, "
        "(SELECT COUNT(*) FROM kb_documents d WHERE d.kb_id=c.id) AS doc_count, "
        "(SELECT COUNT(*) FROM kb_documents d WHERE d.kb_id=c.id AND d.status='ready') AS ready_count, "
        "EXISTS(SELECT 1 FROM kb_installs i WHERE i.kb_id=c.id AND i.user_id=?) AS installed, "
        "(SELECT p.name FROM kb_platforms p WHERE p.id=c.platform_id) AS platform_name "
        "FROM kb_collections c"
    )

    def reserve_remote_rollback(self, platform_id: int, external_kb_id: str) -> bool:
        """建库插行失败要删刚建的远端库时先预留：和「有没有库引用它」的检查在同一把锁里，预留期间
        create_collection 不许认领这个远端 id（RemoteRollingBack）。没预留成（已被引用）返回 False。
        进程内存态就够：回滚和认领都在本进程，进程没了回滚也没了。"""
        with self._lock:
            ref = self._w.execute(
                "SELECT 1 FROM kb_collections WHERE platform_id=? AND external_kb_id=?", (platform_id, external_kb_id)
            ).fetchone()
            if ref:
                return False
            self._rollback_reserved.add((platform_id, external_kb_id))
            return True

    def release_remote_rollback(self, platform_id: int, external_kb_id: str) -> None:
        with self._lock:
            self._rollback_reserved.discard((platform_id, external_kb_id))

    def external_kb_referenced(self, platform_id: int, external_kb_id: str) -> bool:
        conn = self._read()
        try:
            return conn.execute(
                "SELECT 1 FROM kb_collections WHERE platform_id=? AND external_kb_id=?", (platform_id, external_kb_id)
            ).fetchone() is not None
        finally:
            self._close_read(conn)

    def collection_exists(self, owner_user_id: str | None, name: str) -> bool:
        conn = self._read()
        try:
            return conn.execute(
                "SELECT 1 FROM kb_collections WHERE COALESCE(owner_user_id,'')=? AND name=?", (owner_user_id or "", name.strip())
            ).fetchone() is not None
        finally:
            self._close_read(conn)

    def get_collections(self, kb_ids: Sequence[int]) -> list[dict]:
        if not kb_ids:
            return []
        conn = self._read()
        try:
            q = ",".join("?" * len(kb_ids))
            return [dict(r) for r in conn.execute(f"SELECT * FROM kb_collections WHERE id IN ({q})", list(kb_ids))]
        finally:
            self._close_read(conn)

    def list_collections(self, user_id: str | None, *, scope: str = "default") -> list[dict]:
        """scope：default=自己的+已安装（ba @ 联想用）；mine=自己的；installed；market=已上架；
        pending=待审（管理员）；all=可见的全部。"""
        conn = self._read()
        try:
            uid = user_id or ""
            if user_id is None:  # auth 关：没有"我"的概念，market/pending 照常按状态筛，其余全给
                where = {"market": "c.visibility='public'", "pending": "c.visibility='pending'"}.get(scope, "1=1")
                params: tuple = (uid,)
            else:
                where, params = {
                    "mine": ("(c.owner_user_id=? OR c.owner_user_id IS NULL)", (uid, uid)),
                    "installed": ("c.id IN (SELECT kb_id FROM kb_installs WHERE user_id=?) AND c.visibility='public'", (uid, uid)),
                    "market": ("c.visibility='public'", (uid,)),
                    "pending": ("c.visibility='pending'", (uid,)),
                    "all": ("(c.owner_user_id=? OR c.owner_user_id IS NULL OR c.visibility='public')", (uid, uid)),
                }.get(scope, (
                    "(c.owner_user_id=? OR c.owner_user_id IS NULL"
                    " OR (c.visibility='public' AND c.id IN (SELECT kb_id FROM kb_installs WHERE user_id=?)))",
                    (uid, uid, uid),
                ))
            rows = conn.execute(f"{self._LIST_SELECT} WHERE {where} ORDER BY c.updated_at DESC", params).fetchall()
            return [{**dict(r), "installed": bool(r["installed"])} for r in rows]
        finally:
            self._close_read(conn)

    def collection_view(self, kb_id: int, user_id: str | None) -> dict | None:
        """单库 + doc_count / ready_count / installed（详情页用）。"""
        conn = self._read()
        try:
            row = conn.execute(f"{self._LIST_SELECT} WHERE c.id=?", (user_id or "", kb_id)).fetchone()
            return {**dict(row), "installed": bool(row["installed"])} if row else None
        finally:
            self._close_read(conn)

    def can_edit(self, kb: dict, user_id: str | None) -> bool:
        return user_id is None or kb["owner_user_id"] is None or kb["owner_user_id"] == user_id

    # ------------------------------------------------------- market / review
    def set_visibility(
        self, kb_id: int, visibility: str, *, only_from: Sequence[str] = (), reviewed_by: str | None = None,
        reject_reason: str | None = None,
    ) -> bool:
        """状态机的唯一写入口。only_from 限制前置状态（不满足返回 False）；下架/撤回时清安装记录。"""
        with self._lock:
            sets = ["visibility=?", "updated_at=?"]
            params: list[Any] = [visibility, _now()]
            if reviewed_by is not None:
                sets += ["reviewed_by=?", "reviewed_at=?"]
                params += [reviewed_by, _now()]
            if reject_reason is not None:
                sets.append("reject_reason=?")
                params.append(reject_reason[:1000])
            sql = f"UPDATE kb_collections SET {', '.join(sets)} WHERE id=?"
            params.append(kb_id)
            if only_from:
                sql += f" AND visibility IN ({','.join('?' * len(only_from))})"
                params.extend(only_from)
            cur = self._w.execute(sql, params)
            if cur.rowcount and visibility != "public":
                self._w.execute("DELETE FROM kb_installs WHERE kb_id=?", (kb_id,))
            return cur.rowcount > 0

    def install(self, kb_id: int, user_id: str) -> bool:
        """只能装已上架的库；重复装幂等。"""
        with self._lock:
            row = self._w.execute("SELECT visibility FROM kb_collections WHERE id=?", (kb_id,)).fetchone()
            if not row or row["visibility"] != "public":
                return False
            self._w.execute(
                "INSERT OR IGNORE INTO kb_installs(kb_id,user_id,created_at) VALUES(?,?,?)", (kb_id, user_id, _now())
            )
            return True

    def uninstall(self, kb_id: int, user_id: str) -> None:
        with self._lock:
            self._w.execute("DELETE FROM kb_installs WHERE kb_id=? AND user_id=?", (kb_id, user_id))

    def reindex_kb(self, kb_id: int) -> int:
        """改了切片方式或词典后重建这个库：有源文件的文档打回 pending。

        正在 indexing 的也打回：worker 可能已经按旧设置切完了，放过它的话 CAS 照样通过、
        旧结果永久留下。打回后 status 不再是 indexing，worker 的 ``_still_claimed`` 失败、
        丢弃旧结果（文件仍被行引用、不会被删），下一轮按新设置重做。"""
        with self._lock:
            cur = self._w.execute(
                "UPDATE kb_documents SET status='pending', error='', updated_at=?"
                " WHERE kb_id=? AND local_path != '' AND status != 'source_missing'",
                (_now(), kb_id),
            )
            return cur.rowcount

    def kb_dict_words(self, kb_ids: Sequence[int]) -> tuple[str, ...]:
        """这些库的专有名词并集（检索用）。"""
        if not kb_ids:
            return ()
        conn = self._read()
        try:
            q = ",".join("?" * len(kb_ids))
            words: set[str] = set()
            for r in conn.execute(f"SELECT user_dict FROM kb_collections WHERE id IN ({q})", list(kb_ids)):
                words.update(dict_words(r["user_dict"]))
            return tuple(sorted(words))
        finally:
            self._close_read(conn)

    def reindex_all(self) -> int:
        """换分词或切片规则后全量重建：有源文件的**本地引擎**文档全部打回 pending（网盘里已不存在的除外，
        重建会让已删内容重新可搜）。外部引擎的切片在平台侧，本地分词 / 切片规则和它无关，不动；
        单份外部文档要重建走 reindex 接口（删远端再传）。"""
        with self._lock:
            cur = self._w.execute(
                "UPDATE kb_documents SET status='pending', error='', updated_at=?"
                " WHERE local_path != '' AND status NOT IN ('indexing', 'source_missing')"
                " AND kb_id IN (SELECT id FROM kb_collections WHERE engine='local')",
                (_now(),),
            )
            return cur.rowcount

    # ---------------------------------------------------------------- sources
    def add_source(self, kb_id: int, *, type: str = "upload") -> dict:
        with self._lock:
            cur = self._w.execute(
                "INSERT INTO kb_sources(kb_id,type,created_at) VALUES(?,?,?)", (kb_id, type, _now())
            )
        return self.get_source(int(cur.lastrowid))  # type: ignore[arg-type]

    def get_or_create_source(self, kb_id: int, type: str = "upload") -> dict:
        """取该库某类型的 source 行，没有就建——靠唯一约束 + ON CONFLICT 裁决并发。

        不能"先 list 再 add"：两个并发上传请求会双双查到"没有"然后各插一条。
        """
        with self._lock:
            self._w.execute(
                "INSERT INTO kb_sources(kb_id,type,created_at) VALUES(?,?,?) ON CONFLICT(kb_id, type) DO NOTHING",
                (kb_id, type, _now()),
            )
            row = self._w.execute("SELECT * FROM kb_sources WHERE kb_id=? AND type=?", (kb_id, type)).fetchone()
        return dict(row)

    def get_source(self, source_id: int) -> dict | None:
        conn = self._read()
        try:
            row = conn.execute("SELECT * FROM kb_sources WHERE id=?", (source_id,)).fetchone()
            return dict(row) if row else None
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
        local_path: str = "",
        content_hash: str = "",
        force: bool = False,
        source_type: str = "upload",
        source_path: str = "",
    ) -> tuple[int, bool]:
        """幂等：同 (source,path) 且 mtime+size 未变 → 不重排（返回 changed=False）；force 忽略此判定。"""
        with self._lock:
            row = self._w.execute(
                "SELECT id, mtime, size, status, local_path, external_doc_id, content_hash FROM kb_documents"
                " WHERE source_id=? AND path=?",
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
                    "UPDATE kb_documents SET title=?, mtime=?, size=?, local_path=?, content_hash=?,"
                    " source_type=?, source_path=?, status='pending', error='', updated_at=? WHERE id=?",
                    (title, mtime, size, local_path, content_hash, source_type, source_path, now, row["id"]),
                )
                # 旧源文件在**行更新成功之后**才删：反过来的话 UPDATE 失败（库满 / 进程退出）
                # 会留下一行指着已删文件的记录，唯一的重建来源就没了。indexing 态由 worker
                # 用自己 claim() 时拿到的快照兜底删除，这里不重复删；其余状态没人再引用旧文件，
                # 不删就永久泄漏磁盘。
                old_local = row["local_path"]
                if old_local and old_local != local_path and not _worker_held(row):
                    try:
                        Path(old_local).unlink(missing_ok=True)
                    except OSError:
                        pass
                return int(row["id"]), True
            cur = self._w.execute(
                "INSERT INTO kb_documents(kb_id,source_id,path,title,mtime,size,local_path,content_hash,"
                "source_type,source_path,status,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?)",
                (kb_id, source_id, path, title, mtime, size, local_path, content_hash, source_type, source_path, now),
            )
            return int(cur.lastrowid), True  # type: ignore[arg-type]

    def replace_document_source(
        self, doc_id: int, *, expect: dict, title: str, mtime: int, size: int, local_path: str
    ) -> bool:
        """网盘刷新：按 id + 刷新开始时看到的 (source_path, mtime, size) 条件更新，不是按 path upsert。

        条件：行还是刷新开始时那份 (source_path, mtime, size)，**或者**行上现在的 mtime 比这次拉到的
        更旧——两次刷新重叠时不管谁先提交，最终留下的是网盘上更新的那个版本。
        返回 False 调用方都要丢弃下载：文档在下载期间被删（不能以新行复活）；更新的版本已经写过
        （旧字节不能盖新的）；id 被 SQLite 复用给了新导入的文档（source_path 对不上）。"""
        with self._lock:
            row = self._w.execute(
                "SELECT local_path, status, external_doc_id, content_hash FROM kb_documents WHERE id=? AND source_type='bos'"
                " AND source_path=? AND ((mtime=? AND size=?) OR mtime < ?)",
                (doc_id, expect["source_path"], expect["mtime"], expect["size"], mtime),
            ).fetchone()
            if not row:
                return False
            old_local = row["local_path"]
            self._w.execute(
                "UPDATE kb_documents SET title=?, mtime=?, size=?, local_path=?, content_hash='',"
                " status='pending', error='', updated_at=? WHERE id=?",
                (title, mtime, size, local_path, _now(), doc_id),
            )
            if old_local and old_local != local_path and not _worker_held(row):
                try:
                    Path(old_local).unlink(missing_ok=True)
                except OSError:
                    pass
            return True

    def mark_source_missing(self, doc_id: int, *, expect: dict) -> bool:
        """网盘里没了 → source_missing，同样带刷新开始时的版本条件：一次重叠的旧刷新看到的 404
        不能把更新的刷新刚写进去的 pending 行打成 source_missing。
        indexing 态也照改：worker 收尾时的 CAS（_still_claimed 要求仍是 indexing）会失败、放弃写入，
        不会把已删内容标成 ready。"""
        with self._lock:
            cur = self._w.execute(
                "UPDATE kb_documents SET status='source_missing', error='网盘里已不存在', updated_at=?"
                " WHERE id=? AND source_type='bos' AND source_path=? AND mtime=? AND size=?",
                (_now(), doc_id, expect["source_path"], expect["mtime"], expect["size"]),
            )
            return cur.rowcount > 0

    def delete_document(self, doc_id: int, *, expect: dict | None = None) -> bool:
        """expect 给了就做 CAS：行上的远端 id / mtime / size / local_path 还和读到时一样才删（外部库：先删远端再删行，
        中间行可能被同名重传换成了新内容——远端 id 可能还没换；同一秒内同大小重传 mtime/size 也不变，local_path 每次上传都是新的）。"""
        with self._lock:
            row = self._w.execute(
                "SELECT id, local_path, status, external_doc_id, content_hash, mtime, size FROM kb_documents WHERE id=?",
                (doc_id,),
            ).fetchone()
            if not row:
                return False
            if expect is not None and (row["external_doc_id"], row["mtime"], row["size"], row["local_path"]) != (
                expect.get("external_doc_id") or "", expect["mtime"], expect["size"], expect.get("local_path") or ""
            ):
                return False
            self._w.execute("BEGIN")
            try:
                self._delete_doc_index(doc_id)
                self._w.execute("DELETE FROM kb_documents WHERE id=?", (doc_id,))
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
            if local_path and (force or not _worker_held(r)):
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

    def owner_total_bytes(self, user_id: str) -> int:
        """该用户名下所有库的源文件字节总和（配额用）。"""
        conn = self._read()
        try:
            row = conn.execute(
                "SELECT COALESCE(SUM(d.size), 0) AS n FROM kb_documents d JOIN kb_collections c ON c.id=d.kb_id"
                " WHERE c.owner_user_id=? AND d.local_path != ''",
                (user_id,),
            ).fetchone()
            return int(row["n"])
        finally:
            self._close_read(conn)

    def document_size_by_path(self, source_id: int, path: str) -> int:
        """同 (source, path) 已有文档的字节数（配额：替换只算差额）；没有就是 0。"""
        conn = self._read()
        try:
            row = conn.execute(
                "SELECT size FROM kb_documents WHERE source_id=? AND path=? AND local_path != ''", (source_id, path)
            ).fetchone()
            return int(row["size"]) if row else 0
        finally:
            self._close_read(conn)

    def set_external_doc_id(
        self, external_doc_id: str, *, snapshot: dict, status: str | None = None, content_hash: str = "",
    ) -> bool:
        """上传到外部平台后回填远端 id + 这份内容的 hash；status 给了就一起改（同一条 UPDATE，崩溃不会留半截）。

        CAS：只在行仍是 claim() 时的那个版本（indexing 且 mtime/size/updated_at 都未变——updated_at 是 claim 那一刻
        写的，同一秒同大小重传再被 claim 也会换一个）时写——上传期间文档被删、被同名重传换掉、或 id 被新行复用，
        这个远端 id 都不该落上去。返回 False 表示没写成，调用方该删远端那份。
        content_hash 和 id 一起写，(id, hash) 成对才算「远端这份就是本地这份」；换内容的路径会把 hash 清空。"""
        sets, args = ["external_doc_id=?", "content_hash=?"], [external_doc_id, content_hash]
        if status is not None:
            sets += ["status=?", "error=''"]
            args.append(status)
        with self._lock:
            cur = self._w.execute(
                f"UPDATE kb_documents SET {', '.join(sets)}, updated_at=?"
                " WHERE id=? AND status='indexing' AND mtime=? AND size=? AND updated_at=?",
                (*args, _now(), snapshot["id"], snapshot["mtime"], snapshot["size"], snapshot["updated_at"]),
            )
            return cur.rowcount > 0

    def finish_external(self, doc_id: int, status: str, error: str, *, external_doc_id: str, content_hash: str) -> bool:
        """巡检拿到平台侧终态后落状态；CAS：行上的远端 id 和 hash 还是问的那一份才写（问的期间可能已换内容重传）。"""
        with self._lock:
            cur = self._w.execute(
                "UPDATE kb_documents SET status=?, error=?, updated_at=?"
                " WHERE id=? AND status='indexing' AND external_doc_id=? AND content_hash=?",
                (status, error[:2000], _now(), doc_id, external_doc_id, content_hash),
            )
            return cur.rowcount > 0

    def reset_for_reindex(self, doc_id: int, *, expect: dict | None = None) -> bool:
        """外部引擎重建索引：清远端 id + 打回 pending，同一条 UPDATE。expect 给了做 CAS（同 delete_document）：
        删远端期间行被同名重传换了内容 / 远端 id，就别把新的清掉重排一遍。"""
        where, args = "id=?", [doc_id]
        if expect is not None:
            # 连 status / updated_at 一起比：删远端期间网盘刷新发现源没了会标 source_missing，那就不能再把它排回去
            where += " AND external_doc_id=? AND mtime=? AND size=? AND local_path=? AND status=? AND updated_at=?"
            args += [
                expect.get("external_doc_id") or "", expect["mtime"], expect["size"], expect.get("local_path") or "",
                expect["status"], expect["updated_at"],
            ]
        with self._lock:
            cur = self._w.execute(
                f"UPDATE kb_documents SET external_doc_id='', status='pending', error='', updated_at=? WHERE {where}",
                (_now(), *args),
            )
            return cur.rowcount > 0

    def ready_external_docs(self, kb_ids: Sequence[int], *, doc_ids: Sequence[int] | None = None, path_prefix: str = "") -> list[dict]:
        """外部检索的白名单：这些库里 ready 且已有远端 id 的文档行（id, kb_id, title, path, external_doc_id, kb_name）。"""
        if not kb_ids:
            return []
        q = ",".join("?" * len(kb_ids))
        sql = (
            "SELECT d.id, d.kb_id, d.title, d.path, d.external_doc_id, c.name AS kb_name, c.external_kb_id"
            f" FROM kb_documents d JOIN kb_collections c ON c.id=d.kb_id WHERE d.kb_id IN ({q})"
            " AND d.status='ready' AND d.external_doc_id != ''"
        )
        args: list[Any] = list(kb_ids)
        if doc_ids:
            sql += f" AND d.id IN ({','.join('?' * len(doc_ids))})"
            args += list(doc_ids)
        if path_prefix:
            sql += " AND substr(d.path, 1, ?) = ?"  # 和本地检索同一写法，不走 LIKE 转义
            args += [len(path_prefix), path_prefix]
        conn = self._read()
        try:
            return [dict(r) for r in conn.execute(sql, args)]
        finally:
            self._close_read(conn)

    def find_document_by_external_id(self, kb_id: int, external_doc_id: str) -> dict | None:
        """幂等规则用：平台按 MD5 去重返回已有远端 id 时，看同库有没有别的行已经映射到它。
        只算 (id, hash) 成对的行：换了内容 hash 被清空的行，旧远端 id 已经不代表它了。"""
        conn = self._read()
        try:
            row = conn.execute(
                "SELECT * FROM kb_documents WHERE kb_id=? AND external_doc_id=? AND content_hash != '' LIMIT 1",
                (kb_id, external_doc_id),
            ).fetchone()
            return dict(row) if row else None
        finally:
            self._close_read(conn)

    def list_external_indexing(self, limit: int = 200) -> list[dict]:
        """状态巡检用：外部引擎、已传到平台、还在 indexing 的文档（带库的引擎和平台 id）。
        「已传到平台」= external_doc_id 和 content_hash 都非空（回填时成对写）；同名重传 / 网盘刷新会把
        content_hash 清空，那时旧远端 id 就不再代表本地这份内容，worker 重传前不归巡检管。
        limit 是**每个平台（+库级 key）各取**最老的 limit 份：一个平台积压几百份不该把别的平台挤出这一轮。"""
        conn = self._read()
        try:
            rows = conn.execute(
                "SELECT * FROM ("
                " SELECT d.*, c.engine, c.platform_id, c.external_kb_id, c.user_key,"
                "  ROW_NUMBER() OVER (PARTITION BY c.platform_id, c.user_key ORDER BY d.updated_at) AS rn"
                " FROM kb_documents d JOIN kb_collections c ON c.id=d.kb_id"
                " WHERE c.engine != 'local' AND d.status='indexing' AND d.external_doc_id != '' AND d.content_hash != ''"
                ") WHERE rn <= ? ORDER BY updated_at",
                (limit,),
            ).fetchall()
            return [{k: v for k, v in dict(r).items() if k != "rn"} for r in rows]
        finally:
            self._close_read(conn)

    # ---------------------------------------------------------------- platforms
    def create_platform(self, *, engine: str, name: str, config_json: str, created_by: str) -> dict:
        name = name.strip()
        if not name:
            raise ValueError("平台名不能为空")
        now = _now()
        with self._lock:
            cur = self._w.execute(
                "INSERT INTO kb_platforms(engine,name,config_json,created_by,created_at,updated_at) VALUES(?,?,?,?,?,?)",
                (engine, name, config_json, created_by, now, now),
            )
        return self.get_platform(int(cur.lastrowid))  # type: ignore[arg-type,return-value]

    def get_platform(self, platform_id: int) -> dict | None:
        conn = self._read()
        try:
            row = conn.execute(
                "SELECT p.*, (SELECT COUNT(*) FROM kb_collections c WHERE c.platform_id=p.id) AS kb_count"
                " FROM kb_platforms p WHERE p.id=?",
                (platform_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            self._close_read(conn)

    def list_platforms(self) -> list[dict]:
        conn = self._read()
        try:
            return [
                dict(r) for r in conn.execute(
                    "SELECT p.*, (SELECT COUNT(*) FROM kb_collections c WHERE c.platform_id=p.id) AS kb_count"
                    " FROM kb_platforms p ORDER BY p.id"
                )
            ]
        finally:
            self._close_read(conn)

    def update_platform(
        self, platform_id: int, *, only_if_config: str | None = None, only_if_created_at: str | None = None,
        only_if_unreferenced: bool = False, **fields: Any,
    ) -> dict | None:
        """only_if_config 给了就只在 config_json 仍等于它时写（探测跑了几十秒，期间配置可能被改）；
        only_if_created_at 一起给，防止探测期间平台被删又新建、INTEGER PRIMARY KEY 复用了同一个 id。
        only_if_unreferenced：只在没有库引用时写（改身份字段用）——检查和写在同一条 UPDATE 里，和建库的
        INSERT 共用同一把写锁，不会有「查完没引用、写之前有人建了库」的缝。没写成返回 None。"""
        allowed = {
            k: v for k, v in fields.items()
            if k in {"name", "config_json", "probe_ok", "probe_version", "probe_error", "probed_at"} and v is not None
        }
        if not allowed:
            return self.get_platform(platform_id)
        if "name" in allowed:
            allowed["name"] = str(allowed["name"]).strip()
            if not allowed["name"]:
                raise ValueError("平台名不能为空")
        if "probe_ok" in allowed:
            allowed["probe_ok"] = int(bool(allowed["probe_ok"]))
        allowed["updated_at"] = _now()
        sets = ", ".join(f"{k}=?" for k in allowed)
        where, args = "id=?", [platform_id]
        if only_if_config is not None:
            where += " AND config_json=?"
            args.append(only_if_config)
        if only_if_created_at is not None:
            where += " AND created_at=?"
            args.append(only_if_created_at)
        if only_if_unreferenced:
            where += " AND NOT EXISTS(SELECT 1 FROM kb_collections c WHERE c.platform_id=kb_platforms.id)"
        with self._lock:
            cur = self._w.execute(f"UPDATE kb_platforms SET {sets} WHERE {where}", (*allowed.values(), *args))
            if cur.rowcount == 0:
                return None
        return self.get_platform(platform_id)

    def platform_kb_count(self, platform_id: int) -> int:
        conn = self._read()
        try:
            return int(conn.execute("SELECT COUNT(*) AS n FROM kb_collections WHERE platform_id=?", (platform_id,)).fetchone()["n"])
        finally:
            self._close_read(conn)

    def delete_platform(self, platform_id: int, *, expect_created_at: str | None = None) -> bool:
        """有库引用时拒绝（返回 False），不做级联：外部库的远端数据不能被删平台顺手带走。
        expect_created_at 给了就只删读到时的那一代（id 可能被删后新建的平台复用）。"""
        with self._lock:
            n = self._w.execute("SELECT COUNT(*) AS n FROM kb_collections WHERE platform_id=?", (platform_id,)).fetchone()["n"]
            if n:
                return False
            if expect_created_at is not None:
                cur = self._w.execute("DELETE FROM kb_platforms WHERE id=? AND created_at=?", (platform_id, expect_created_at))
            else:
                cur = self._w.execute("DELETE FROM kb_platforms WHERE id=?", (platform_id,))
            return cur.rowcount > 0

    def list_bos_documents(self, kb_id: int) -> list[dict]:
        conn = self._read()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM kb_documents WHERE kb_id=? AND source_type='bos' ORDER BY id", (kb_id,)
            )]
        finally:
            self._close_read(conn)

    def status_counts(self, kb_id: int) -> dict[str, int]:
        conn = self._read()
        try:
            out = {"pending": 0, "indexing": 0, "ready": 0, "failed": 0, "source_missing": 0}
            for r in conn.execute("SELECT status, COUNT(*) AS n FROM kb_documents WHERE kb_id=? GROUP BY status", (kb_id,)):
                out[r["status"]] = int(r["n"])
            return out
        finally:
            self._close_read(conn)

    def claim(self, doc_id: int) -> dict | None:
        """pending → indexing（原子）。返回快照（含 mtime/size/updated_at）供完成时 CAS；已被别人改走返回 None。"""
        with self._lock:
            cur = self._w.execute(
                "UPDATE kb_documents SET status='indexing', index_stage='', processed_pages=0, total_pages=0,"
                " updated_at=? WHERE id=? AND status='pending'",
                (_now(), doc_id),
            )
            if cur.rowcount == 0:
                return None
            row = self._w.execute("SELECT * FROM kb_documents WHERE id=?", (doc_id,)).fetchone()
            return dict(row) if row else None

    def _still_claimed(self, snap: dict) -> bool:
        row = self._w.execute("SELECT status, mtime, size FROM kb_documents WHERE id=?", (snap["id"],)).fetchone()
        return bool(row and row["status"] == "indexing" and row["mtime"] == snap["mtime"] and row["size"] == snap["size"])

    def set_index_progress(self, snapshot: dict, stage: str, completed: int, total: int) -> bool:
        """仅本轮 claim 写进度；不改 updated_at，以免文档分页顺序随每页识别跳动。"""
        with self._lock:
            cur = self._w.execute(
                "UPDATE kb_documents SET index_stage=?, processed_pages=?, total_pages=?"
                " WHERE id=? AND status='indexing' AND updated_at=?",
                (stage, completed, total, snapshot["id"], snapshot["updated_at"]),
            )
            return cur.rowcount > 0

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
            # 已经传到外部平台的（远端 id 和 content_hash 成对）不算卡住：平台那边还在解析，交给状态巡检。
            # 只有 id 没有 hash 的是「换了内容、旧 id 还没作废」，worker 得重新拿到它去删旧传新。
            cur = self._w.execute(
                "UPDATE kb_documents SET status='pending' WHERE status='indexing'"
                " AND (external_doc_id='' OR content_hash='')"
            )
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
        embeddings: Sequence[bytes] | None = None,
    ) -> bool:
        """一份文档的切片整体替换：删旧 + 插新在**一个事务**里（读者要么看到旧的、要么看到新的）。

        snapshot 给了就做 CAS：文档在索引期间又被新事件改回 pending / 换了 mtime → 放弃写入返回 False，
        让下一轮拿新内容重做（避免旧内容覆盖新内容）。"""
        if embeddings is not None and len(embeddings) != len(chunks):
            raise ValueError("切片和向量数量不一致")
        with self._lock:
            self._w.execute("BEGIN IMMEDIATE")
            try:
                if snapshot is not None and not self._still_claimed(snapshot):
                    self._w.execute("ROLLBACK")
                    return False
                row = self._w.execute("SELECT title FROM kb_documents WHERE id=?", (doc_id,)).fetchone()
                kb_row = self._w.execute("SELECT user_dict FROM kb_collections WHERE id=?", (kb_id,)).fetchone()
                words = dict_words(kb_row["user_dict"]) if kb_row else ()
                title_tokens = tokenize(row["title"] if row else "", words)
                self._delete_doc_index(doc_id)
                for index, ch in enumerate(chunks):
                    cur = self._w.execute(
                        "INSERT INTO kb_chunks(kb_id,doc_id,ord,text,tokens,title_tokens,heading_tokens,meta_json)"
                        " VALUES(?,?,?,?,?,?,?,?)",
                        (
                            kb_id, doc_id, ch.ord, ch.text, tokenize(ch.text, words), title_tokens,
                            tokenize(str(ch.meta.get("heading") or ""), words), json.dumps(ch.meta, ensure_ascii=False),
                        ),
                    )
                    if embeddings is not None:
                        from .embedding import MODEL_ID

                        self._w.execute(
                            "INSERT INTO kb_embeddings(chunk_id,model,embedding) VALUES(?,?,?)",
                            (cur.lastrowid, MODEL_ID, embeddings[index]),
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
        self, *, kb_ids: Sequence[int], query: str, top_k: int = 8, candidates: int = 0,
        doc_ids: Sequence[int] | None = None, path_prefix: str = "", rerank: bool | None = None,
    ) -> list[Hit]:
        if not kb_ids or not query.strip():
            return []
        conn = self._read()
        marks = ",".join("?" * len(kb_ids))
        smart_settings = {r["id"]: r for r in conn.execute(
            f"SELECT id, keyword_weight_percent, semantic_rerank FROM kb_collections WHERE id IN ({marks})"
            " AND engine='local' AND retrieval_mode='smart'", kb_ids
        )}
        smart_weights = {kb_id: row["keyword_weight_percent"] for kb_id, row in smart_settings.items()}
        limit = max(top_k * 4, 30) if smart_weights else top_k
        lexical = self._keyword_search(
            kb_ids=[kb_id for kb_id in kb_ids if smart_weights.get(kb_id) != 0],
            query=query, top_k=limit, candidates=candidates,
            doc_ids=doc_ids, path_prefix=path_prefix,
        )
        if not smart_weights:
            return lexical[:top_k]

        vector_ids = [kb_id for kb_id, weight in smart_weights.items() if weight != 100]
        semantic = []
        vector = None
        if vector_ids:
            from .embedding import get_embedder

            vector = get_embedder().encode([query], query=True)[0]
            semantic = self._vector_search(vector_ids, vector, limit, doc_ids=doc_ids, path_prefix=path_prefix)
        # 按库加权。用 50% 作为单位权重，等权时保持原有 RRF 分数。
        scores: dict[int | str, float] = {}
        hits: dict[int | str, Hit] = {}
        for ranked, is_keyword in ((lexical, True), (semantic, False)):
            for rank, hit in enumerate(ranked, 1):
                percent = smart_weights.get(hit.kb_id)
                if percent is None:
                    percent = 50
                weight = percent if is_keyword else 100 - percent
                hits.setdefault(hit.chunk_id, hit)
                scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + (weight / 50) / (60 + rank)
        ordered = sorted(hits, key=lambda key: scores[key], reverse=True)
        rerank_ids = {
            kb_id for kb_id in vector_ids if rerank or (rerank is None and smart_settings[kb_id]["semantic_rerank"])
        }
        if rerank_ids and vector is not None:
            window = ordered[:12]
            eligible = {key for key in window if hits[key].kb_id in rerank_ids}
            similarities = {hit.chunk_id: hit.score for hit in semantic if hit.chunk_id in eligible}
            missing = [key for key in window if key in eligible and key not in similarities]
            similarities.update(self._candidate_similarities(missing, vector))
            ranked = iter(sorted((key for key in window if key in similarities), key=similarities.__getitem__, reverse=True))
            # 无向量的候选留在原位，返回分数仍是 RRF 召回分。
            ordered[:len(window)] = [next(ranked) if key in similarities else key for key in window]
        result = []
        for key in ordered[:top_k]:
            hit = hits[key]
            hit.score = scores[key]
            result.append(hit)
        return result

    def _candidate_similarities(self, chunk_ids: Sequence[int | str], vector: bytes) -> dict[int, float]:
        if not chunk_ids:
            return {}
        from .embedding import MODEL_ID

        # _vector_search 已在当前线程的读连接上加载 sqlite-vec。
        marks = ",".join("?" * len(chunk_ids))
        rows = self._read().execute(
            "SELECT chunk_id, 1 - vec_distance_cosine(embedding, ?) AS similarity"
            f" FROM kb_embeddings WHERE model=? AND chunk_id IN ({marks})",
            (vector, MODEL_ID, *chunk_ids),
        )
        return {row["chunk_id"]: row["similarity"] for row in rows}

    def _vector_search(self, kb_ids, vector, top_k, *, doc_ids=None, path_prefix="") -> list[Hit]:
        import sqlite_vec
        from .embedding import MODEL_ID

        conn = self._read()
        conn.enable_load_extension(True)
        try:
            sqlite_vec.load(conn)
        finally:
            conn.enable_load_extension(False)
        where = [f"ch.kb_id IN ({','.join('?' * len(kb_ids))})", "d.status='ready'", "v.model=?"]
        params: list[Any] = [*kb_ids, MODEL_ID]
        if doc_ids:
            where.append(f"d.id IN ({','.join('?' * len(doc_ids))})")
            params.extend(doc_ids)
        if path_prefix:
            where.append("substr(d.path,1,?)=?")
            params.extend((len(path_prefix), path_prefix))
        rows = conn.execute(
            "SELECT ch.id,ch.kb_id,ch.doc_id,ch.text,ch.meta_json,d.title,d.path,c.name AS kb_name,"
            " vec_distance_cosine(v.embedding,?) AS distance FROM kb_embeddings v"
            " JOIN kb_chunks ch ON ch.id=v.chunk_id JOIN kb_documents d ON d.id=ch.doc_id"
            " JOIN kb_collections c ON c.id=ch.kb_id WHERE " + " AND ".join(where) +
            " ORDER BY distance LIMIT ?", (vector, *params, top_k),
        ).fetchall()
        return [Hit(
            chunk_id=r["id"], kb_id=r["kb_id"], kb_name=r["kb_name"], doc_id=r["doc_id"],
            title=r["title"], path=r["path"], text=r["text"], meta=json.loads(r["meta_json"]),
            score=1 - r["distance"],
        ) for r in rows]

    def _keyword_search(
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
        fq = fts_query(query, self.kb_dict_words(kb_ids))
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
                f" bm25(kb_chunks_fts, {_BM25_WEIGHTS}) AS s"
                f" FROM kb_chunks_fts JOIN kb_chunks ch ON ch.id = kb_chunks_fts.rowid"
                f" JOIN kb_documents d ON d.id = ch.doc_id JOIN kb_collections c ON c.id = ch.kb_id"
                f" WHERE kb_chunks_fts MATCH ? AND ch.kb_id IN ({q}) AND d.status='ready'{extra_sql}"
                f" ORDER BY CASE WHEN bm25(kb_chunks_fts, 0.0, 2.0, 1.0) = 0"
                f" AND length(ch.text) < 120 AND EXISTS ("
                f" SELECT 1 FROM kb_chunks body WHERE body.doc_id=ch.doc_id AND length(body.text)>=120"
                f" ) THEN 1 ELSE 0 END, s LIMIT ?",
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
                )
                for r in rows
            ]
        finally:
            self._close_read(conn)

    def list_chunks(
        self, doc_id: int, *, page: int | None = None, limit: int = 200, offset: int = 0
    ) -> tuple[list[dict], int]:
        """一份文档的切片（预览页按页展示、高亮用），分页；返回 (rows, total)。

        50MB 的文本文件能切出几万块，一次全给会把 API 进程和浏览器一起拖死，所以强制分页；
        page 过滤下推到 SQL（json_extract），不在 Python 里逐条筛。
        """
        conn = self._read()
        try:
            where = "doc_id=?"
            params: list[Any] = [doc_id]
            if page is not None:
                where += " AND json_extract(meta_json, '$.page') = ?"
                params.append(page)
            total = int(conn.execute(f"SELECT COUNT(*) AS n FROM kb_chunks WHERE {where}", params).fetchone()["n"])
            rows = conn.execute(
                f"SELECT id, ord, text, meta_json FROM kb_chunks WHERE {where} ORDER BY ord LIMIT ? OFFSET ?",
                (*params, limit, offset),
            ).fetchall()
            out = [
                {"id": int(r["id"]), "ord": int(r["ord"]), "text": r["text"], "meta": json.loads(r["meta_json"] or "{}")}
                for r in rows
            ]
            return out, total
        finally:
            self._close_read(conn)

    def close(self) -> None:
        with self._lock:
            self._w.close()

"""数据架构「代」(generation) 标记 + 启动状态机 + 迁移链。

教训背景：V1（文件系统）→ V2（Gitea）这次重构，旧版**没有在任何地方盖一个
"我是第几代数据"的戳**，导致 V2 程序打开 V1 数据时是瞎的——既不知道旁边有旧
数据、也无从自动迁移。本模块种下这个戳，让 V2→V3 及以后的升级自动化。

关键区分（别和应用版本号混淆）：
  - 应用版本(release)  : 0.3.11、每次发版都变、pyproject.toml / git tag
  - 数据架构代(generation): V1/V2/V3、**仅在破坏性数据迁移时 +1**、存这里

存储选型：放 DB（auth.db.schema_meta）而非文件——
  1. 原子性：代号 +1 与迁移的 DB 改动可放进同一事务，崩溃不会"戳跳了但没迁完"。
  2. 跟数据同生共死：备份/还原 auth.db 时代号自动跟着走，语义正确。
  3. 与 Alembic（alembic_version 表）一致。generation 是粗门控（管文件系统↔Gitea
     这种 Alembic 看不见的代际变更），Alembic 管一代之内的 DB schema 微调。
两种 runtime mode 都无条件开 auth.db（main.py 在 mode 判断之前 configure_user_db），
所以放这里在 gitea / local 下都读得到。
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

# 当前代码期望的数据架构代。重构到 Gitea 后即 V2。
# 将来再做破坏性数据迁移时把这个 +1，并在 MIGRATIONS 注册对应迁移函数。
CURRENT_GENERATION = 2


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------------- #
# schema_meta：单行表，存当前数据架构代
# --------------------------------------------------------------------------- #
def ensure_schema_meta_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_meta (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            data_generation INTEGER NOT NULL,
            stamped_at TEXT NOT NULL,
            app_version TEXT
        )
        """
    )
    conn.commit()


def read_generation(conn: sqlite3.Connection) -> int | None:
    """返回已盖的代号；从未盖过返回 None。"""
    row = conn.execute(
        "SELECT data_generation FROM schema_meta WHERE id = 1"
    ).fetchone()
    return int(row[0]) if row else None


def stamp_generation(
    conn: sqlite3.Connection,
    generation: int,
    *,
    app_version: str | None = None,
    commit: bool = True,
) -> None:
    """把代号写成 `generation`（UPSERT 单行）。

    迁移成功后调用——务必在迁移的 DB 改动**之后**、同一事务里调（commit=False
    时由调用方统一提交），保证原子性。
    """
    conn.execute(
        """
        INSERT INTO schema_meta (id, data_generation, stamped_at, app_version)
        VALUES (1, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            data_generation = excluded.data_generation,
            stamped_at = excluded.stamped_at,
            app_version = excluded.app_version
        """,
        (generation, _now_iso(), app_version),
    )
    if commit:
        conn.commit()


# --------------------------------------------------------------------------- #
# 迁移链：注册表 + 顺序执行
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Migration:
    """一跳代际迁移。fn(conn) 跑完 DB 侧改动；代号提升由 run_migration_chain 统一管。

    注意：涉及 Gitea 这类非事务外部写的迁移，fn 内部要配合 migration_ledger 做
    逐项断点续跑；代号在 fn 返回（即该代全部 done）后才提升。
    """

    frm: int
    to: int
    fn: Callable[[sqlite3.Connection], None]
    description: str = ""


# 将来加 V3 只需在这里注册一行：
#   Migration(frm=2, to=3, fn=migrate_v2_to_v3, description="..."),
MIGRATIONS: list[Migration] = []


def _migration_for(gen: int) -> Migration | None:
    for m in MIGRATIONS:
        if m.frm == gen:
            return m
    return None


class DowngradeError(RuntimeError):
    """数据代号比代码期望的还新——拒绝启动，别让老程序糟蹋新数据。"""


def run_migration_chain(
    conn: sqlite3.Connection,
    *,
    target: int = CURRENT_GENERATION,
    app_version: str | None = None,
) -> int:
    """把数据从当前代逐跳迁到 `target`，返回最终代号。

    - gen == target：正常，no-op。
    - gen <  target：依次找 frm==gen 的迁移跑，成功后盖到 to，继续。
    - gen >  target：抛 DowngradeError。
    缺迁移函数（链断了）也抛错——宁可不启动也别静默跳过。
    """
    gen = read_generation(conn)
    if gen is None:
        # 没盖过戳的不该走这里——应先经 classify_and_stamp 分类盖戳。
        raise RuntimeError("run_migration_chain 前必须先 classify_and_stamp 盖初始代号")

    if gen > target:
        raise DowngradeError(
            f"数据代号 {gen} 比代码期望 {target} 新，拒绝启动（疑似镜像降级）"
        )

    while gen < target:
        m = _migration_for(gen)
        if m is None:
            raise RuntimeError(
                f"缺少从代 {gen} 出发的迁移函数，迁移链在 {gen}→{target} 断裂"
            )
        logger.info("运行数据迁移 V%d→V%d: %s", m.frm, m.to, m.description or "")
        # fn 内部完成 DB 侧改动（不要自己 commit 代号）；这里统一在同事务盖代号。
        m.fn(conn)
        stamp_generation(conn, m.to, app_version=app_version, commit=True)
        gen = m.to
        logger.info("数据代号已提升到 V%d", gen)

    return gen


# --------------------------------------------------------------------------- #
# 首启分类盖戳：把"没有戳"的库判定成 V1 / V2 / 全新，并盖上初始代号
# --------------------------------------------------------------------------- #
def looks_like_v2(conn: sqlite3.Connection) -> bool:
    """auth.db 有 V2 才会有的列（oauth_accounts.gitea_username）→ 已是 V2 形态。"""
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(oauth_accounts)")}
    except sqlite3.Error:
        return False
    return "gitea_username" in cols


def precheck_downgrade(auth_db_path: str) -> None:
    """**在任何 schema 写入之前**只读检查:数据代号比代码新就抛 DowngradeError。

    必须在 configure_user_db / init_db（会 CREATE TABLE / create_all）之前调用，否则
    老程序会在抛错前先动新库的 schema，fail-closed 形同虚设（Codex P2）。
    全新库 / 无 schema_meta 表 → 静默放行，交给后续正常盖戳流程。
    """
    import os

    if not os.path.exists(auth_db_path):
        return
    try:
        conn = sqlite3.connect(f"file:{auth_db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return
    try:
        row = conn.execute("SELECT data_generation FROM schema_meta WHERE id = 1").fetchone()
    except sqlite3.Error:
        return  # 没有 schema_meta 表（老库/全新）——放行
    finally:
        conn.close()
    if row and int(row[0]) > CURRENT_GENERATION:
        raise DowngradeError(
            f"数据代号 V{row[0]} 比本程序期望 V{CURRENT_GENERATION} 新，拒绝启动"
            "（疑似用旧镜像启动了新数据）"
        )


def run_startup_generation(
    auth_db_path: str,
    *,
    legacy_present: bool,
    app_version: str | None = None,
) -> int:
    """启动期入口：打开 auth.db，建表、分类盖戳、跑迁移链到当前代，返回最终代号。

    用独立短连接（auth.db 是 WAL，与 UserDB 连接并存无碍），跑完即关。
    DowngradeError 向上抛——让启动失败，别让老程序写新数据。
    """
    conn = sqlite3.connect(auth_db_path, timeout=10)
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        ensure_schema_meta_table(conn)
        ensure_ledger_table_imported(conn)
        classify_and_stamp(conn, legacy_present=legacy_present, app_version=app_version)
        return run_migration_chain(conn, app_version=app_version)
    finally:
        conn.close()


def ensure_ledger_table_imported(conn: sqlite3.Connection) -> None:
    # 延迟导入避免循环：ledger 只依赖 sqlite3。
    from .ledger import ensure_ledger_table

    ensure_ledger_table(conn)


def classify_and_stamp(
    conn: sqlite3.Connection,
    *,
    legacy_present: bool,
    app_version: str | None = None,
) -> int:
    """库里没有代号戳时，分类并盖初始代号；已有戳则原样返回。

    - 已有戳            → 返回该代号（不动）。
    - 检测到 legacy 旧数据 → 这是一份等待迁移的 V1 数据源，但**本机 DB 本身**是
      全新 V2（auth.db 是新建的）；盖 V2，旧数据的迁移交给扫描器/迁移面板按需做。
      （V1→V2 这一跳没有戳可依，只能靠扫描器启发式，是最后一次"瞎跳"。）
    - 已是 V2 形态        → 补盖 V2（如已在跑的 45/48 首次升级到带本机制的镜像）。
    - 全新空库           → 盖当前代。
    返回盖好的代号。
    """
    ensure_schema_meta_table(conn)
    existing = read_generation(conn)
    if existing is not None:
        return existing

    # 本机 auth.db 永远是 V2 schema（UserDB 建表即新形态）。代号描述的是**本机数据
    # 契约**，所以这里统一盖 CURRENT_GENERATION；legacy 旧数据是另一份待迁来源，
    # 由迁移面板处理，不影响本机代号。
    gen = CURRENT_GENERATION
    stamp_generation(conn, gen, app_version=app_version, commit=True)
    if legacy_present:
        logger.info(
            "首次盖数据代号 V%d；检测到 legacy 旧数据源，迁移入口已可用", gen
        )
    elif looks_like_v2(conn):
        logger.info("首次盖数据代号 V%d（已是 V2 形态，补戳）", gen)
    else:
        logger.info("首次盖数据代号 V%d（全新部署）", gen)
    return gen

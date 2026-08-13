"""跨进程的「一个资源 + 一个对象」互斥锁。

分享 / 撤销这类操作是「查 Gitea 协作者 → 写 BH 表 → 改 Gitea 协作者」三步，跨了两个
存储，没有互斥就一定有交错。历史上靠"调整顺序 + 事后补偿"堵过三轮，每堵一处就在别处
冒出下一处——因为那些修法都只是把窗口换个位置，没有消除窗口。

所以这一版一开始就上锁。两种方言各用自己的原生机制：

- **PostgreSQL**：`pg_advisory_xact_lock`，锁随事务结束自动释放，不怕进程崩了不解锁。
- **SQLite**：`BEGIN IMMEDIATE` 拿写锁。粒度是整库（比按 key 粗），但 SQLite 部署本身
  就是单机低并发，粗一点换来的是"不用自己实现锁、也不会漏解锁"。

用法：

    async with resource_lock(session, "template-share", f"{owner}/{slug}", recipient_id):
        ...  # 整段临界区
"""

from __future__ import annotations

import hashlib
import logging
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlmodel.ext.asyncio.session import AsyncSession

logger = logging.getLogger(__name__)


def _lock_key(*parts: str) -> int:
    """把任意标识拼成 PG advisory lock 要的 64 位有符号整数。

    用 sha256 而不是 Python 的 hash()——后者带进程级随机盐，不同 worker 会算出不同的
    key，锁就形同虚设。
    """
    digest = hashlib.sha256("\x00".join(parts).encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


@asynccontextmanager
async def resource_lock(session: AsyncSession, *parts: str):
    """持锁执行临界区。退出时锁随事务/连接释放。

    调用方在临界区内**不要**自己 commit PG 的事务——advisory_xact_lock 绑在事务上，
    提前 commit 就等于提前解锁。SQLite 分支下同理：commit 会释放写锁。
    真需要中途落库的，把它放在临界区之后。
    """
    dialect = session.bind.dialect.name if session.bind is not None else ""
    if dialect.startswith("postgres"):
        await session.exec(  # type: ignore[call-overload]
            text("SELECT pg_advisory_xact_lock(:k)").bindparams(k=_lock_key(*parts))
        )
        yield
        return

    if dialect == "sqlite":
        # SQLite 没有按 key 的锁；BEGIN IMMEDIATE 直接拿全库写锁，串行化所有写者。
        await session.exec(text("BEGIN IMMEDIATE"))  # type: ignore[call-overload]
        yield
        return

    # 其它方言（达梦等）：没有已验证的机制，明确告警而不是假装锁住了。
    logger.warning(
        "方言 %r 没有已实现的资源锁，分享/撤销的并发保护缺失（key=%s）", dialect, parts
    )
    yield

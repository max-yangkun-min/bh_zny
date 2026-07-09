"""Skill 调用量统计的读写助手（围绕 skill_call_daily 日分桶表）。

写：record_call —— getcontent 命中 +1（sqlite UPSERT，原子）。
读：call_counts / total_calls / trend / by_category / top_skills —— 喂成果墙的
    累计调用+环比、近30天趋势、按分类构成、热门排行，以及列表/详情卡片的 call_count。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as _pg_insert
from sqlalchemy.dialects.sqlite import insert as _sqlite_insert
from sqlmodel.ext.asyncio.session import AsyncSession

from .skill_stats_models import SkillCallDaily, SkillUserRecent

logger = logging.getLogger(__name__)

_TBL = SkillCallDaily.__table__


def _dialect_insert(session: AsyncSession):
    """按会话方言选 insert 入口。

    PG 与 SQLite 的 ``on_conflict_do_update(index_elements=, set_=)`` 接口一致，
    只需挑对 insert 构造器；``.excluded`` 两者同名。达梦届时再加分支。
    """
    return _pg_insert if session.bind.dialect.name == "postgresql" else _sqlite_insert


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _day_n_ago(n: int, base: datetime | None = None) -> str:
    return ((base or _now()) - timedelta(days=n)).strftime("%Y-%m-%d")


def _today(base: datetime | None = None) -> str:
    return _day_n_ago(0, base)


def summary_windows(window: int, base: datetime | None = None) -> dict:
    """环比窗口边界，全部从同一个 base 算——避免跨 00:00 UTC 时多次 now() 错位成 29/31 天。

    tomorrow 作当前窗口的开区间上界，顺带排除时钟跳变/测试数据写入的未来日期。
    """
    base = base or _now()
    return {
        "cur_start": _day_n_ago(window - 1, base),
        "prev_start": _day_n_ago(2 * window - 1, base),
        "tomorrow": _day_n_ago(-1, base),
    }


async def record_call(session: AsyncSession, skill_id: str, category: str = "") -> None:
    """getcontent 命中 +1。失败只记日志、绝不让计数拖垮主请求（调用方已 try 包裹）。"""
    stmt = _dialect_insert(session)(SkillCallDaily).values(
        skill_id=skill_id, day=_today(), category=category or "", count=1
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["skill_id", "day"],
        set_={"count": _TBL.c.count + 1, "category": stmt.excluded.category},
    )
    await session.execute(stmt)
    await session.commit()


async def call_counts(session: AsyncSession, skill_ids: list[str]) -> dict[str, int]:
    """批量取这些 skill 的累计调用量（列表/详情卡片用）。"""
    if not skill_ids:
        return {}
    q = (
        select(SkillCallDaily.skill_id, func.sum(SkillCallDaily.count))
        .where(SkillCallDaily.skill_id.in_(skill_ids))
        .group_by(SkillCallDaily.skill_id)
    )
    rows = (await session.execute(q)).all()
    return {sid: int(c or 0) for sid, c in rows}


async def total_calls(
    session: AsyncSession, *, since: str | None = None, before: str | None = None
) -> int:
    """[since, before) 闭开区间内的总调用量；不传则全量。"""
    q = select(func.coalesce(func.sum(SkillCallDaily.count), 0))
    if since is not None:
        q = q.where(SkillCallDaily.day >= since)
    if before is not None:
        q = q.where(SkillCallDaily.day < before)
    return int((await session.execute(q)).scalar_one())


async def trend(session: AsyncSession, days: int) -> list[dict]:
    """近 days 天日序列（含今天），缺的天补 0，按日期升序。

    base 只取一次：查询窗口与生成的天列表同源，跨午夜也不会错位/对不上。
    上界 <= today，挡掉未来日期行（否则会出现在窗口求和里却不在序列上）。
    """
    base = _now()
    today = _today(base)
    since = _day_n_ago(days - 1, base)
    q = (
        select(SkillCallDaily.day, func.sum(SkillCallDaily.count))
        .where(SkillCallDaily.day >= since, SkillCallDaily.day <= today)
        .group_by(SkillCallDaily.day)
    )
    got = {d: int(c or 0) for d, c in (await session.execute(q)).all()}
    return [
        {"day": (d := _day_n_ago(days - 1 - i, base)), "count": got.get(d, 0)}
        for i in range(days)
    ]


async def by_category(session: AsyncSession, days: int) -> list[dict]:
    """近 days 天按分类聚合（甜甜圈），按调用量降序。空分类归为 '未分类'。"""
    base = _now()
    q = (
        select(SkillCallDaily.category, func.sum(SkillCallDaily.count).label("c"))
        .where(
            SkillCallDaily.day >= _day_n_ago(days - 1, base),
            SkillCallDaily.day <= _today(base),
        )
        .group_by(SkillCallDaily.category)
        .order_by(func.sum(SkillCallDaily.count).desc())
    )
    return [
        {"category": cat or "未分类", "count": int(c or 0)}
        for cat, c in (await session.execute(q)).all()
    ]


async def top_skills(session: AsyncSession, days: int, limit: int) -> list[dict]:
    """近 days 天热门排行 top-N（skill_id + count）。名称/★ 由前端用已有 skill 列表 join。"""
    base = _now()
    q = (
        select(SkillCallDaily.skill_id, func.sum(SkillCallDaily.count).label("c"))
        .where(
            SkillCallDaily.day >= _day_n_ago(days - 1, base),
            SkillCallDaily.day <= _today(base),
        )
        .group_by(SkillCallDaily.skill_id)
        .order_by(func.sum(SkillCallDaily.count).desc())
        .limit(limit)
    )
    return [
        {"skill_id": sid, "count": int(c or 0)}
        for sid, c in (await session.execute(q)).all()
    ]


_RECENT_TBL = SkillUserRecent.__table__


async def record_recent(
    session: AsyncSession,
    user_id: str,
    skill_id: str,
    display_name: str = "",
    org_display: str = "",
) -> None:
    """记一次「最近使用」（getcontent/download 命中时调）：(user, skill) upsert last_at=now。
    失败只记日志、绝不拖垮主请求（调用方已 try 包裹）。"""
    stmt = _dialect_insert(session)(SkillUserRecent).values(
        user_id=user_id,
        skill_id=skill_id,
        display_name=display_name or "",
        org_display=org_display or "",
        last_at=_now().isoformat(),
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["user_id", "skill_id"],
        set_={
            "last_at": stmt.excluded.last_at,
            "display_name": stmt.excluded.display_name,
            "org_display": stmt.excluded.org_display,
        },
    )
    await session.execute(stmt)
    await session.commit()


async def recent_skills(session: AsyncSession, user_id: str, limit: int) -> list[dict]:
    """某用户最近用过的 skill，按 last_at 倒序。display_name/org 已反规范化存表，直接返回。"""
    q = (
        select(
            SkillUserRecent.skill_id,
            SkillUserRecent.display_name,
            SkillUserRecent.org_display,
            SkillUserRecent.last_at,
        )
        .where(SkillUserRecent.user_id == user_id)
        .order_by(SkillUserRecent.last_at.desc())
        .limit(limit)
    )
    return [
        {"skill_id": sid, "display_name": dn, "org_display": org, "last_at": at}
        for sid, dn, org, at in (await session.execute(q)).all()
    ]

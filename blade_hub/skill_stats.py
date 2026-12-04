"""Skill 调用量统计的读写助手（围绕 skill_call_daily 日分桶表）。

写：record_call —— getcontent 命中 +1（sqlite UPSERT，原子）。
读：call_counts / total_calls / trend / by_category / top_skills —— 喂成果墙的
    累计调用+环比、近30天趋势、按分类构成、热门排行，以及列表/详情卡片的 call_count。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as _pg_insert
from sqlalchemy.dialects.sqlite import insert as _sqlite_insert
from sqlmodel.ext.asyncio.session import AsyncSession

from .skill_acl_models import SkillAlias, SkillArchive
from .skill_stats_models import SkillCallDaily, SkillUserRecent

logger = logging.getLogger(__name__)

_TBL = SkillCallDaily.__table__
# 已归档的 skill 的统计挪到这个前缀下（skill_archive.parked_id）：排行和最近使用都不列
PARKED_PREFIX = "bh-archive/"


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


async def _archived(session: AsyncSession, repo_id: int) -> bool:
    # 发 SQL 查，不用 session.get：会话 expire_on_commit=False，身份映射里可能还留着已删的归档行
    return (await session.execute(select(SkillArchive.repo_id).where(SkillArchive.repo_id == repo_id))).first() is not None


async def _current_id(session: AsyncSession, skill_id: str, repo_id: int | None) -> str:
    """这次取用的仓库要是刚迁走了（请求在迁移前读到的旧路径，写统计时别名已经落下），记到新 id 上——
    不然迁移收尾把旧 id 的行并走之后，这一笔又在旧 id 上冒出来，新 id 的总数永远读不到它。
    只认别名指向的正是这个仓库（target_repo_id），旧路径被别的仓库重新占用时不串账。"""
    if repo_id is None:
        return skill_id
    # 这个仓库已经进了归档区：归档前读到它、归档后才写统计的请求，记到归档键上（skill_archive.parked_id），
    # 不然这笔落在原名下，之后同名新建的 skill 会继承它
    if await _archived(session, repo_id):
        return f"{PARKED_PREFIX}archived-{repo_id}"
    org, _, name = skill_id.partition("/")
    row = await session.get(SkillAlias, (org.lower(), name.lower()))
    if row is not None and row.target_repo_id == repo_id:
        return f"{row.new_org}/{row.new_name}"
    return skill_id


async def _label_for(session: AsyncSession, skill_id: str) -> str:
    """改道到新 id 的「最近使用」该显示的归属：新 id 上已有的行（迁移收尾搬过去时写的是公司名）沿用；
    一行都没有就退回新 org 名。请求带来的是迁移前读到的个人空间名，不能用。"""
    known = (await session.execute(
        select(SkillUserRecent.org_display)
        .where(SkillUserRecent.skill_id == skill_id, SkillUserRecent.org_display != "")
        .limit(1)
    )).scalar_one_or_none()
    return known or skill_id.partition("/")[0]


async def _relocate_if_moved(
    session: AsyncSession, written_id: str, repo_id: int | None, requested_id: str | None = None,
) -> None:
    """写完再查一次别名：查别名和写之间迁移整个跑完了（别名落下、旧行已被并走），这一笔就落在了旧 id
    上——现在别名指向的正是这个仓库，用同一个 DELETE … RETURNING 把它并过去。两种先后都盖住：
    迁移的并行发生在这次写之后 → 它把这一笔一起带走；发生在之前 → 这里看得到别名，自己搬。"""
    if repo_id is None:
        return
    if written_id.startswith(PARKED_PREFIX):
        # 写的时候还在归档区，写完它已经恢复了（恢复最后那次挪回早于这笔）：挪回原 id
        if requested_id and not await _archived(session, repo_id):
            await move_skill_id(session, written_id, await _current_id(session, requested_id, repo_id))
        return
    current = await _current_id(session, written_id, repo_id)
    if current != written_id:
        await move_skill_id(session, written_id, current, await _label_for(session, current))


async def record_call(session: AsyncSession, skill_id: str, category: str = "", *, repo_id: int | None = None) -> None:
    """getcontent 命中 +1。失败只记日志、绝不让计数拖垮主请求（调用方已 try 包裹）。"""
    requested, skill_id = skill_id, await _current_id(session, skill_id, repo_id)
    stmt = _dialect_insert(session)(SkillCallDaily).values(
        skill_id=skill_id, day=_today(), category=category or "", count=1
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["skill_id", "day"],
        set_={"count": _TBL.c.count + 1, "category": stmt.excluded.category},
    )
    await session.execute(stmt)
    await session.commit()
    await _relocate_if_moved(session, skill_id, repo_id, requested)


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


async def list_call_counts(
    session: AsyncSession, skill_ids: list[str]
) -> dict[str, tuple[int, int]]:
    """一次分组查询同时返回累计量和近七个 UTC 自然日（含今天）的调用量。"""
    if not skill_ids:
        return {}
    base = _now()
    recent = case(
        ((SkillCallDaily.day >= _day_n_ago(6, base))
         & (SkillCallDaily.day <= _today(base)), SkillCallDaily.count),
        else_=0,
    )
    query = select(
        SkillCallDaily.skill_id, func.sum(SkillCallDaily.count), func.sum(recent)
    ).where(SkillCallDaily.skill_id.in_(skill_ids)).group_by(SkillCallDaily.skill_id)
    return {sid: (int(total or 0), int(recent or 0))
            for sid, total, recent in (await session.execute(query)).all()}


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
            SkillCallDaily.skill_id.not_like(f"{PARKED_PREFIX}%"),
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
    *,
    repo_id: int | None = None,
) -> None:
    """记一次「最近使用」（getcontent/download 命中时调）：(user, skill) upsert last_at=now。
    失败只记日志、绝不拖垮主请求（调用方已 try 包裹）。"""
    requested = skill_id
    routed = await _current_id(session, skill_id, repo_id)
    if routed != skill_id and not routed.startswith(PARKED_PREFIX):
        org_display = await _label_for(session, routed)
    if routed != skill_id:
        skill_id = routed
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
    await _relocate_if_moved(session, skill_id, repo_id, requested)


async def recent_skills(session: AsyncSession, user_id: str, limit: int) -> list[dict]:
    """某用户最近用过的 skill，按 last_at 倒序。display_name/org 已反规范化存表，直接返回。"""
    q = (
        select(
            SkillUserRecent.skill_id,
            SkillUserRecent.display_name,
            SkillUserRecent.org_display,
            SkillUserRecent.last_at,
        )
        .where(SkillUserRecent.user_id == user_id, SkillUserRecent.skill_id.not_like(f"{PARKED_PREFIX}%"))
        .order_by(SkillUserRecent.last_at.desc())
        .limit(limit)
    )
    return [
        {"skill_id": sid, "display_name": dn, "org_display": org, "last_at": at}
        for sid, dn, org, at in (await session.execute(q)).all()
    ]


async def move_skill_id(session: AsyncSession, old_id: str, new_id: str, new_org_display: str = "") -> None:
    """skill 换了路径（迁入公司）：两张统计表里旧 id 的行并到新 id 上。一个事务，可重跑——跑完旧 id
    没有行了，再跑什么也不做。新 id 已有的行合并：日计数相加，最近使用取较晚的时间。旧 id 按不区分
    大小写匹配（路由里写进来的 org 大小写不一定和 Gitea 一致）。

    旧行用 DELETE … RETURNING 一步取走：先读后删的话，读完到删之间进来的 +1 会跟着旧行一起被删掉。
    删完之后才到的写（迁移前读到旧路径的请求）由 record_call 按别名记到新 id（_current_id）。
    new_org_display：搬过去的「最近使用」行显示的归属（公司名），不再显示个人空间。"""
    if old_id.casefold() == new_id.casefold():
        return
    taken_days = (await session.execute(
        _TBL.delete().where(func.lower(_TBL.c.skill_id) == old_id.lower())
        .returning(_TBL.c.day, _TBL.c.category, _TBL.c.count)
    )).all()
    for day, category, count in taken_days:
        stmt = _dialect_insert(session)(SkillCallDaily).values(
            skill_id=new_id, day=day, category=category or "", count=int(count or 0)
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["skill_id", "day"], set_={"count": _TBL.c.count + stmt.excluded.count}
        )
        await session.execute(stmt)
    taken_recent = (await session.execute(
        _RECENT_TBL.delete().where(func.lower(_RECENT_TBL.c.skill_id) == old_id.lower())
        .returning(_RECENT_TBL.c.user_id, _RECENT_TBL.c.display_name, _RECENT_TBL.c.org_display, _RECENT_TBL.c.last_at)
    )).all()
    later = func.greatest if session.bind.dialect.name == "postgresql" else func.max
    for user_id, display_name, org_display, last_at in taken_recent:
        stmt = _dialect_insert(session)(SkillUserRecent).values(
            user_id=user_id, skill_id=new_id, display_name=display_name or "",
            org_display=new_org_display or org_display or "", last_at=last_at,
        )
        # ISO8601 UTC 字符串按字典序比就是按时间比；新 id 上已有更晚的就保留它
        stmt = stmt.on_conflict_do_update(
            index_elements=["user_id", "skill_id"],
            set_={"last_at": later(_RECENT_TBL.c.last_at, stmt.excluded.last_at)},
        )
        await session.execute(stmt)
    if taken_days or taken_recent:
        await session.commit()


async def forget_skill_id(session: AsyncSession, skill_id: str) -> None:
    """skill 真删了：它的调用量 / 最近使用一起清，同名重建的新 skill 不继承。"""
    await session.execute(_TBL.delete().where(func.lower(_TBL.c.skill_id) == skill_id.lower()))
    await session.execute(_RECENT_TBL.delete().where(func.lower(_RECENT_TBL.c.skill_id) == skill_id.lower()))
    await session.commit()

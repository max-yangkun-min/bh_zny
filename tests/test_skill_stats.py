"""skill_call_daily 调用量统计的读写聚合测试。"""

import pytest

from blade_hub import database, skill_stats


@pytest.fixture
async def session():
    database.configure_database(":memory:")
    await database.init_db()
    async with database.async_session_factory() as s:
        yield s


async def test_record_and_aggregate(session):
    # 同 skill 同天调 3 次 → upsert 累加到 3
    for _ in range(3):
        await skill_stats.record_call(session, "org1/ppt", "Automation")
    await skill_stats.record_call(session, "org2/data", "Data Analysis")

    assert await skill_stats.call_counts(
        session, ["org1/ppt", "org2/data", "missing"]
    ) == {"org1/ppt": 3, "org2/data": 1}
    assert await skill_stats.total_calls(session) == 4


async def test_trend_fills_missing_days_with_zero(session):
    await skill_stats.record_call(session, "org1/ppt")
    points = await skill_stats.trend(session, 30)
    assert len(points) == 30
    assert points[-1]["count"] == 1  # 今天
    assert points[0]["count"] == 0  # 29 天前补 0


async def test_by_category_and_top(session):
    for _ in range(3):
        await skill_stats.record_call(session, "org1/ppt", "Automation")
    await skill_stats.record_call(session, "org2/data", "Data Analysis")
    await skill_stats.record_call(session, "org3/x", "")  # 空分类归「未分类」

    cats = {row["category"]: row["count"] for row in await skill_stats.by_category(session, 30)}
    assert cats == {"Automation": 3, "Data Analysis": 1, "未分类": 1}

    top = await skill_stats.top_skills(session, 30, 10)
    assert top[0] == {"skill_id": "org1/ppt", "count": 3}  # 按调用量降序


async def test_prev_window_empty(session):
    await skill_stats.record_call(session, "org1/ppt")
    # 前一个 30 天窗口无数据
    prev = await skill_stats.total_calls(
        session, since=skill_stats._day_n_ago(59), before=skill_stats._day_n_ago(29)
    )
    assert prev == 0


async def test_summary_windows_consistent():
    # cur/prev/tomorrow 同源、无缝衔接、无重叠（窗口=30）
    w = skill_stats.summary_windows(30)
    assert w["prev_start"] < w["cur_start"] < w["tomorrow"]
    from datetime import datetime

    def d(s):
        return datetime.strptime(s, "%Y-%m-%d")

    assert (d(w["cur_start"]) - d(w["prev_start"])).days == 30  # 前窗口正好 30 天
    assert (d(w["tomorrow"]) - d(w["cur_start"])).days == 30  # 当前窗口含今天共 30 天


async def test_future_rows_excluded_from_trend(session):
    await skill_stats.record_call(session, "org1/ppt")
    # 伪造一条未来日期的桶（时钟跳变/脏数据）
    await session.execute(
        skill_stats._dialect_insert(session)(skill_stats.SkillCallDaily).values(
            skill_id="org1/ppt", day=skill_stats._day_n_ago(-5), category="", count=99
        )
    )
    await session.commit()
    points = await skill_stats.trend(session, 30)
    assert sum(p["count"] for p in points) == 1  # 未来 99 不计入

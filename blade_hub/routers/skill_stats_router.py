"""成果墙调用量聚合端点（只读）。

挂在 ``/stats/skills/*``（刻意不放 ``/skills/*`` 下——否则会和
``/skills/{org}/{skill_name}`` 这个同样 3 段的 catch-all 撞，逼出 include 顺序依赖）。

数据全来自 skill_call_daily（见 skill_stats）。聚合是匿名可读的低敏计数，不 gate 登录。
"""

from fastapi import APIRouter, Depends, Query
from sqlmodel.ext.asyncio.session import AsyncSession

from .. import skill_stats
from ..auth.deps import require_admin
from ..database import get_session

router = APIRouter(prefix="/stats/skills", tags=["skill-stats"])


@router.get("/summary")
async def stats_summary(
    window: int = Query(30, ge=1, le=365, description="对比窗口天数（环比 = 本窗口 vs 前一窗口）"),
    session: AsyncSession = Depends(get_session),
):
    """累计调用 + 环比。喂成果墙顶部「累计调用 8.4M / +12%」卡片。"""
    w = skill_stats.summary_windows(window)  # 三个边界同源，跨午夜不错位
    total = await skill_stats.total_calls(session)
    cur = await skill_stats.total_calls(session, since=w["cur_start"], before=w["tomorrow"])
    prev = await skill_stats.total_calls(session, since=w["prev_start"], before=w["cur_start"])
    delta_pct = round((cur - prev) / prev * 100, 1) if prev else None
    return {
        "total_calls": total,
        "window_calls": cur,
        "prev_window_calls": prev,
        "delta_pct": delta_pct,  # None = 上一窗口无数据，前端显示「—」
    }


@router.get("/trend")
async def stats_trend(
    days: int = Query(30, ge=1, le=365),
    session: AsyncSession = Depends(get_session),
):
    """近 days 天调用量日序列（缺的天补 0）。喂趋势图。"""
    return {"points": await skill_stats.trend(session, days)}


@router.get("/by_category")
async def stats_by_category(
    days: int = Query(30, ge=1, le=365),
    session: AsyncSession = Depends(get_session),
):
    """近 days 天按分类聚合。喂「调用构成·按分类」甜甜圈。"""
    return {"items": await skill_stats.by_category(session, days)}


@router.get("/top")
async def stats_top(
    days: int = Query(30, ge=1, le=365),
    limit: int = Query(10, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
    _: None = Depends(require_admin),
):
    """近 days 天热门 skill 排行（skill_id + count）。名称/★ 前端用已有列表 join。

    **须平台管理员**——返回的 skill_id 是 ``owner/slug``，会暴露私有 repo/owner 名（个人
    namespace 的私有 skill 被调用也会进榜），不能匿名读（Codex P1）。仅 admin 看板用。"""
    return {"items": await skill_stats.top_skills(session, days, limit)}


@router.get("/overview")
async def stats_overview(
    session: AsyncSession = Depends(get_session),
    _: None = Depends(require_admin),
):
    """全局看板的平台级聚合：跨所有 org 数 skill/solution + 资源总数 + 部门贡献榜 +
    最新贡献。**须平台管理员**——这里用 admin token 枚举全部 repo、回 owner/名称等
    跨 org 元数据，前端隐藏入口不算强制，必须服务端 gate（Codex P1）。"""
    from .. import global_stats

    return await global_stats.overview(session)

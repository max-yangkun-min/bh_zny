import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool


@tool
async def estimate_operation_duration(simulation_results: str) -> dict:
    """估算各方案所需时间。从仿真结果中提取时间数据，分析各阶段耗时，识别关键路径和时间瓶颈。

    Args:
        simulation_results: 仿真结果 JSON，结构: {"plan_id": "...", "rounds": 10, "timeline": [...], "hours_per_round": 2, "prep_hours": 4, "operational_hours_per_day": 18}。hours_per_round/prep_hours/operational_hours_per_day 可选。
    """
    results_data = json.loads(simulation_results)

    plan_id = results_data.get("plan_id", results_data.get("red_plan", "unknown"))
    rounds_played = results_data.get("rounds", 10)
    timeline = results_data.get("timeline", [])

    # Hours per round (configurable, default 2 hours per round)
    hours_per_round = results_data.get("hours_per_round", 2)

    # Total duration in hours
    total_hours = rounds_played * hours_per_round

    # Break into phases
    num_rounds = len(timeline) if timeline else rounds_played
    phase_boundaries = [
        ("准备阶段", 0, max(1, num_rounds // 5)),
        ("初始突击阶段", max(1, num_rounds // 5), max(2, 2 * num_rounds // 5)),
        ("纵深战斗阶段", max(2, 2 * num_rounds // 5), max(3, 4 * num_rounds // 5)),
        ("巩固/收尾阶段", max(3, 4 * num_rounds // 5), num_rounds),
    ]

    phases = []
    critical_path = []
    bottleneck_phase = None
    max_phase_hours = 0

    for phase_name, start, end in phase_boundaries:
        phase_rounds = end - start
        phase_hours = phase_rounds * hours_per_round

        # Analyze intensity during this phase
        phase_entries = timeline[start:end] if timeline else []
        total_loss_in_phase = 0
        for entry in phase_entries:
            total_loss_in_phase += entry.get("red_loss_this_round", 0) + entry.get("blue_loss_this_round", 0)

        intensity = "高" if total_loss_in_phase > phase_rounds * 50 else "中" if total_loss_in_phase > phase_rounds * 20 else "低"

        phase_info = {
            "phase": phase_name,
            "rounds": f"{start + 1}-{end}",
            "round_count": phase_rounds,
            "estimated_hours": phase_hours,
            "combat_intensity": intensity,
        }
        phases.append(phase_info)

        # Track critical path (phases with high intensity take longer and are on critical path)
        if intensity in ("高", "中"):
            critical_path.append(phase_name)

        if phase_hours > max_phase_hours:
            max_phase_hours = phase_hours
            bottleneck_phase = phase_name

    # Add preparation time overhead
    prep_hours = results_data.get("prep_hours", 4)
    total_with_prep = total_hours + prep_hours

    # Estimate days
    hours_per_day = results_data.get("operational_hours_per_day", 18)
    estimated_days = round(total_with_prep / hours_per_day, 1)

    return {
        "plan_id": plan_id,
        "total_rounds": rounds_played,
        "hours_per_round": hours_per_round,
        "combat_hours": total_hours,
        "preparation_hours": prep_hours,
        "total_hours": total_with_prep,
        "estimated_days": estimated_days,
        "phases": phases,
        "critical_path": critical_path,
        "bottleneck_phase": bottleneck_phase,
        "time_assessment": f"预计总耗时{total_with_prep}小时（约{estimated_days}天），"
                          f"关键路径经过{len(critical_path)}个阶段",
    }


@tool
async def check_timeline_compliance(duration: str, deadline: str) -> dict:
    """检查是否满足上级时限。将各方案预计耗时与上级要求时限对比，评估时间余量和超时风险。

    Args:
        duration: 工期估算 JSON，可直接使用 estimate_operation_duration 的输出。需包含: {"plan_id": "...", "total_hours": 48, "estimated_days": 2.7, "phases": [...]}。
        deadline: 时限要求 JSON，结构: {"deadline_hours": 72} 或 {"deadline_days": 5, "operational_hours_per_day": 18}。
    """
    duration_data = json.loads(duration)
    deadline_data = json.loads(deadline)

    plan_id = duration_data.get("plan_id", "unknown")
    total_hours = duration_data.get("total_hours", 0)
    estimated_days = duration_data.get("estimated_days", 0)
    phases = duration_data.get("phases", [])

    # Deadline can be specified in hours or days
    deadline_hours = deadline_data.get("deadline_hours",
                        deadline_data.get("deadline_days", 5) * deadline_data.get("operational_hours_per_day", 18))
    deadline_days = deadline_data.get("deadline_days", deadline_hours / 18)

    # Calculate margin
    margin_hours = deadline_hours - total_hours
    margin_pct = round(margin_hours / deadline_hours * 100, 1) if deadline_hours > 0 else 0

    # Determine compliance
    if margin_hours > 0:
        if margin_pct >= 20:
            compliance = "满足时限（充裕余量）"
            risk_level = "低"
        elif margin_pct >= 10:
            compliance = "满足时限（一般余量）"
            risk_level = "中低"
        else:
            compliance = "满足时限（余量紧张）"
            risk_level = "中"
    else:
        if abs(margin_pct) <= 10:
            compliance = "轻微超时"
            risk_level = "中高"
        elif abs(margin_pct) <= 25:
            compliance = "明显超时"
            risk_level = "高"
        else:
            compliance = "严重超时"
            risk_level = "极高"

    # Phase-by-phase timeline check
    cumulative_hours = 0
    phase_compliance = []
    for phase in phases:
        phase_hours = phase.get("estimated_hours", 0)
        cumulative_hours += phase_hours
        on_track = cumulative_hours <= deadline_hours
        phase_compliance.append({
            "phase": phase.get("phase", ""),
            "cumulative_hours": cumulative_hours,
            "within_deadline": on_track,
        })

    # Recommendations
    recommendations = []
    if margin_hours < 0:
        recommendations.append(f"需要缩短约{abs(round(margin_hours, 1))}小时才能满足时限")
        if phases:
            recommendations.append("考虑压缩准备阶段或并行执行部分阶段")
        recommendations.append("可考虑增加兵力以加快推进速度")
    elif margin_pct < 10:
        recommendations.append("时间余量紧张，建议制定加速预案")
        recommendations.append("识别可能导致延误的风险因素并提前应对")

    return {
        "plan_id": plan_id,
        "estimated_total_hours": total_hours,
        "estimated_days": estimated_days,
        "deadline_hours": deadline_hours,
        "deadline_days": round(deadline_days, 1),
        "margin_hours": round(margin_hours, 1),
        "margin_pct": margin_pct,
        "compliance": compliance,
        "risk_level": risk_level,
        "phase_compliance": phase_compliance,
        "recommendations": recommendations,
    }

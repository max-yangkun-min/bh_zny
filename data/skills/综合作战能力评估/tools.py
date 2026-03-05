import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import query_by_ids
from _common.engines.combat_power import compute_combat_power


@tool
async def assess_friendly_combat_power(unit_ids: str) -> dict:
    """评估我方指定部队的综合作战能力，涵盖攻击、防御、机动、信息作战维度。

    Args:
        unit_ids: 部队 ID 列表 JSON，结构: ["unit_001", "unit_002"].
    """
    ids = json.loads(unit_ids)
    units = query_by_ids("friendly_orbat", ids)
    assessments = []
    for u in units:
        cp = compute_combat_power(u)
        assessments.append(cp)
    return {"assessments": assessments, "count": len(assessments)}


@tool
async def generate_capability_report(assessment: str) -> dict:
    """根据评估数据生成我方作战能力评估报告。

    Args:
        assessment: 评估数据 JSON (assess_friendly_combat_power 的输出)，结构: [{"unit_id": "...", "firepower": 0, "maneuver": 0, "protection": 0, "command": 0, "logistics": 0, "total_index": 0}] 或 {"assessments": [...]}.
    """
    data = json.loads(assessment)
    items = data if isinstance(data, list) else data.get("assessments", [])

    if not items:
        return {"report": "无评估数据", "summary": {}}

    # Aggregate across all assessed units
    dimensions = ["firepower", "maneuver", "protection", "command", "logistics"]
    dim_totals = {d: 0 for d in dimensions}
    total_index_sum = 0

    for item in items:
        for d in dimensions:
            dim_totals[d] += item.get(d, 0)
        total_index_sum += item.get("total_index", 0)

    n = len(items)
    avg_scores = {d: round(dim_totals[d] / n, 1) for d in dimensions}
    avg_total = round(total_index_sum / n, 1)

    # Find strengths and weaknesses
    sorted_dims = sorted(avg_scores.items(), key=lambda x: x[1], reverse=True)
    strengths = [d for d, s in sorted_dims[:2]]
    weaknesses = [d for d, s in sorted_dims[-2:]]

    return {
        "report": {
            "unit_count": n,
            "average_scores": avg_scores,
            "average_total_index": avg_total,
            "overall_grade": "A" if avg_total >= 80 else "B" if avg_total >= 60 else "C" if avg_total >= 40 else "D",
            "strengths": strengths,
            "weaknesses": weaknesses,
        },
        "unit_details": items,
    }

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.engines.combat_power import compute_combat_power


@tool
async def calculate_combat_power_index(unit_data: str) -> dict:
    """计算敌部队综合战斗力指数。

    Args:
        unit_data: 部队数据 JSON，结构: {"unit_id": "...", "name": "...", "strength": 100, "equipment_count": 10, "training_level": 50, "morale": 50, "logistics_readiness": 50}。
    """
    unit = json.loads(unit_data)
    result = compute_combat_power(unit)
    return result


@tool
async def assess_combat_capability(unit_data: str, dimensions: str) -> dict:
    """从攻击、防御、机动、持续作战等多维度评估敌作战能力。

    Args:
        unit_data: 部队数据 JSON，结构: {"unit_id": "...", "name": "...", "strength": 100, "equipment_count": 10, "training_level": 50, "morale": 50}。
        dimensions: 评估维度列表 JSON，可选值: ["攻击", "防御", "机动", "持续作战", "信息作战"] 或英文 ["attack", "defense", "maneuver", "sustainment", "information"]。
    """
    unit = json.loads(unit_data)
    dim_list = json.loads(dimensions)

    # Compute base combat power
    cp = compute_combat_power(unit)

    training = unit.get("training_level", 50)
    morale = unit.get("morale", 50)

    dimension_scores = {}
    for dim in dim_list:
        if dim == "攻击" or dim == "attack":
            score = round(cp.get("firepower", 0) * 0.6 + cp.get("maneuver", 0) * 0.4, 1)
        elif dim == "防御" or dim == "defense":
            score = round(cp.get("protection", 0) * 0.5 + cp.get("firepower", 0) * 0.3 + cp.get("command", 0) * 0.2, 1)
        elif dim == "机动" or dim == "maneuver":
            score = round(cp.get("maneuver", 0), 1)
        elif dim == "持续作战" or dim == "sustainment":
            score = round(cp.get("logistics", 0) * 0.6 + cp.get("command", 0) * 0.2 + morale * 0.2, 1)
        elif dim == "信息作战" or dim == "information":
            score = round(training * 0.5 + cp.get("command", 0) * 0.5, 1)
        else:
            score = round(cp.get("total_index", 0), 1)
        dimension_scores[dim] = {
            "score": score,
            "grade": "强" if score >= 75 else "中" if score >= 50 else "弱",
        }

    overall = round(sum(d["score"] for d in dimension_scores.values()) / max(len(dimension_scores), 1), 1)

    return {
        "unit_id": unit.get("unit_id", ""),
        "unit_name": unit.get("name", ""),
        "combat_power": cp,
        "dimension_assessment": dimension_scores,
        "overall_score": overall,
        "overall_grade": "强" if overall >= 75 else "中" if overall >= 50 else "弱",
    }

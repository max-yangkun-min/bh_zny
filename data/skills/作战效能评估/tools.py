import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool


@tool
async def evaluate_mission_accomplishment(simulation_results: str, objectives: str) -> dict:
    """评估各方案任务达成度。将仿真结果与作战目标对照，计算各方案对每项任务目标的完成率和达成置信度。

    Args:
        simulation_results: 仿真结果 JSON，结构: {"plan_id": "...", "red_losses_pct": 30.0, "blue_losses_pct": 40.0, "territory_change_pct": 0, "outcome": "红方胜利|红方优势|僵持|蓝方优势|蓝方胜利", "rounds": 10, "timeline": [...]}。
        objectives: 作战目标列表 JSON，结构: [{"type": "destroy_enemy|seize_territory|preserve_force|time_limit|defeat_enemy", "target": 50, "weight": 1.0, "description": "..."}]。type 也支持中文: 毁伤敌方/夺占地域/保存力量/时限要求/击败敌方。
    """
    results_data = json.loads(simulation_results)
    objectives_data = json.loads(objectives)

    plan_id = results_data.get("plan_id", results_data.get("red_plan", "unknown"))
    objective_list = objectives_data if isinstance(objectives_data, list) else objectives_data.get("objectives", [])

    red_loss_pct = results_data.get("red_losses_pct", 30.0)
    blue_loss_pct = results_data.get("blue_losses_pct", 40.0)
    territory_change = results_data.get("territory_change_pct", 0)
    outcome = results_data.get("outcome", "")
    rounds_played = results_data.get("rounds", 10)
    timeline = results_data.get("timeline", [])

    evaluations = []
    total_completion = 0.0

    for obj in objective_list:
        obj_type = obj.get("type", obj.get("name", "general"))
        obj_target = obj.get("target", obj.get("threshold", 50))
        obj_weight = obj.get("weight", 1.0)
        obj_description = obj.get("description", obj_type)

        # Compute completion percentage based on objective type
        if obj_type in ("destroy_enemy", "enemy_attrition", "毁伤敌方"):
            completion = min(blue_loss_pct / obj_target * 100, 100) if obj_target > 0 else 0

        elif obj_type in ("seize_territory", "territory", "夺占地域"):
            completion = min(max(territory_change, 0) / obj_target * 100, 100) if obj_target > 0 else 0

        elif obj_type in ("preserve_force", "minimize_losses", "保存力量"):
            # Target is max acceptable loss percentage; lower loss = higher completion
            if red_loss_pct <= obj_target:
                completion = 100.0
            else:
                completion = max(0, (1 - (red_loss_pct - obj_target) / (100 - obj_target)) * 100)

        elif obj_type in ("time_limit", "时限要求"):
            # Check if operation completed within time limit (in rounds)
            if rounds_played <= obj_target:
                completion = 100.0
            else:
                completion = max(0, (1 - (rounds_played - obj_target) / obj_target) * 100)

        elif obj_type in ("defeat_enemy", "击败敌方"):
            if outcome in ("红方胜利", "红方优势"):
                completion = 100.0 if outcome == "红方胜利" else 75.0
            elif outcome == "僵持":
                completion = 40.0
            else:
                completion = 10.0

        else:
            # General objective: use a composite metric
            net_advantage = blue_loss_pct - red_loss_pct
            completion = min(max(50 + net_advantage, 0), 100)

        completion = round(completion, 1)

        # Confidence based on how close the completion is to the threshold
        if completion >= 90:
            confidence = "高"
        elif completion >= 60:
            confidence = "中"
        else:
            confidence = "低"

        evaluations.append({
            "objective": obj_description,
            "type": obj_type,
            "target": obj_target,
            "weight": obj_weight,
            "completion_pct": completion,
            "confidence": confidence,
        })
        total_completion += completion * obj_weight

    total_weight = sum(obj.get("weight", 1.0) for obj in objective_list)
    overall_completion = round(total_completion / total_weight, 1) if total_weight > 0 else 0

    return {
        "plan_id": plan_id,
        "overall_completion_pct": overall_completion,
        "objectives_evaluated": len(evaluations),
        "evaluations": evaluations,
        "outcome": outcome,
        "assessment": "任务基本达成" if overall_completion >= 70 else
                      "任务部分达成" if overall_completion >= 40 else
                      "任务达成困难",
    }


@tool
async def evaluate_damage_effects(simulation_results: str) -> dict:
    """评估各方案毁伤效果。从仿真结果中提取毁伤数据，统计目标毁伤率、毁伤类型分布和关键目标打击效果。

    Args:
        simulation_results: 仿真结果 JSON，结构: {"plan_id": "...", "red_losses_pct": 30.0, "blue_losses_pct": 40.0, "outcome": "...", "timeline": [{"round": 1, "blue_loss_this_round": 0, ...}]}。
    """
    results_data = json.loads(simulation_results)

    plan_id = results_data.get("plan_id", results_data.get("red_plan", "unknown"))
    blue_loss_pct = results_data.get("blue_losses_pct", 40.0)
    red_loss_pct = results_data.get("red_losses_pct", 30.0)
    timeline = results_data.get("timeline", [])
    outcome = results_data.get("outcome", "")

    # Analyze damage over rounds
    round_damages = []
    cumulative_blue_damage = 0.0
    peak_damage_round = 0
    peak_damage_value = 0.0

    for entry in timeline:
        blue_loss_this_round = entry.get("blue_loss_this_round", 0)
        cumulative_blue_damage += blue_loss_this_round
        round_damages.append({
            "round": entry.get("round", 0),
            "damage_this_round": round(blue_loss_this_round, 1),
            "cumulative_damage": round(cumulative_blue_damage, 1),
        })
        if blue_loss_this_round > peak_damage_value:
            peak_damage_value = blue_loss_this_round
            peak_damage_round = entry.get("round", 0)

    # Categorize overall damage severity
    if blue_loss_pct >= 70:
        severity = "歼灭性打击"
        severity_score = 1.0
    elif blue_loss_pct >= 50:
        severity = "重创"
        severity_score = 0.8
    elif blue_loss_pct >= 30:
        severity = "中度毁伤"
        severity_score = 0.6
    elif blue_loss_pct >= 15:
        severity = "轻度毁伤"
        severity_score = 0.4
    else:
        severity = "微弱毁伤"
        severity_score = 0.2

    # Distribute damage by hypothetical categories
    damage_distribution = {
        "personnel": round(blue_loss_pct * 0.4, 1),
        "armor": round(blue_loss_pct * 0.25, 1),
        "artillery": round(blue_loss_pct * 0.15, 1),
        "logistics": round(blue_loss_pct * 0.1, 1),
        "command": round(blue_loss_pct * 0.1, 1),
    }

    # Exchange ratio (red loss per blue loss)
    exchange_ratio = round(red_loss_pct / blue_loss_pct, 2) if blue_loss_pct > 0 else 0

    return {
        "plan_id": plan_id,
        "overall_damage": {
            "enemy_loss_pct": blue_loss_pct,
            "own_loss_pct": red_loss_pct,
            "severity": severity,
            "severity_score": severity_score,
            "exchange_ratio": exchange_ratio,
        },
        "damage_distribution": damage_distribution,
        "damage_by_round": round_damages,
        "peak_damage": {
            "round": peak_damage_round,
            "value": round(peak_damage_value, 1),
        },
        "outcome": outcome,
        "assessment": f"对敌方造成{severity}，交换比{exchange_ratio}:1",
    }

import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.engines.scoring import weighted_score


@tool
async def assess_mission_completion(objectives: str, actual_results: str) -> dict:
    """评估各阶段任务完成情况，对比预定目标与实际结果，判断任务完成程度。

    Args:
        objectives: 目标列表 JSON，结构: [{\"objective_id\": \"...\", \"name\": \"...\", \"description\": \"...\", \"target_value\": 100}] 或 {\"objectives\": [...]}.
        actual_results: 实际结果 JSON，结构: [{\"objective_id\": \"...\", \"achieved_value\": 80, \"notes\": \"...\"}] 或 {\"results\": [...]}.
    """
    obj_data = json.loads(objectives) if isinstance(objectives, str) else objectives
    results_data = json.loads(actual_results) if isinstance(actual_results, str) else actual_results

    objective_list = obj_data if isinstance(obj_data, list) else obj_data.get("objectives", [])
    result_list = results_data if isinstance(results_data, list) else results_data.get("results", [])

    # Build results lookup by objective_id or name
    result_map = {}
    for r in result_list:
        key = r.get("objective_id", r.get("name", r.get("id", "")))
        result_map[key] = r

    assessments = []
    total_completion = 0

    for obj in objective_list:
        obj_id = obj.get("objective_id", obj.get("name", obj.get("id", "")))
        result = result_map.get(obj_id, {})

        planned_value = obj.get("target_value", obj.get("expected", 100))
        actual_value = result.get("achieved_value", result.get("actual", 0))

        if planned_value > 0:
            completion_pct = round(min(actual_value / planned_value * 100, 100), 1)
        else:
            completion_pct = 100.0 if actual_value >= 0 else 0.0

        # Determine status
        if completion_pct >= 100:
            status = "completed"
        elif completion_pct >= 80:
            status = "mostly_completed"
        elif completion_pct >= 50:
            status = "partially_completed"
        elif completion_pct > 0:
            status = "minimal_progress"
        else:
            status = "not_started"

        total_completion += completion_pct

        assessments.append({
            "objective_id": obj_id,
            "name": obj.get("name", obj_id),
            "description": obj.get("description", ""),
            "planned_value": planned_value,
            "actual_value": actual_value,
            "completion_pct": completion_pct,
            "status": status,
            "notes": result.get("notes", ""),
        })

    avg_completion = round(total_completion / len(assessments), 1) if assessments else 0

    # Overall mission status
    if avg_completion >= 90:
        overall_status = "mission_accomplished"
    elif avg_completion >= 70:
        overall_status = "largely_successful"
    elif avg_completion >= 50:
        overall_status = "partially_successful"
    elif avg_completion >= 20:
        overall_status = "limited_success"
    else:
        overall_status = "mission_failed"

    return {
        "assessments": assessments,
        "total_objectives": len(assessments),
        "avg_completion_pct": avg_completion,
        "overall_status": overall_status,
        "completed_count": sum(1 for a in assessments if a["status"] == "completed"),
        "partially_count": sum(1 for a in assessments if a["status"] in ("mostly_completed", "partially_completed")),
        "failed_count": sum(1 for a in assessments if a["status"] in ("not_started", "minimal_progress")),
    }


@tool
async def conduct_bda(targets: str, observation_data: str) -> dict:
    """执行毁伤效果评估(BDA)，基于侦察观测数据评估对目标的毁伤程度和打击效果。

    Args:
        targets: 目标列表 JSON，结构: [{\"target_id\": \"...\", \"name\": \"...\", \"type\": \"...\", \"desired_damage_pct\": 80}] 或 {\"targets\": [...]}.
        observation_data: 观测数据 JSON，结构: [{\"target_id\": \"...\", \"damage_level\": \"destroyed|heavy|moderate|light|none\" 或 damage_pct(0-100), \"confidence\": \"high|medium|low\", \"source\": \"...\", \"time\": \"...\"}] 或 {\"observations\": [...]}.
    """
    target_data = json.loads(targets) if isinstance(targets, str) else targets
    obs_data = json.loads(observation_data) if isinstance(observation_data, str) else observation_data

    target_list = target_data if isinstance(target_data, list) else target_data.get("targets", [])
    obs_list = obs_data if isinstance(obs_data, list) else obs_data.get("observations", [])

    # Build observation lookup
    obs_map = {}
    for obs in obs_list:
        key = obs.get("target_id", obs.get("id", ""))
        obs_map[key] = obs

    bda_results = []
    total_damage = 0

    for target in target_list:
        tid = target.get("target_id", target.get("id", ""))
        observation = obs_map.get(tid, {})

        # Determine damage level from observation data
        observed_damage = observation.get("damage_level", observation.get("damage_pct", 0))
        if isinstance(observed_damage, str):
            damage_map = {"destroyed": 100, "heavy": 80, "moderate": 50, "light": 20, "none": 0, "unknown": 0}
            damage_pct = damage_map.get(observed_damage.lower(), 0)
        else:
            damage_pct = float(observed_damage)

        # Determine BDA category
        if damage_pct >= 90:
            bda_category = "destroyed"
            functional_status = "non_functional"
        elif damage_pct >= 70:
            bda_category = "severely_damaged"
            functional_status = "severely_degraded"
        elif damage_pct >= 40:
            bda_category = "moderately_damaged"
            functional_status = "partially_degraded"
        elif damage_pct > 0:
            bda_category = "lightly_damaged"
            functional_status = "operational_with_degradation"
        else:
            bda_category = "undamaged"
            functional_status = "fully_operational"

        # Assess if re-strike is needed
        desired_damage = target.get("desired_damage_pct", 80)
        restrike_needed = damage_pct < desired_damage

        total_damage += damage_pct

        bda_results.append({
            "target_id": tid,
            "target_name": target.get("name", ""),
            "target_type": target.get("type", ""),
            "observed_damage_pct": damage_pct,
            "bda_category": bda_category,
            "functional_status": functional_status,
            "restrike_needed": restrike_needed,
            "desired_damage_pct": desired_damage,
            "damage_gap": max(0, desired_damage - damage_pct),
            "confidence": observation.get("confidence", "medium"),
            "observation_source": observation.get("source", "unknown"),
            "observation_time": observation.get("time", ""),
        })

    avg_damage = round(total_damage / len(bda_results), 1) if bda_results else 0
    restrike_count = sum(1 for r in bda_results if r["restrike_needed"])

    return {
        "bda_results": bda_results,
        "total_targets_assessed": len(bda_results),
        "avg_damage_pct": avg_damage,
        "summary": {
            "destroyed": sum(1 for r in bda_results if r["bda_category"] == "destroyed"),
            "severely_damaged": sum(1 for r in bda_results if r["bda_category"] == "severely_damaged"),
            "moderately_damaged": sum(1 for r in bda_results if r["bda_category"] == "moderately_damaged"),
            "lightly_damaged": sum(1 for r in bda_results if r["bda_category"] == "lightly_damaged"),
            "undamaged": sum(1 for r in bda_results if r["bda_category"] == "undamaged"),
        },
        "restrike_needed_count": restrike_count,
        "restrike_targets": [r["target_id"] for r in bda_results if r["restrike_needed"]],
    }


@tool
async def calculate_cost_effectiveness(ammo_consumed: str, damage_achieved: str) -> dict:
    """计算弹药效费比，分析弹药消耗量与毁伤效果之间的比例关系。

    Args:
        ammo_consumed: 弹药消耗 JSON，结构: [{\"target_id\": \"...\", \"rounds_fired\": 10, \"cost_per_round\": 1.0, \"ammo_type\": \"...\"}] 或 {\"ammo_consumed\": [...]}/{\"items\": [...]}.
        damage_achieved: 毁伤结果 JSON，结构: [{\"target_id\": \"...\", \"damage_pct\": 80}] 或 {\"damage_achieved\": [...]}/{\"items\": [...]}.
    """
    ammo_data = json.loads(ammo_consumed) if isinstance(ammo_consumed, str) else ammo_consumed
    damage_data = json.loads(damage_achieved) if isinstance(damage_achieved, str) else damage_achieved

    ammo_items = ammo_data if isinstance(ammo_data, list) else ammo_data.get("ammo_consumed", ammo_data.get("items", []))
    damage_items = damage_data if isinstance(damage_data, list) else damage_data.get("damage_achieved", damage_data.get("items", []))

    # Build damage lookup by target_id
    damage_map = {}
    for d in damage_items:
        key = d.get("target_id", d.get("id", ""))
        damage_map[key] = d

    per_target_analysis = []
    total_rounds_fired = 0
    total_cost = 0
    targets_destroyed = 0
    targets_damaged = 0

    for ammo in ammo_items:
        target_id = ammo.get("target_id", ammo.get("id", ""))
        rounds = ammo.get("rounds_fired", ammo.get("quantity", 0))
        cost_per_round = ammo.get("cost_per_round", ammo.get("unit_cost", 1.0))
        ammo_type = ammo.get("ammo_type", ammo.get("type", "unknown"))

        total_rounds_fired += rounds
        item_cost = rounds * cost_per_round
        total_cost += item_cost

        damage = damage_map.get(target_id, {})
        damage_pct = damage.get("damage_pct", damage.get("observed_damage_pct", 0))
        if isinstance(damage_pct, str):
            damage_level_map = {"destroyed": 100, "heavy": 80, "moderate": 50, "light": 20, "none": 0}
            damage_pct = damage_level_map.get(damage_pct.lower(), 0)

        if damage_pct >= 90:
            targets_destroyed += 1
        elif damage_pct > 0:
            targets_damaged += 1

        # Calculate efficiency metrics
        cost_per_damage_pct = round(item_cost / damage_pct, 2) if damage_pct > 0 else float("inf")
        rounds_per_damage_pct = round(rounds / damage_pct, 2) if damage_pct > 0 else float("inf")

        # Efficiency rating
        if damage_pct >= 80 and rounds <= 5:
            efficiency_rating = "excellent"
        elif damage_pct >= 60 and rounds <= 10:
            efficiency_rating = "good"
        elif damage_pct >= 40:
            efficiency_rating = "acceptable"
        elif damage_pct > 0:
            efficiency_rating = "poor"
        else:
            efficiency_rating = "ineffective"

        per_target_analysis.append({
            "target_id": target_id,
            "ammo_type": ammo_type,
            "rounds_fired": rounds,
            "cost": item_cost,
            "damage_pct": damage_pct,
            "cost_per_damage_pct": cost_per_damage_pct if cost_per_damage_pct != float("inf") else None,
            "rounds_per_damage_pct": rounds_per_damage_pct if rounds_per_damage_pct != float("inf") else None,
            "efficiency_rating": efficiency_rating,
        })

    # Overall metrics
    total_damage_items = len([p for p in per_target_analysis if p["damage_pct"] > 0])
    avg_cost_per_kill = round(total_cost / targets_destroyed, 2) if targets_destroyed > 0 else None
    avg_rounds_per_kill = round(total_rounds_fired / targets_destroyed, 1) if targets_destroyed > 0 else None

    efficiency_scores = {
        "destruction_rate": round(targets_destroyed / len(per_target_analysis) * 100, 1) if per_target_analysis else 0,
        "hit_effectiveness": round(total_damage_items / len(per_target_analysis) * 100, 1) if per_target_analysis else 0,
    }

    return {
        "per_target_analysis": per_target_analysis,
        "summary": {
            "total_rounds_fired": total_rounds_fired,
            "total_cost": round(total_cost, 2),
            "targets_engaged": len(per_target_analysis),
            "targets_destroyed": targets_destroyed,
            "targets_damaged": targets_damaged,
            "avg_cost_per_kill": avg_cost_per_kill,
            "avg_rounds_per_kill": avg_rounds_per_kill,
            "destruction_rate_pct": efficiency_scores["destruction_rate"],
            "hit_effectiveness_pct": efficiency_scores["hit_effectiveness"],
        },
    }


@tool
async def analyze_force_efficiency(force_employed: str, results: str) -> dict:
    """分析兵力使用效率，评估投入兵力与取得战果之间的效能比。

    Args:
        force_employed: 投入兵力 JSON，结构: [{\"unit_id\": \"...\", \"name\": \"...\", \"strength\": 100, \"equipment_count\": 10}] 或 {\"forces\": [...]}/{\"units\": [...]}.
        results: 战果 JSON，结构: [{\"unit_id\": \"...\", \"casualties\": 5, \"enemy_neutralized\": 20, \"objectives_assigned\": 3, \"objectives_achieved\": 2}] 或 {\"results\": [...]}.
    """
    force_data = json.loads(force_employed) if isinstance(force_employed, str) else force_employed
    results_data = json.loads(results) if isinstance(results, str) else results

    force_items = force_data if isinstance(force_data, list) else force_data.get("forces", force_data.get("units", []))
    result_items = results_data if isinstance(results_data, list) else results_data.get("results", [])

    # Build results lookup
    result_map = {}
    for r in result_items:
        key = r.get("unit_id", r.get("id", ""))
        result_map[key] = r

    unit_analyses = []
    total_personnel = 0
    total_equipment = 0
    total_casualties = 0
    total_enemy_neutralized = 0
    total_objectives_achieved = 0
    total_objectives_assigned = 0

    for force in force_items:
        uid = force.get("unit_id", force.get("id", ""))
        result = result_map.get(uid, {})

        personnel = force.get("strength", force.get("personnel", 0))
        equipment = force.get("equipment_count", force.get("equipment", 0))
        total_personnel += personnel
        total_equipment += equipment

        casualties = result.get("casualties", 0)
        enemy_neutralized = result.get("enemy_neutralized", result.get("enemy_destroyed", 0))
        objectives_assigned = result.get("objectives_assigned", 1)
        objectives_achieved = result.get("objectives_achieved", 0)

        total_casualties += casualties
        total_enemy_neutralized += enemy_neutralized
        total_objectives_assigned += objectives_assigned
        total_objectives_achieved += objectives_achieved

        # Per-unit efficiency metrics
        exchange_ratio = round(enemy_neutralized / casualties, 2) if casualties > 0 else (float("inf") if enemy_neutralized > 0 else 0)
        mission_success_rate = round(objectives_achieved / objectives_assigned * 100, 1) if objectives_assigned > 0 else 0
        casualty_rate = round(casualties / personnel * 100, 1) if personnel > 0 else 0

        # Compute weighted efficiency score
        scores = {
            "mission_completion": min(mission_success_rate, 100),
            "exchange_ratio": min(exchange_ratio * 20, 100) if exchange_ratio != float("inf") else 100,
            "casualty_conservation": max(0, 100 - casualty_rate * 5),
        }
        weights = {
            "mission_completion": 0.5,
            "exchange_ratio": 0.3,
            "casualty_conservation": 0.2,
        }
        efficiency_score = weighted_score(scores, weights)

        # Rating
        if efficiency_score >= 85:
            rating = "excellent"
        elif efficiency_score >= 70:
            rating = "good"
        elif efficiency_score >= 50:
            rating = "acceptable"
        elif efficiency_score >= 30:
            rating = "poor"
        else:
            rating = "critical"

        unit_analyses.append({
            "unit_id": uid,
            "name": force.get("name", ""),
            "personnel_employed": personnel,
            "equipment_employed": equipment,
            "casualties": casualties,
            "casualty_rate_pct": casualty_rate,
            "enemy_neutralized": enemy_neutralized,
            "exchange_ratio": exchange_ratio if exchange_ratio != float("inf") else "inf",
            "objectives_assigned": objectives_assigned,
            "objectives_achieved": objectives_achieved,
            "mission_success_rate": mission_success_rate,
            "efficiency_score": efficiency_score,
            "rating": rating,
        })

    # Overall metrics
    overall_exchange = round(total_enemy_neutralized / total_casualties, 2) if total_casualties > 0 else (float("inf") if total_enemy_neutralized > 0 else 0)
    overall_success_rate = round(total_objectives_achieved / total_objectives_assigned * 100, 1) if total_objectives_assigned > 0 else 0
    overall_casualty_rate = round(total_casualties / total_personnel * 100, 1) if total_personnel > 0 else 0

    return {
        "unit_analyses": unit_analyses,
        "overall_metrics": {
            "total_personnel_employed": total_personnel,
            "total_equipment_employed": total_equipment,
            "total_casualties": total_casualties,
            "overall_casualty_rate_pct": overall_casualty_rate,
            "total_enemy_neutralized": total_enemy_neutralized,
            "overall_exchange_ratio": overall_exchange if overall_exchange != float("inf") else "inf",
            "total_objectives_assigned": total_objectives_assigned,
            "total_objectives_achieved": total_objectives_achieved,
            "overall_mission_success_rate": overall_success_rate,
        },
        "force_utilization": {
            "units_deployed": len(unit_analyses),
            "units_excellent": sum(1 for u in unit_analyses if u["rating"] == "excellent"),
            "units_good": sum(1 for u in unit_analyses if u["rating"] == "good"),
            "units_acceptable": sum(1 for u in unit_analyses if u["rating"] == "acceptable"),
            "units_poor": sum(1 for u in unit_analyses if u["rating"] in ("poor", "critical")),
        },
    }

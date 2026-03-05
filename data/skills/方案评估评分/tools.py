import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.engines.logistics_calc import compute_ammo_consumption, compute_fuel_consumption
from _common.engines.scoring import weighted_score, multi_criteria_rank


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


@tool
async def estimate_casualties(simulation_results: str) -> dict:
    """估算各方案我方预计伤亡。从仿真结果中提取伤亡数据，按方案、阶段和兵种统计人员伤亡情况。

    Args:
        simulation_results: 仿真结果 JSON，结构: {"plan_id": "...", "red_losses_pct": 30.0, "timeline": [...], "force_composition": {"infantry": {"personnel": 3000, "equipment": 50}, ...}}。force_composition 可选，有默认值。
    """
    results_data = json.loads(simulation_results)

    plan_id = results_data.get("plan_id", results_data.get("red_plan", "unknown"))
    red_loss_pct = results_data.get("red_losses_pct", 30.0)
    timeline = results_data.get("timeline", [])

    # Default force composition if not provided
    force_composition = results_data.get("force_composition", {
        "infantry": {"personnel": 3000, "equipment": 50},
        "armor": {"personnel": 500, "equipment": 30},
        "artillery": {"personnel": 400, "equipment": 20},
        "support": {"personnel": 600, "equipment": 40},
    })

    total_personnel = sum(branch.get("personnel", 0) for branch in force_composition.values())
    total_equipment = sum(branch.get("equipment", 0) for branch in force_composition.values())

    # Estimate casualties by branch (different branches have different vulnerability)
    vulnerability_factors = {
        "infantry": 1.2,
        "armor": 0.7,
        "artillery": 0.9,
        "support": 0.6,
    }

    branch_casualties = {}
    total_personnel_casualties = 0
    total_equipment_losses = 0

    for branch_name, branch_data in force_composition.items():
        vuln = vulnerability_factors.get(branch_name, 1.0)
        branch_loss_pct = min(red_loss_pct * vuln, 100)

        personnel_loss = round(branch_data.get("personnel", 0) * branch_loss_pct / 100)
        equipment_loss = round(branch_data.get("equipment", 0) * branch_loss_pct / 100)

        # Split personnel losses into KIA, WIA, MIA (typical ratios)
        kia = round(personnel_loss * 0.25)
        wia = round(personnel_loss * 0.60)
        mia = personnel_loss - kia - wia

        branch_casualties[branch_name] = {
            "personnel_total": branch_data.get("personnel", 0),
            "casualties": personnel_loss,
            "kia": kia,
            "wia": wia,
            "mia": mia,
            "casualty_rate_pct": round(branch_loss_pct, 1),
            "equipment_total": branch_data.get("equipment", 0),
            "equipment_lost": equipment_loss,
            "equipment_loss_rate_pct": round(branch_loss_pct, 1),
        }
        total_personnel_casualties += personnel_loss
        total_equipment_losses += equipment_loss

    # Phase-by-phase casualties from timeline
    phase_casualties = []
    num_rounds = len(timeline)
    phases = [
        ("初始突击阶段", 0, max(1, num_rounds // 3)),
        ("纵深战斗阶段", max(1, num_rounds // 3), max(2, 2 * num_rounds // 3)),
        ("巩固阶段", max(2, 2 * num_rounds // 3), num_rounds),
    ]

    for phase_name, start, end in phases:
        phase_loss = 0
        for entry in timeline[start:end]:
            phase_loss += entry.get("red_loss_this_round", 0)
        phase_loss_pct = round(phase_loss / total_personnel * 100, 1) if total_personnel > 0 else 0
        phase_casualties.append({
            "phase": phase_name,
            "rounds": f"{start + 1}-{end}",
            "estimated_casualties": round(phase_loss),
            "casualty_rate_pct": phase_loss_pct,
        })

    # Assess overall casualty severity
    overall_rate = round(total_personnel_casualties / total_personnel * 100, 1) if total_personnel > 0 else 0
    if overall_rate >= 30:
        severity = "重大伤亡"
    elif overall_rate >= 15:
        severity = "较大伤亡"
    elif overall_rate >= 5:
        severity = "中等伤亡"
    else:
        severity = "轻微伤亡"

    return {
        "plan_id": plan_id,
        "total_personnel": total_personnel,
        "total_casualties": total_personnel_casualties,
        "overall_casualty_rate_pct": overall_rate,
        "severity": severity,
        "branch_casualties": branch_casualties,
        "phase_casualties": phase_casualties,
        "equipment_summary": {
            "total_equipment": total_equipment,
            "equipment_lost": total_equipment_losses,
            "equipment_loss_rate_pct": round(total_equipment_losses / total_equipment * 100, 1) if total_equipment > 0 else 0,
        },
    }


@tool
async def estimate_material_cost(simulation_results: str) -> dict:
    """估算弹药消耗和装备损耗。从仿真结果中提取物资消耗数据，统计各类弹药消耗量和装备损耗率。

    Args:
        simulation_results: 仿真结果 JSON，结构: {"plan_id": "...", "red_losses_pct": 30.0, "rounds": 10, "timeline": [...], "hours_per_round": 2, "weapon_systems": [{"type": "tank_main_gun|howitzer|...", "count": 20}], "vehicle_fleet": [{"type": "tank|apc|truck|artillery_sp", "count": 20, "distance_km": 50}]}。weapon_systems 和 vehicle_fleet 可选，有默认值。
    """
    results_data = json.loads(simulation_results)

    plan_id = results_data.get("plan_id", results_data.get("red_plan", "unknown"))
    rounds_played = results_data.get("rounds", 10)
    timeline = results_data.get("timeline", [])

    # Estimate combat hours (each round ~ 2 hours by default)
    hours_per_round = results_data.get("hours_per_round", 2)
    combat_hours = rounds_played * hours_per_round

    # Combat intensity based on loss levels
    red_loss_pct = results_data.get("red_losses_pct", 30.0)
    if red_loss_pct >= 40:
        intensity = 1.5
    elif red_loss_pct >= 20:
        intensity = 1.0
    else:
        intensity = 0.7

    # Weapon systems and their consumption
    weapon_systems = results_data.get("weapon_systems", [
        {"type": "tank_main_gun", "count": 20},
        {"type": "howitzer", "count": 15},
        {"type": "autocannon", "count": 25},
        {"type": "mortar", "count": 10},
        {"type": "rifle", "count": 500},
        {"type": "mg", "count": 50},
        {"type": "atgm", "count": 8},
    ])

    ammo_consumption = []
    total_ammo_cost = 0

    # Unit cost estimates per round (in arbitrary cost units)
    unit_costs = {
        "tank_main_gun": 500,
        "autocannon": 10,
        "rifle": 1,
        "mg": 2,
        "mortar": 100,
        "howitzer": 300,
        "rocket_launcher": 2000,
        "atgm": 5000,
        "default": 50,
    }

    for weapon in weapon_systems:
        w_type = weapon.get("type", "default")
        w_count = weapon.get("count", 1)
        consumption = compute_ammo_consumption(w_type, combat_hours, intensity)
        total_per_weapon = consumption["total_rounds"] * w_count
        cost = total_per_weapon * unit_costs.get(w_type, unit_costs["default"])

        ammo_consumption.append({
            "weapon_type": w_type,
            "weapon_count": w_count,
            "rounds_per_weapon": consumption["total_rounds"],
            "total_rounds": total_per_weapon,
            "estimated_cost": cost,
        })
        total_ammo_cost += cost

    # Vehicle types and fuel consumption
    vehicle_fleet = results_data.get("vehicle_fleet", [
        {"type": "tank", "count": 20, "distance_km": 50},
        {"type": "apc", "count": 30, "distance_km": 80},
        {"type": "truck", "count": 40, "distance_km": 120},
        {"type": "artillery_sp", "count": 15, "distance_km": 30},
    ])

    fuel_consumption = []
    total_fuel = 0.0

    for vehicle in vehicle_fleet:
        v_type = vehicle.get("type", "default")
        v_count = vehicle.get("count", 1)
        distance = vehicle.get("distance_km", 50)
        fuel = compute_fuel_consumption(v_type, distance_km=distance)
        total_per_vehicle = fuel["consumption_liters"] * v_count

        fuel_consumption.append({
            "vehicle_type": v_type,
            "vehicle_count": v_count,
            "distance_km": distance,
            "fuel_per_vehicle_liters": fuel["consumption_liters"],
            "total_fuel_liters": round(total_per_vehicle, 1),
        })
        total_fuel += total_per_vehicle

    # Fuel cost estimate (cost per liter)
    fuel_cost_per_liter = 8
    total_fuel_cost = round(total_fuel * fuel_cost_per_liter)

    return {
        "plan_id": plan_id,
        "combat_hours": combat_hours,
        "intensity": intensity,
        "ammunition": {
            "details": ammo_consumption,
            "total_cost": total_ammo_cost,
        },
        "fuel": {
            "details": fuel_consumption,
            "total_liters": round(total_fuel, 1),
            "total_cost": total_fuel_cost,
        },
        "total_material_cost": total_ammo_cost + total_fuel_cost,
        "cost_assessment": "高消耗" if (total_ammo_cost + total_fuel_cost) > 5000000 else
                          "中等消耗" if (total_ammo_cost + total_fuel_cost) > 1000000 else
                          "低消耗",
    }


@tool
async def calculate_failure_probability(simulation_results: str) -> dict:
    """计算各方案失败概率。基于多次仿真结果进行统计分析，计算各方案在不同敌情下的失败概率和最大可能损失。

    Args:
        simulation_results: 仿真结果 JSON，支持单次或多次结果。单次: {"plan_id": "...", "outcome": "...", "red_losses_pct": 30.0, "blue_losses_pct": 40.0}。多次: [{"outcome": "...", ...}, ...] 或 {"simulations": [...]}。outcome 取值: 红方胜利/红方优势/僵持/蓝方优势/蓝方胜利。
    """
    results_data = json.loads(simulation_results)

    # Support both single result and list of simulation results
    if isinstance(results_data, list):
        simulations = results_data
    else:
        simulations = results_data.get("simulations", [results_data])

    plan_id = simulations[0].get("plan_id", simulations[0].get("red_plan", "unknown")) if simulations else "unknown"
    total_runs = len(simulations)

    # Analyze outcomes across all simulations
    failure_count = 0
    partial_success_count = 0
    success_count = 0
    red_losses = []
    blue_losses = []

    failure_outcomes = {"蓝方胜利", "蓝方优势"}
    partial_outcomes = {"僵持"}
    success_outcomes = {"红方胜利", "红方优势"}

    for sim in simulations:
        outcome = sim.get("outcome", "")
        r_loss = sim.get("red_losses_pct", 0)
        b_loss = sim.get("blue_losses_pct", 0)
        red_losses.append(r_loss)
        blue_losses.append(b_loss)

        if outcome in failure_outcomes:
            failure_count += 1
        elif outcome in partial_outcomes:
            partial_success_count += 1
        else:
            success_count += 1

    # Calculate probabilities
    if total_runs > 0:
        failure_probability = round(failure_count / total_runs, 4)
        partial_probability = round(partial_success_count / total_runs, 4)
        success_probability = round(success_count / total_runs, 4)
        avg_red_loss = round(sum(red_losses) / total_runs, 1)
        avg_blue_loss = round(sum(blue_losses) / total_runs, 1)
        max_red_loss = round(max(red_losses), 1)
        min_red_loss = round(min(red_losses), 1)
    else:
        failure_probability = 0
        partial_probability = 0
        success_probability = 0
        avg_red_loss = 0
        avg_blue_loss = 0
        max_red_loss = 0
        min_red_loss = 0

    # Risk dimensions analysis
    risk_dimensions = []

    # 1. Casualty risk
    casualty_risk = min(avg_red_loss / 100, 1.0)
    risk_dimensions.append({
        "dimension": "人员伤亡风险",
        "probability": round(casualty_risk, 4),
        "severity": "高" if casualty_risk > 0.3 else "中" if casualty_risk > 0.15 else "低",
        "max_loss_pct": max_red_loss,
    })

    # 2. Mission failure risk
    risk_dimensions.append({
        "dimension": "任务失败风险",
        "probability": failure_probability,
        "severity": "高" if failure_probability > 0.3 else "中" if failure_probability > 0.1 else "低",
        "failure_scenarios": failure_count,
    })

    # 3. Force destruction risk (losing more than 50% forces)
    force_destruction_count = sum(1 for r in red_losses if r > 50)
    force_destruction_prob = round(force_destruction_count / total_runs, 4) if total_runs > 0 else 0
    risk_dimensions.append({
        "dimension": "兵力覆灭风险",
        "probability": force_destruction_prob,
        "severity": "高" if force_destruction_prob > 0.2 else "中" if force_destruction_prob > 0.05 else "低",
        "scenarios_above_50pct_loss": force_destruction_count,
    })

    # 4. Stalemate risk
    risk_dimensions.append({
        "dimension": "陷入僵持风险",
        "probability": partial_probability,
        "severity": "高" if partial_probability > 0.4 else "中" if partial_probability > 0.2 else "低",
        "stalemate_scenarios": partial_success_count,
    })

    # Composite risk score (weighted average of dimension probabilities)
    dimension_weights = [0.3, 0.35, 0.2, 0.15]
    dimension_probs = [casualty_risk, failure_probability, force_destruction_prob, partial_probability]
    composite_risk = round(sum(w * p for w, p in zip(dimension_weights, dimension_probs)), 4)

    # Risk level
    if composite_risk > 0.4:
        risk_level = "极高风险"
    elif composite_risk > 0.25:
        risk_level = "高风险"
    elif composite_risk > 0.15:
        risk_level = "中等风险"
    elif composite_risk > 0.05:
        risk_level = "较低风险"
    else:
        risk_level = "低风险"

    return {
        "plan_id": plan_id,
        "total_simulations": total_runs,
        "outcome_distribution": {
            "success": success_count,
            "partial_success": partial_success_count,
            "failure": failure_count,
        },
        "probabilities": {
            "success": success_probability,
            "partial_success": partial_probability,
            "failure": failure_probability,
        },
        "loss_statistics": {
            "avg_own_loss_pct": avg_red_loss,
            "max_own_loss_pct": max_red_loss,
            "min_own_loss_pct": min_red_loss,
            "avg_enemy_loss_pct": avg_blue_loss,
        },
        "risk_dimensions": risk_dimensions,
        "composite_risk_score": composite_risk,
        "risk_level": risk_level,
        "assessment": f"方案综合风险等级为{risk_level}，失败概率{failure_probability * 100:.1f}%",
    }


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


@tool
async def build_evaluation_model(dimensions: str, weights: str) -> dict:
    """建立综合评估指标体系。根据评估维度和权重配置，构建多维度加权评估模型，支持方案量化比较。

    Args:
        dimensions: 评估维度列表 JSON，结构: ["任务达成度", "毁伤效果", "我方伤亡", ...] 或 [{"name": "...", "description": "...", "scale": {"min": 0, "max": 100}}]。
        weights: 权重配置 JSON，结构: {"任务达成度": 0.3, "毁伤效果": 0.25, ...} 或 {"weights": {...}}。
    """
    dimensions_data = json.loads(dimensions)
    weights_data = json.loads(weights)

    # dimensions_data can be a list of dimension names/dicts or a dict with a 'dimensions' key
    if isinstance(dimensions_data, list):
        dim_list = dimensions_data
    else:
        dim_list = dimensions_data.get("dimensions", [])

    # weights_data can be a dict of {dim_name: weight} or a dict with a 'weights' key
    if isinstance(weights_data, dict) and "weights" in weights_data:
        weight_map = weights_data["weights"]
    else:
        weight_map = weights_data

    # Build structured model
    model_dimensions = []
    total_weight = sum(weight_map.values()) if weight_map else 0

    for dim in dim_list:
        if isinstance(dim, str):
            dim_name = dim
            dim_description = dim
            dim_scale = {"min": 0, "max": 100}
        else:
            dim_name = dim.get("name", dim.get("id", ""))
            dim_description = dim.get("description", dim_name)
            dim_scale = dim.get("scale", {"min": 0, "max": 100})

        raw_weight = weight_map.get(dim_name, 1.0)
        normalized_weight = round(raw_weight / total_weight, 4) if total_weight > 0 else 0

        model_dimensions.append({
            "name": dim_name,
            "description": dim_description,
            "weight": raw_weight,
            "normalized_weight": normalized_weight,
            "scale": dim_scale,
        })

    # Validate weights sum
    weight_sum = sum(d["weight"] for d in model_dimensions)

    model = {
        "model_id": "eval_model_001",
        "dimensions": model_dimensions,
        "dimension_names": [d["name"] for d in model_dimensions],
        "weights": {d["name"]: d["weight"] for d in model_dimensions},
        "normalized_weights": {d["name"]: d["normalized_weight"] for d in model_dimensions},
        "total_weight": weight_sum,
        "dimension_count": len(model_dimensions),
        "scoring_method": "weighted_average",
        "notes": f"综合评估模型包含{len(model_dimensions)}个评估维度，总权重{weight_sum}",
    }

    return model


@tool
async def score_and_rank_plans(model: str, evaluations: str) -> dict:
    """对各方案量化评分并排序。使用评估模型对各方案的评估数据进行量化计算，生成综合得分和排名。

    Args:
        model: 评估模型 JSON，可直接使用 build_evaluation_model 的输出。需包含: {"dimension_names": [...], "weights": {...}}。
        evaluations: 方案评估数据 JSON，结构: [{"plan_id": "...", "name": "...", "scores": {"维度名": 85.0, ...}}] 或 {"plans": [...]}。scores 的 key 需与 model 的 dimension_names 对应。
    """
    model_data = json.loads(model)
    evaluations_data = json.loads(evaluations)

    dimension_names = model_data.get("dimension_names", [])
    weights = model_data.get("weights", {})

    # evaluations_data can be a list of plan evaluations or a dict with 'plans' key
    if isinstance(evaluations_data, list):
        plan_evaluations = evaluations_data
    else:
        plan_evaluations = evaluations_data.get("plans", evaluations_data.get("evaluations", []))

    # Prepare items for multi_criteria_rank
    items = []
    for plan_eval in plan_evaluations:
        plan_id = plan_eval.get("plan_id", plan_eval.get("name", "unknown"))
        scores = plan_eval.get("scores", {})

        # If scores are nested (e.g., {dim: {score: X}}), flatten them
        flat_scores = {}
        for dim_name in dimension_names:
            val = scores.get(dim_name, 0)
            if isinstance(val, dict):
                flat_scores[dim_name] = val.get("score", val.get("value", 0))
            else:
                flat_scores[dim_name] = val

        items.append({
            "plan_id": plan_id,
            "name": plan_eval.get("name", plan_id),
            "scores": flat_scores,
        })

    # Use multi_criteria_rank from the scoring engine
    ranked = multi_criteria_rank(items, dimension_names, weights)

    # Add comparative analysis
    if len(ranked) >= 2:
        best = ranked[0]
        second = ranked[1]
        score_gap = round(best["total_score"] - second["total_score"], 2)
        comparative_note = (
            f"排名第一的方案（{best.get('plan_id', best.get('name', ''))}）"
            f"综合得分{best['total_score']}，"
            f"领先第二名{score_gap}分"
        )

        # Find strongest dimensions for each plan
        strengths = {}
        for plan in ranked:
            pid = plan.get("plan_id", plan.get("name", ""))
            dim_scores = plan.get("dimension_scores", {})
            if dim_scores:
                best_dim = max(dim_scores, key=dim_scores.get)
                strengths[pid] = {
                    "strongest_dimension": best_dim,
                    "score": dim_scores[best_dim],
                }
    else:
        comparative_note = "仅有一个方案参与评估"
        strengths = {}

    return {
        "model_id": model_data.get("model_id", "eval_model_001"),
        "plans_evaluated": len(ranked),
        "rankings": ranked,
        "best_plan": ranked[0] if ranked else None,
        "comparative_analysis": {
            "note": comparative_note,
            "plan_strengths": strengths,
        },
        "scoring_method": "weighted_average",
        "dimensions_used": dimension_names,
        "weights_used": weights,
    }

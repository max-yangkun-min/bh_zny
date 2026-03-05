import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.engines.logistics_calc import compute_ammo_consumption, compute_fuel_consumption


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

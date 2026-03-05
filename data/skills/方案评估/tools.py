import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.engines.logistics_calc import compute_fuel_consumption, compute_ammo_consumption
from _common.engines.movement import compute_movement_time


@tool
async def estimate_resource_consumption(plan: str, force_data: str) -> dict:
    """预估方案资源消耗，包括兵力损耗、弹药消耗、时间成本等关键指标。

    Args:
        plan: 作战方案 JSON，结构: {"plan_id": "...", "phases": [{"phase_id": "...", "name": "...", "duration_hours": 4.0, "intensity": 1.0, "distance_km": 10, "terrain": "road", "weather": "clear", "speed_kmh": 30, "units": ["unit_001"]}], "max_time_hours": 24}.
        force_data: 部队数据 JSON，结构: {"units": [{"unit_id": "...", "vehicle_type": "...", "weapon_type": "...", "strength": 100}]} 或 {"forces": [...]}.
    """
    plan_data = json.loads(plan) if isinstance(plan, str) else plan
    force = json.loads(force_data) if isinstance(force_data, str) else force_data

    phases = plan_data.get("phases", [])
    units = force.get("units", force.get("forces", []))

    # Build unit lookup
    unit_lookup = {}
    for u in units:
        uid = u.get("unit_id") or u.get("id", "")
        unit_lookup[uid] = u

    total_ammo_consumption = []
    total_fuel_consumption = []
    phase_estimates = []
    total_time_hours = 0.0

    for phase in phases:
        phase_id = phase.get("phase_id") or phase.get("id", "unknown")
        phase_name = phase.get("name", phase_id)
        duration_hours = phase.get("duration_hours", phase.get("duration", 4.0))
        intensity = phase.get("intensity", 1.0)
        distance_km = phase.get("distance_km", phase.get("movement_distance", 0))
        terrain = phase.get("terrain", "road")
        weather = phase.get("weather", "clear")

        phase_ammo = []
        phase_fuel = []
        phase_personnel_risk = 0

        involved_units = phase.get("units", phase.get("unit_ids", list(unit_lookup.keys())))

        for uid in involved_units:
            unit = unit_lookup.get(uid, {})
            vehicle_type = unit.get("vehicle_type", unit.get("type", "default"))
            weapon_type = unit.get("weapon_type", unit.get("primary_weapon", "default"))
            personnel = unit.get("strength", unit.get("personnel", 100))

            # Ammo consumption
            ammo_result = compute_ammo_consumption(
                weapon_type=weapon_type,
                combat_hours=duration_hours,
                intensity=intensity,
            )
            ammo_result["unit_id"] = uid
            phase_ammo.append(ammo_result)
            total_ammo_consumption.append(ammo_result)

            # Fuel consumption
            if distance_km > 0:
                fuel_result = compute_fuel_consumption(
                    vehicle_type=vehicle_type,
                    distance_km=distance_km,
                )
                fuel_result["unit_id"] = uid
                phase_fuel.append(fuel_result)
                total_fuel_consumption.append(fuel_result)

            # Estimate personnel attrition (rough model: intensity * duration * base_rate)
            base_attrition_rate = 0.02  # 2% per combat hour at full intensity
            estimated_casualties = int(personnel * base_attrition_rate * duration_hours * intensity)
            phase_personnel_risk += estimated_casualties

        # Time estimate for movement
        if distance_km > 0:
            speed_kmh = phase.get("speed_kmh", 30)
            move_time = compute_movement_time(distance_km, speed_kmh, terrain, weather)
            movement_hours = move_time["time_hours"]
        else:
            movement_hours = 0

        phase_total_time = max(duration_hours, movement_hours)
        total_time_hours += phase_total_time

        phase_estimates.append({
            "phase_id": phase_id,
            "phase_name": phase_name,
            "duration_hours": duration_hours,
            "movement_hours": movement_hours,
            "total_phase_time_hours": round(phase_total_time, 2),
            "ammo_consumption": phase_ammo,
            "fuel_consumption": phase_fuel,
            "total_ammo_rounds": sum(a.get("total_rounds", 0) for a in phase_ammo),
            "total_fuel_liters": round(sum(f.get("consumption_liters", 0) for f in phase_fuel), 1),
            "estimated_casualties": phase_personnel_risk,
        })

    # Aggregate totals
    grand_total_ammo = sum(a.get("total_rounds", 0) for a in total_ammo_consumption)
    grand_total_fuel = round(sum(f.get("consumption_liters", 0) for f in total_fuel_consumption), 1)
    grand_total_casualties = sum(p.get("estimated_casualties", 0) for p in phase_estimates)

    # Sustainability assessment
    if grand_total_ammo > 5000:
        ammo_risk = "high"
    elif grand_total_ammo > 2000:
        ammo_risk = "medium"
    else:
        ammo_risk = "low"

    if grand_total_fuel > 50000:
        fuel_risk = "high"
    elif grand_total_fuel > 20000:
        fuel_risk = "medium"
    else:
        fuel_risk = "low"

    return {
        "plan_id": plan_data.get("plan_id", plan_data.get("id", "unknown")),
        "phases": phase_estimates,
        "total_time_hours": round(total_time_hours, 2),
        "total_ammo_rounds": grand_total_ammo,
        "total_fuel_liters": grand_total_fuel,
        "estimated_total_casualties": grand_total_casualties,
        "sustainability_assessment": {
            "ammo_risk": ammo_risk,
            "fuel_risk": fuel_risk,
            "time_feasibility": "feasible" if total_time_hours <= plan_data.get("max_time_hours", 999) else "at_risk",
        },
        "summary": (
            f"方案预计总耗时 {round(total_time_hours, 1)} 小时，"
            f"弹药消耗 {grand_total_ammo} 发，"
            f"燃料消耗 {grand_total_fuel} 升，"
            f"预估人员损失 {grand_total_casualties} 人。"
        ),
    }

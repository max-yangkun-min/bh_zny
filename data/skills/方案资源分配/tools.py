import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture
from _common.engines.ballistics import compute_pk, compute_ammo_required
from _common.engines.logistics_calc import compute_fuel_consumption, compute_ammo_consumption
from _common.engines.movement import compute_movement_time


@tool
async def allocate_ammunition(fire_plan: str, ammo_pool: str) -> dict:
    """根据火力计划分配弹药，计算各地域火力密度，确保弹药供应满足作战需求。

    Args:
        fire_plan: 火力计划 JSON，结构: {"targets": [{"target_id": "...", "name": "...", "desired_pk": 0.8, "ammo_type": "..."}]} 或 {"targets": [{"id": "...", "preferred_ammo": "..."}]}.
        ammo_pool: 弹药库存 JSON，结构: {"items": {"ammo_type": quantity}} 或 {"items": [{"ammo_type": "...", "quantity": N, "pk_single": 0.3}]} 或 {"ammo": [...]}.
    """
    plan = json.loads(fire_plan) if isinstance(fire_plan, str) else fire_plan
    pool = json.loads(ammo_pool) if isinstance(ammo_pool, str) else ammo_pool

    # Load ammo catalog for pk_single values
    try:
        ammo_catalog = load_fixture("ammo_catalog")
        if isinstance(ammo_catalog, dict) and "records" in ammo_catalog:
            catalog_records = ammo_catalog["records"]
        elif isinstance(ammo_catalog, list):
            catalog_records = ammo_catalog
        else:
            catalog_records = list(ammo_catalog.values()) if isinstance(ammo_catalog, dict) else []
    except Exception:
        catalog_records = []

    # Build a lookup from ammo type to catalog info (pk_single, etc.)
    catalog_lookup = {}
    for rec in catalog_records:
        ammo_type = rec.get("ammo_type") or rec.get("type") or rec.get("name", "")
        if ammo_type:
            catalog_lookup[ammo_type] = rec

    # Build available pool: {ammo_type: {"quantity": N, "pk_single": float, ...}}
    available = {}
    pool_items = pool.get("items", pool.get("ammo", []))
    if isinstance(pool_items, dict):
        for atype, qty in pool_items.items():
            pk_single = catalog_lookup.get(atype, {}).get("pk_single", 0.3)
            available[atype] = {"quantity": qty, "pk_single": pk_single}
    elif isinstance(pool_items, list):
        for item in pool_items:
            atype = item.get("ammo_type") or item.get("type") or item.get("name", "unknown")
            qty = item.get("quantity", 0)
            pk_single = item.get("pk_single", catalog_lookup.get(atype, {}).get("pk_single", 0.3))
            available[atype] = {"quantity": qty, "pk_single": pk_single}

    targets = plan.get("targets", [])
    allocations = []
    total_allocated = 0
    shortfalls = []

    for target in targets:
        target_id = target.get("target_id") or target.get("id", "unknown")
        target_name = target.get("name", target_id)
        desired_pk = target.get("desired_pk", 0.8)
        preferred_ammo = target.get("ammo_type") or target.get("preferred_ammo", None)

        # Find best ammo for this target: prefer specified, then highest pk_single with stock
        best_ammo = None
        best_pk_single = 0.0

        if preferred_ammo and preferred_ammo in available and available[preferred_ammo]["quantity"] > 0:
            best_ammo = preferred_ammo
            best_pk_single = available[preferred_ammo]["pk_single"]
        else:
            # Select ammo with the highest pk_single that still has stock
            for atype, info in available.items():
                if info["quantity"] > 0 and info["pk_single"] > best_pk_single:
                    best_ammo = atype
                    best_pk_single = info["pk_single"]

        if best_ammo is None or best_pk_single <= 0:
            shortfalls.append({
                "target_id": target_id,
                "target_name": target_name,
                "desired_pk": desired_pk,
                "reason": "无可用弹药或所有弹药毁伤概率为零",
            })
            allocations.append({
                "target_id": target_id,
                "target_name": target_name,
                "ammo_type": None,
                "rounds_required": 0,
                "rounds_allocated": 0,
                "achieved_pk": 0.0,
                "status": "unallocated",
            })
            continue

        # Compute required rounds
        rounds_required = compute_ammo_required(desired_pk, best_pk_single)
        rounds_available = available[best_ammo]["quantity"]
        rounds_allocated = min(rounds_required, rounds_available)

        # Deduct from pool
        available[best_ammo]["quantity"] -= rounds_allocated

        # Compute achieved pk with allocated rounds
        achieved_pk = compute_pk(best_pk_single, rounds_allocated)

        status = "fully_allocated" if rounds_allocated >= rounds_required else "partial"
        if rounds_allocated < rounds_required:
            shortfalls.append({
                "target_id": target_id,
                "target_name": target_name,
                "desired_pk": desired_pk,
                "achieved_pk": achieved_pk,
                "shortfall_rounds": rounds_required - rounds_allocated,
                "reason": f"弹药 {best_ammo} 库存不足",
            })

        total_allocated += rounds_allocated
        allocations.append({
            "target_id": target_id,
            "target_name": target_name,
            "ammo_type": best_ammo,
            "pk_single": best_pk_single,
            "rounds_required": rounds_required,
            "rounds_allocated": rounds_allocated,
            "achieved_pk": achieved_pk,
            "desired_pk": desired_pk,
            "status": status,
        })

    # Remaining pool
    remaining_pool = {atype: info["quantity"] for atype, info in available.items()}

    return {
        "allocations": allocations,
        "total_rounds_allocated": total_allocated,
        "targets_count": len(targets),
        "fully_allocated_count": sum(1 for a in allocations if a["status"] == "fully_allocated"),
        "partial_count": sum(1 for a in allocations if a["status"] == "partial"),
        "unallocated_count": sum(1 for a in allocations if a["status"] == "unallocated"),
        "shortfalls": shortfalls,
        "remaining_pool": remaining_pool,
    }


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

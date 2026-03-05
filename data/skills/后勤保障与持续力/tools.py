import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture
from _common.engines.logistics_calc import compute_sustainment_duration


@tool
async def assess_logistics_capability(unit_ids: str) -> dict:
    """评估指定部队的后勤、装备、卫勤等各类保障能力。

    Args:
        unit_ids: 部队 ID 列表 JSON，结构: ["unit_001", "unit_002"].
    """
    ids = json.loads(unit_ids)
    id_set = set(ids)

    # Get equipment status for these units
    eq_data = load_fixture("equipment_status")
    eq_records = eq_data.get("records", []) if isinstance(eq_data, dict) else eq_data
    eq_matched = [r for r in eq_records if r.get("unit_id") in id_set]

    # Get fuel specs
    fuel_data = load_fixture("fuel_specs")
    fuel_records = fuel_data.get("records", []) if isinstance(fuel_data, dict) else fuel_data
    depots = fuel_data.get("depots", []) if isinstance(fuel_data, dict) else []

    # Equipment readiness
    total_eq = sum(r.get("total", 0) for r in eq_matched)
    operational_eq = sum(r.get("operational", 0) for r in eq_matched)
    eq_readiness = round(operational_eq / total_eq, 3) if total_eq > 0 else 0

    # Fuel availability from depots
    total_fuel_stock = sum(d.get("current_stock_liters", 0) for d in depots)
    total_fuel_capacity = sum(d.get("capacity_liters", 0) for d in depots)
    fuel_fill_rate = round(total_fuel_stock / total_fuel_capacity, 3) if total_fuel_capacity > 0 else 0

    return {
        "unit_ids": ids,
        "equipment_readiness": eq_readiness,
        "equipment_total": total_eq,
        "equipment_operational": operational_eq,
        "fuel_stock_liters": total_fuel_stock,
        "fuel_capacity_liters": total_fuel_capacity,
        "fuel_fill_rate": fuel_fill_rate,
        "depots": depots,
        "fuel_specs": fuel_records,
    }


@tool
async def calculate_sustainment_duration(logistics: str, consumption_rate: str) -> dict:
    """根据保障能力和消耗速率计算持续作战时间。

    Args:
        logistics: 当前保障资源 JSON，传给 compute_sustainment_duration 的 on_hand 参数.
        consumption_rate: 消耗速率 JSON，传给 compute_sustainment_duration 的 rates 参数.
    """
    on_hand = json.loads(logistics)
    rates = json.loads(consumption_rate)
    result = compute_sustainment_duration(on_hand, rates)
    return result

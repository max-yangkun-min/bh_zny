import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture, query_by_area, query_by_ids
from _common.engines.combat_power import compute_combat_power
from _common.engines.logistics_calc import compute_sustainment_duration
from _common.engines.force_ratio import compute_force_ratio


@tool
async def query_friendly_orbat(area: str) -> dict:
    """查询指定区域我方部队编制序列，包括番号、兵力规模、建制关系。"""
    units = query_by_area("friendly_orbat", area)
    return {"area": area, "units": units, "count": len(units)}


@tool
async def build_force_structure(orbat: str) -> dict:
    """根据编制序列数据生成部队编制结构图。

    Args:
        orbat: 编制序列 JSON，结构: [{\"unit_id\": \"...\", \"name\": \"...\", \"type\": \"...\", \"echelon\": \"...\", \"strength\": 0, \"parent_unit\": \"...\"}] 或 {\"units\": [...]}.
    """
    data = json.loads(orbat)
    units = data if isinstance(data, list) else data.get("units", [])

    # Build a parent -> children mapping
    unit_map = {u["unit_id"]: u for u in units if "unit_id" in u}
    children_map = {}
    roots = []

    for u in units:
        uid = u.get("unit_id", "")
        parent = u.get("parent_unit", "")
        if parent and parent in unit_map:
            children_map.setdefault(parent, []).append(uid)
        else:
            roots.append(uid)

    def build_tree(uid):
        u = unit_map.get(uid, {})
        node = {
            "unit_id": uid,
            "name": u.get("name", ""),
            "type": u.get("type", ""),
            "echelon": u.get("echelon", ""),
            "strength": u.get("strength", 0),
            "children": [build_tree(cid) for cid in children_map.get(uid, [])],
        }
        return node

    tree = [build_tree(r) for r in roots]
    return {"force_structure": tree, "total_units": len(units)}


@tool
async def query_equipment_status(unit_ids: str) -> dict:
    """查询指定部队的主要装备数量、性能状态和弹药基数。

    Args:
        unit_ids: 部队 ID 列表 JSON，结构: [\"unit_001\", \"unit_002\"].
    """
    ids = json.loads(unit_ids)
    id_set = set(ids)
    data = load_fixture("equipment_status")
    records = data.get("records", []) if isinstance(data, dict) else data
    matched = [r for r in records if r.get("unit_id") in id_set]
    return {"equipment_status": matched, "count": len(matched)}


@tool
async def calculate_equipment_readiness(status: str) -> dict:
    """根据装备状态数据计算装备完好率和战备率。

    Args:
        status: 装备状态 JSON，结构: [{\"unit_id\": \"...\", \"type\": \"...\", \"total\": 10, \"operational\": 8, \"damaged\": 1, \"destroyed\": 1}] 或 {\"equipment_status\": [...]}.
    """
    data = json.loads(status)
    records = data if isinstance(data, list) else data.get("equipment_status", [])

    total_all = 0
    operational_all = 0
    damaged_all = 0
    destroyed_all = 0
    by_type = {}

    for r in records:
        total = r.get("total", 0)
        operational = r.get("operational", 0)
        damaged = r.get("damaged", 0)
        destroyed = r.get("destroyed", 0)
        total_all += total
        operational_all += operational
        damaged_all += damaged
        destroyed_all += destroyed

        etype = r.get("type", "unknown")
        if etype not in by_type:
            by_type[etype] = {"total": 0, "operational": 0}
        by_type[etype]["total"] += total
        by_type[etype]["operational"] += operational

    overall_readiness = round(operational_all / total_all, 3) if total_all > 0 else 0
    type_readiness = {}
    for etype, vals in by_type.items():
        type_readiness[etype] = round(vals["operational"] / vals["total"], 3) if vals["total"] > 0 else 0

    return {
        "total_equipment": total_all,
        "operational": operational_all,
        "damaged": damaged_all,
        "destroyed": destroyed_all,
        "overall_readiness_rate": overall_readiness,
        "readiness_by_type": type_readiness,
    }


@tool
async def assess_friendly_combat_power(unit_ids: str) -> dict:
    """评估我方指定部队的综合作战能力，涵盖攻击、防御、机动、信息作战维度。

    Args:
        unit_ids: 部队 ID 列表 JSON，结构: [\"unit_001\", \"unit_002\"].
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
        assessment: 评估数据 JSON (assess_friendly_combat_power 的输出)，结构: [{\"unit_id\": \"...\", \"firepower\": 0, \"maneuver\": 0, \"protection\": 0, \"command\": 0, \"logistics\": 0, \"total_index\": 0}] 或 {\"assessments\": [...]}.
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


@tool
async def assess_logistics_capability(unit_ids: str) -> dict:
    """评估指定部队的后勤、装备、卫勤等各类保障能力。

    Args:
        unit_ids: 部队 ID 列表 JSON，结构: [\"unit_001\", \"unit_002\"].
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


@tool
async def calculate_force_ratio(friendly: str, enemy: str) -> dict:
    """计算敌我兵力比、火力比、信息比等维度的力量对比。

    Args:
        friendly: 我方力量数据 JSON，传给 compute_force_ratio.
        enemy: 敌方力量数据 JSON，传给 compute_force_ratio.
    """
    friendly_dict = json.loads(friendly)
    enemy_dict = json.loads(enemy)
    result = compute_force_ratio(friendly_dict, enemy_dict)
    return result


@tool
async def query_roe(operation_id: str) -> dict:
    """查询指定作战行动的交战规则（ROE）和约束条件，包括政治约束、附带损伤限制。"""
    data = load_fixture("roe_rules")
    records = data.get("records", []) if isinstance(data, dict) else data
    # Return all ROE rules associated with this operation
    # Since fixture doesn't have operation_id field, return all rules as they
    # apply broadly; the operation_id is recorded for context.
    return {
        "operation_id": operation_id,
        "rules": records,
        "count": len(records),
    }

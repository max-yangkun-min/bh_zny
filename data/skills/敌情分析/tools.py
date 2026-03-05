import json, sys
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture, query_by_area, query_by_ids
from _common.engines.combat_power import compute_combat_power

# --- from 1-2-1-enemy-system-analysis ---
# Mapping from system_type to the unit types that belong to each system
_SYSTEM_TYPE_MAP = {
    "command": ["signal", "electronic_warfare", "reconnaissance"],
    "firepower": ["artillery", "rocket_artillery", "missile", "armor"],
    "info": ["signal", "electronic_warfare", "uav", "reconnaissance"],
    "logistics": ["logistics", "medical", "engineer"],
    "protection": ["air_defense", "chemical", "engineer", "military_police"],
}


@tool
async def analyze_enemy_system(area: str, system_type: Literal["command", "firepower", "info", "logistics", "protection"]) -> dict:
    """分析敌指定体系的结构与能力。"""
    units = query_by_area("enemy_orbat", area)
    relevant_types = _SYSTEM_TYPE_MAP.get(system_type, [])
    system_units = [u for u in units if u.get("type") in relevant_types]

    total_strength = sum(u.get("strength", 0) for u in system_units)
    total_equipment = sum(u.get("equipment_count", 0) for u in system_units)
    avg_training = (
        round(sum(u.get("training_level", 0) for u in system_units) / len(system_units), 1)
        if system_units else 0
    )
    avg_morale = (
        round(sum(u.get("morale", 0) for u in system_units) / len(system_units), 1)
        if system_units else 0
    )

    return {
        "area": area,
        "system_type": system_type,
        "units": system_units,
        "unit_count": len(system_units),
        "total_strength": total_strength,
        "total_equipment": total_equipment,
        "avg_training_level": avg_training,
        "avg_morale": avg_morale,
        "assessment": (
            "强" if avg_training >= 75 else "中" if avg_training >= 60 else "弱"
        ),
    }


@tool
async def query_enemy_orbat(area: str) -> dict:
    """查询指定区域敌编制序列（Order of Battle），包括部队番号、兵力规模、部署位置。"""
    units = query_by_area("enemy_orbat", area)
    return {"area": area, "units": units, "count": len(units)}


@tool
async def analyze_deployment_pattern(orbat: str, terrain: str) -> dict:
    """根据编制序列和地形数据分析敌部署态势和纵深配置。

    Args:
        orbat: 敌编制序列 JSON，结构: [{"unit_id": "...", "position": {"lat": 0, "lon": 0}, "status": "deployed|reserve", "strength": 100}] 或 {"units": [...]}。
        terrain: 地形数据 JSON，结构: [{"terrain_type": "mountain|urban|...", ...}] 或 {"cells": [...]}。
    """
    orbat_data = json.loads(orbat)
    terrain_data = json.loads(terrain)

    units = orbat_data if isinstance(orbat_data, list) else orbat_data.get("units", [])
    cells = terrain_data if isinstance(terrain_data, list) else terrain_data.get("cells", [])

    if not units:
        return {"error": "No units provided", "deployment_pattern": "unknown"}

    # Compute deployment depth from latitude spread
    lats = [u["position"]["lat"] for u in units if "position" in u]
    lons = [u["position"]["lon"] for u in units if "position" in u]

    lat_spread = max(lats) - min(lats) if lats else 0
    lon_spread = max(lons) - min(lons) if lons else 0
    depth_km = round(lat_spread * 111, 1)  # rough degree-to-km
    width_km = round(lon_spread * 85, 1)

    # Classify echelons
    first_echelon = [u for u in units if u.get("status") == "deployed"]
    second_echelon = [u for u in units if u.get("status") == "reserve"]

    # Determine pattern
    if depth_km > 30:
        pattern = "纵深梯次配置"
    elif width_km > depth_km * 1.5:
        pattern = "横向线式配置"
    else:
        pattern = "集中配置"

    # Terrain correlation
    terrain_summary = {}
    for c in cells:
        tt = c.get("terrain_type", "unknown")
        terrain_summary[tt] = terrain_summary.get(tt, 0) + 1

    return {
        "deployment_depth_km": depth_km,
        "deployment_width_km": width_km,
        "pattern": pattern,
        "first_echelon_count": len(first_echelon),
        "second_echelon_count": len(second_echelon),
        "first_echelon_strength": sum(u.get("strength", 0) for u in first_echelon),
        "second_echelon_strength": sum(u.get("strength", 0) for u in second_echelon),
        "terrain_distribution": terrain_summary,
        "total_units": len(units),
    }


@tool
async def query_equipment_specs(equipment_ids: str) -> dict:
    """查询指定装备的性能参数，包括型号、射程、精度、机动性等。

    Args:
        equipment_ids: 装备 ID 列表 JSON，结构: ["EQ-001", "EQ-002"]。
    """
    ids = json.loads(equipment_ids)
    records = query_by_ids("equipment_catalog", ids)
    return {"equipment": records, "count": len(records)}


@tool
async def compare_equipment(own_equipment: str, enemy_equipment: str) -> dict:
    """对比敌我装备技术优劣势，输出对比矩阵。

    Args:
        own_equipment: 我方装备 JSON，单个装备 {"name": "...", "max_range_km": 0, "speed_kmh": 0, ...} 或装备列表 [...]。对比维度: max_range_km, speed_kmh, armor_mm, firepower_index, weight_tons。
        enemy_equipment: 敌方装备 JSON，结构同 own_equipment。
    """
    own = json.loads(own_equipment)
    enemy = json.loads(enemy_equipment)

    own_list = own if isinstance(own, list) else [own]
    enemy_list = enemy if isinstance(enemy, list) else [enemy]

    comparison_dimensions = [
        "max_range_km", "speed_kmh", "armor_mm", "firepower_index", "weight_tons"
    ]

    comparisons = []
    for o in own_list:
        for e in enemy_list:
            row = {
                "own_name": o.get("name", o.get("equipment_id", "")),
                "enemy_name": e.get("name", e.get("equipment_id", "")),
                "dimensions": {},
            }
            for dim in comparison_dimensions:
                o_val = o.get(dim, 0)
                e_val = e.get(dim, 0)
                if e_val > 0:
                    ratio = round(o_val / e_val, 2)
                else:
                    ratio = 999.0 if o_val > 0 else 1.0
                if ratio > 1.1:
                    assessment = "我方优势"
                elif ratio < 0.9:
                    assessment = "敌方优势"
                else:
                    assessment = "基本持平"
                row["dimensions"][dim] = {
                    "own_value": o_val,
                    "enemy_value": e_val,
                    "ratio": ratio,
                    "assessment": assessment,
                }
            comparisons.append(row)

    return {"comparisons": comparisons, "count": len(comparisons)}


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

    strength = unit.get("strength", 100)
    equipment = unit.get("equipment_count", 10)
    training = unit.get("training_level", 50)
    morale = unit.get("morale", 50)
    logistics_readiness = unit.get("logistics_readiness", 50)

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

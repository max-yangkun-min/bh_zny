import sys
from pathlib import Path
from typing import Literal

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import query_by_area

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

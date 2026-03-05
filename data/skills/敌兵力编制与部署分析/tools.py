import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import query_by_area


@tool
async def query_enemy_orbat(area: str) -> dict:
    """查询指定区域敌编制序列（Order of Battle），包括部队番号、兵力规模、部署位置。"""
    units = query_by_area("enemy_orbat", area)
    return {"area": area, "units": units, "count": len(units)}


@tool
async def analyze_deployment_pattern(orbat: str, terrain: str) -> dict:
    """根据编制序列和地形数据分析敌部署态势和纵深配置。

    Args:
        orbat: 敌编制序列 JSON，结构: [{"unit_id": "...", "position": {"lat": 0, "lon": 0}, "status": "deployed|reserve", "strength": 100}] 或 {"units": [...]}.
        terrain: 地形数据 JSON，结构: [{"terrain_type": "mountain|urban|...", ...}] 或 {"cells": [...]}.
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

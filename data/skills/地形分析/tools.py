import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture


@tool
async def query_terrain_data(area: str) -> dict:
    """查询指定区域的地形DEM数据和地貌特征信息。"""
    data = load_fixture("terrain_grid")
    cells = data.get("cells", [])
    if area and area != "*":
        area_lower = area.lower()
        filtered = [c for c in cells if area_lower in json.dumps(c, ensure_ascii=False).lower()]
    else:
        filtered = cells
    return {"area": area, "cells": filtered, "count": len(filtered)}


@tool
async def analyze_key_terrain(area: str) -> dict:
    """识别指定区域的关键地形，包括制高点、隘口、渡口等。"""
    data = load_fixture("terrain_grid")
    key_terrain = data.get("key_terrain", [])
    if area and area != "*":
        area_lower = area.lower()
        filtered = [kt for kt in key_terrain if area_lower in json.dumps(kt, ensure_ascii=False).lower()]
    else:
        filtered = key_terrain
    return {"area": area, "key_terrain": filtered, "count": len(filtered)}


@tool
async def analyze_trafficability(area: str, vehicle_types: str) -> dict:
    """分析指定区域对各类车辆的通行能力和遮蔽条件。

    Args:
        area: 区域名称或 \"*\" 表示全部.
        vehicle_types: 车辆类型列表 JSON，结构: [\"tank\", \"ifv\", \"apc\", \"truck\", \"jeep\", \"artillery_sp\", \"helicopter\"]. 支持的车辆类型即为此列表中的值.
    """
    data = load_fixture("terrain_grid")
    cells = data.get("cells", [])
    vtypes = json.loads(vehicle_types)

    if area and area != "*":
        area_lower = area.lower()
        cells = [c for c in cells if area_lower in json.dumps(c, ensure_ascii=False).lower()]

    # Vehicle type weight factors (heavier vehicles need better trafficability)
    _vehicle_weight = {
        "tank": 0.8,
        "ifv": 0.7,
        "apc": 0.65,
        "truck": 0.5,
        "jeep": 0.3,
        "artillery_sp": 0.75,
        "helicopter": 0.0,  # not terrain-dependent
    }

    results = {}
    for vt in vtypes:
        weight_threshold = _vehicle_weight.get(vt, 0.5)
        passable_cells = []
        impassable_cells = []
        for c in cells:
            traff = c.get("trafficability", 0)
            if vt == "helicopter" or traff >= weight_threshold:
                passable_cells.append(c.get("cell_id", ""))
            else:
                impassable_cells.append(c.get("cell_id", ""))
        avg_traff = round(
            sum(c.get("trafficability", 0) for c in cells) / len(cells), 2
        ) if cells else 0
        avg_concealment = round(
            sum(c.get("concealment", 0) for c in cells) / len(cells), 2
        ) if cells else 0
        results[vt] = {
            "passable_cells": len(passable_cells),
            "impassable_cells": len(impassable_cells),
            "passability_rate": round(len(passable_cells) / len(cells), 2) if cells else 0,
            "avg_trafficability": avg_traff,
            "avg_concealment": avg_concealment,
        }

    return {"area": area, "vehicle_trafficability": results, "total_cells": len(cells)}

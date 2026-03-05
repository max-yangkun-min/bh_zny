import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture, query_by_area


@tool
async def query_terrain_data(area: str) -> dict:
    """查询指定区域的地形DEM数据和地貌特征信息。"""
    data = load_fixture("terrain_grid")
    cells = data.get("cells", [])
    if area and area != "*":
        area_lower = area.lower()
        filtered = [c for c in cells if area_lower in json.dumps(c, ensure_ascii=False).lower()]
        if not filtered:
            filtered = cells  # fallback: return all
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
        if not filtered:
            filtered = key_terrain  # fallback: return all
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
        filtered = [c for c in cells if area_lower in json.dumps(c, ensure_ascii=False).lower()]
        if filtered:
            cells = filtered  # only narrow if match found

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


@tool
async def query_weather_data(area: str, time_range: str) -> dict:
    """查询指定区域和时间范围的气象水文数据，包括天气、能见度、风向风速等。"""
    data = load_fixture("weather_conditions")
    records = data.get("records", []) if isinstance(data, dict) else data

    # Filter by area
    if area and area != "*":
        area_lower = area.lower()
        filtered = [r for r in records if area_lower in r.get("area", "").lower()]
        if filtered:
            records = filtered  # only narrow if match found

    # Filter by time range (expected format: "start,end" or just a date substring)
    if time_range and time_range != "*":
        parts = time_range.split(",")
        if len(parts) == 2:
            start, end = parts[0].strip(), parts[1].strip()
            records = [
                r for r in records
                if start <= r.get("time", "") <= end
            ]
        else:
            tr_lower = time_range.strip().lower()
            records = [r for r in records if tr_lower in r.get("time", "").lower()]

    return {"area": area, "time_range": time_range, "weather_data": records, "count": len(records)}


@tool
async def analyze_electromagnetic_env(area: str) -> dict:
    """分析指定区域的电磁环境态势，包括频谱占用和电磁兼容性。"""
    data = load_fixture("electromagnetic_env")
    records = data.get("records", []) if isinstance(data, dict) else data

    if area and area != "*":
        area_lower = area.lower()
        filtered = [r for r in records if area_lower in r.get("area", "").lower()]
        if not filtered:
            filtered = records  # fallback: return all
    else:
        filtered = records

    return {"area": area, "electromagnetic_environment": filtered, "count": len(filtered)}


@tool
async def detect_interference_sources(area: str) -> dict:
    """检测指定区域的电磁干扰源分布及其影响范围。"""
    data = load_fixture("electromagnetic_env")
    sources = data.get("interference_sources", []) if isinstance(data, dict) else []

    if area and area != "*":
        area_lower = area.lower()
        filtered = [s for s in sources if area_lower in json.dumps(s, ensure_ascii=False).lower()]
        if not filtered:
            filtered = sources  # fallback: return all
    else:
        filtered = sources

    return {"area": area, "interference_sources": filtered, "count": len(filtered)}


@tool
async def query_civilian_facilities(area: str) -> dict:
    """查询指定区域的重要民用设施分布，包括医院、学校、宗教场所等。"""
    records = query_by_area("civilian_facilities", area)
    return {"area": area, "facilities": records, "count": len(records)}


@tool
async def analyze_population_density(area: str) -> dict:
    """分析指定区域的平民密度分布和文化宗教因素。"""
    records = query_by_area("civilian_facilities", area)

    total_population = sum(r.get("population", 0) for r in records)
    facility_count = len(records)

    # Group by type
    by_type = {}
    for r in records:
        ft = r.get("type", "unknown")
        if ft not in by_type:
            by_type[ft] = {"count": 0, "population": 0}
        by_type[ft]["count"] += 1
        by_type[ft]["population"] += r.get("population", 0)

    protected_count = sum(1 for r in records if r.get("protected_status", False))

    # Rough area estimate: use the bounding box of facility positions (in km^2)
    lats = [r["position"]["lat"] for r in records if "position" in r]
    lons = [r["position"]["lon"] for r in records if "position" in r]
    if len(lats) >= 2:
        lat_span = (max(lats) - min(lats)) * 111
        lon_span = (max(lons) - min(lons)) * 85
        area_km2 = max(lat_span * lon_span, 1)
    else:
        area_km2 = 1

    density = round(total_population / area_km2, 1)

    return {
        "area": area,
        "total_population": total_population,
        "facility_count": facility_count,
        "protected_facilities": protected_count,
        "estimated_area_km2": round(area_km2, 1),
        "population_density_per_km2": density,
        "facilities_by_type": by_type,
    }


@tool
async def assess_air_superiority(area: str) -> dict:
    """评估指定区域的制空权态势，分析空中威胁和防空覆盖。"""
    data = load_fixture("space_assets")
    air_assets = data.get("air_assets", {}) if isinstance(data, dict) else {}

    friendly = air_assets.get("friendly", {})
    enemy = air_assets.get("enemy", {})

    # Compute air superiority ratio
    f_fighters = friendly.get("fighters", 0)
    e_fighters = enemy.get("fighters", 0)
    fighter_ratio = round(f_fighters / e_fighters, 2) if e_fighters > 0 else 999.0

    f_sam = friendly.get("sam_batteries", 0)
    e_sam = enemy.get("sam_batteries", 0)
    sam_ratio = round(f_sam / e_sam, 2) if e_sam > 0 else 999.0

    f_total = f_fighters + friendly.get("bombers", 0) + friendly.get("awacs", 0)
    e_total = e_fighters + enemy.get("bombers", 0) + enemy.get("awacs", 0)
    overall_ratio = round(f_total / e_total, 2) if e_total > 0 else 999.0

    if overall_ratio >= 2.0:
        assessment = "制空权优势"
    elif overall_ratio >= 1.2:
        assessment = "局部空中优势"
    elif overall_ratio >= 0.8:
        assessment = "空中均势"
    else:
        assessment = "空中劣势"

    return {
        "area": area,
        "friendly_air": friendly,
        "enemy_air": enemy,
        "fighter_ratio": fighter_ratio,
        "sam_ratio": sam_ratio,
        "overall_air_ratio": overall_ratio,
        "assessment": assessment,
    }


@tool
async def query_space_assets(area: str, time_range: str) -> dict:
    """查询指定区域和时间范围内可用的太空资产，包括卫星过顶窗口等。"""
    data = load_fixture("space_assets")
    records = data.get("records", []) if isinstance(data, dict) else data

    if area and area != "*":
        area_lower = area.lower()
        filtered = [
            r for r in records
            if area_lower in r.get("coverage_area", "").lower()
            or r.get("coverage_area", "") == "全域"
        ]
        if not filtered:
            filtered = records  # fallback: return all
    else:
        filtered = records

    return {
        "area": area,
        "time_range": time_range,
        "space_assets": filtered,
        "count": len(filtered),
    }

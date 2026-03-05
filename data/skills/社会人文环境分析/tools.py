import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import query_by_area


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

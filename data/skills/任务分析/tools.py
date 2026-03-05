import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture, query_by_area


@tool
async def query_adjacent_forces(area: str) -> dict:
    """查询指定区域友邻部队的部署位置和任务信息。"""
    units = query_by_area("friendly_orbat", area)
    adjacent_forces = []
    for u in units:
        pos = u.get("position", {})
        lat = pos.get("lat", 0)
        lon = pos.get("lon", 0)
        # Derive a rough direction label from position
        if lat >= 40.2:
            ns = "北"
        elif lat <= 40.0:
            ns = "南"
        else:
            ns = "中"
        if lon >= 117.05:
            ew = "东"
        elif lon <= 116.9:
            ew = "西"
        else:
            ew = ""
        direction = ns + ew if ns or ew else "中央"
        adjacent_forces.append({
            "unit_id": u.get("unit_id"),
            "name": u.get("name"),
            "type": u.get("type"),
            "echelon": u.get("echelon"),
            "strength": u.get("strength"),
            "position": pos,
            "status": u.get("status"),
            "direction": direction,
            "parent_unit": u.get("parent_unit"),
        })
    return {"area": area, "adjacent_forces": adjacent_forces, "count": len(adjacent_forces)}

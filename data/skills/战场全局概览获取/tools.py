"""战场全局概览获取 — get_battlefield_overview 工具，获取当前战场全局态势概览。"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture, query_by_area


@tool
async def get_battlefield_overview(area: str = "作战区域") -> dict:
    """获取当前战场全局态势概览，包括战线位置、兵力集团部署、控制区域划分。"""
    enemy = query_by_area("enemy_orbat", area)
    friendly = query_by_area("friendly_orbat", area)

    # If area filter returned nothing, use all records
    if not enemy:
        enemy = load_fixture("enemy_orbat").get("records", [])
    if not friendly:
        friendly = load_fixture("friendly_orbat").get("records", [])

    enemy_positions = [
        {
            "unit_name": u["name"],
            "echelon": u.get("echelon", "unknown"),
            "direction": f"{u['position']['lat']:.2f}N/{u['position']['lon']:.2f}E",
            "status": u.get("status", "unknown"),
            "strength": u.get("strength", 0),
        }
        for u in enemy[:10]
    ]
    friendly_positions = [
        {
            "unit_name": u["name"],
            "echelon": u.get("echelon", "unknown"),
            "direction": f"{u['position']['lat']:.2f}N/{u['position']['lon']:.2f}E",
            "status": u.get("status", "unknown"),
            "strength": u.get("strength", 0),
        }
        for u in friendly[:10]
    ]

    return {
        "success": True,
        "battlefield_overview": {
            "area": area,
            "frontline_description": "双方对峙线沿清河-凤凰岭-红石桥一线分布",
            "force_disposition": {
                "friendly": friendly_positions,
                "enemy": enemy_positions,
                "friendly_total": len(friendly),
                "enemy_total": len(enemy),
            },
            "control_zones": {
                "friendly_depth_km": 35,
                "enemy_depth_km": 20,
                "contested_area": "前沿阵地至纵深约5km地带",
            },
            "timestamp": datetime.now().isoformat(),
            "data_quality": {
                "timeliness": "良好",
                "completeness": "中等",
                "reliability": "较高",
            },
        },
    }

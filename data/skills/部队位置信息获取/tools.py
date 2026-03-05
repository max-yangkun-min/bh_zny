"""部队位置信息获取 — get_unit_positions 工具，查询敌我双方各级部队实时位置数据。"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture


@tool
async def get_unit_positions(side: str = "both") -> dict:
    """查询敌我双方各级部队实时位置数据。side可选值: 'friendly', 'enemy', 'both'。"""
    result = {"success": True, "side": side, "units": []}

    if side in ("friendly", "both"):
        friendly = load_fixture("friendly_orbat").get("records", [])
        for u in friendly:
            result["units"].append({
                "unit_id": u.get("unit_id", ""),
                "name": u["name"],
                "side": "friendly",
                "echelon": u.get("echelon", ""),
                "type": u.get("type", ""),
                "position": u.get("position", {}),
                "status": u.get("status", ""),
                "strength": u.get("strength", 0),
            })

    if side in ("enemy", "both"):
        enemy = load_fixture("enemy_orbat").get("records", [])
        for u in enemy:
            result["units"].append({
                "unit_id": u.get("unit_id", ""),
                "name": u["name"],
                "side": "enemy",
                "echelon": u.get("echelon", ""),
                "type": u.get("type", ""),
                "position": u.get("position", {}),
                "status": u.get("status", ""),
                "strength": u.get("strength", 0),
            })

    result["total_count"] = len(result["units"])
    result["timestamp"] = datetime.now().isoformat()
    return result

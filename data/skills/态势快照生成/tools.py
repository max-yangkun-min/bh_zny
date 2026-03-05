"""态势快照生成 — get_situation_snapshot 工具，生成标准化GeoJSON态势快照。"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture


@tool
async def get_situation_snapshot(area: str = "作战区域") -> dict:
    """生成标准化GeoJSON态势快照，整合兵力部署、地形和情报信息为多图层格式。"""
    enemy = load_fixture("enemy_orbat").get("records", [])
    friendly = load_fixture("friendly_orbat").get("records", [])

    features = []
    for u in friendly:
        features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [u["position"]["lon"], u["position"]["lat"]],
            },
            "properties": {
                "name": u["name"],
                "side": "friendly",
                "echelon": u.get("echelon", ""),
                "type": u.get("type", ""),
                "strength": u.get("strength", 0),
                "status": u.get("status", ""),
                "layer": "friendly_forces",
            },
        })
    for u in enemy:
        features.append({
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [u["position"]["lon"], u["position"]["lat"]],
            },
            "properties": {
                "name": u["name"],
                "side": "enemy",
                "echelon": u.get("echelon", ""),
                "type": u.get("type", ""),
                "strength": u.get("strength", 0),
                "status": u.get("status", ""),
                "layer": "enemy_forces",
            },
        })

    geojson = {
        "type": "FeatureCollection",
        "features": features,
        "metadata": {
            "area": area,
            "layers": ["friendly_forces", "enemy_forces", "terrain", "weather"],
            "total_features": len(features),
            "timestamp": datetime.now().isoformat(),
            "crs": "EPSG:4326",
        },
    }

    return {
        "success": True,
        "snapshot": geojson,
        "summary": {
            "friendly_units": len(friendly),
            "enemy_units": len(enemy),
            "total_features": len(features),
            "layers": ["friendly_forces", "enemy_forces", "terrain", "weather"],
        },
    }

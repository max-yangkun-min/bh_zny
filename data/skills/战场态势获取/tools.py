"""战场态势获取 — 4 tools for initial battlefield situation acquisition."""

import json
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


@tool
async def get_intelligence_summary(area: str = "作战区域") -> dict:
    """检索并汇总最新情报信息，包括敌方动态、异常事件和重点关注事项。"""
    enemy = load_fixture("enemy_orbat").get("records", [])

    intel_items = []
    for u in enemy[:5]:
        intel_items.append({
            "source": "侦察报告",
            "priority": "高" if u.get("echelon") in ("division", "brigade") else "中",
            "content": f"{u['name']}在{u['position']['lat']:.2f}N/{u['position']['lon']:.2f}E展开部署，"
                       f"兵力{u.get('strength', 0)}人，状态{u.get('status', '不明')}",
            "reliability": "B级（多源交叉验证）",
        })

    # Add some synthesized intelligence
    intel_items.extend([
        {
            "source": "电子侦察",
            "priority": "高",
            "content": "敌方后方补给线车辆流量较前日增加约40%，疑似进行战前物资储备",
            "reliability": "C级（单源）",
        },
        {
            "source": "技术侦察",
            "priority": "中",
            "content": "敌方前沿阵地电磁活动增强，新增2部雷达开机信号",
            "reliability": "B级（多源交叉验证）",
        },
    ])

    return {
        "success": True,
        "intelligence_summary": {
            "area": area,
            "total_items": len(intel_items),
            "high_priority": sum(1 for i in intel_items if i["priority"] == "高"),
            "items": intel_items,
            "key_concerns": [
                "敌装甲预备队有集结调动迹象，可能于24-48小时内行动",
                "敌方后勤活动增加提示正在进行战前准备",
                "前沿电磁环境变化需持续监控",
            ],
            "timestamp": datetime.now().isoformat(),
        },
    }

import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture


@tool
async def query_equipment_status(unit_ids: str) -> dict:
    """查询指定部队的主要装备数量、性能状态和弹药基数。

    Args:
        unit_ids: 部队 ID 列表 JSON，结构: ["unit_001", "unit_002"].
    """
    ids = json.loads(unit_ids)
    id_set = set(ids)
    data = load_fixture("equipment_status")
    records = data.get("records", []) if isinstance(data, dict) else data
    matched = [r for r in records if r.get("unit_id") in id_set]
    return {"equipment_status": matched, "count": len(matched)}


@tool
async def calculate_equipment_readiness(status: str) -> dict:
    """根据装备状态数据计算装备完好率和战备率。

    Args:
        status: 装备状态 JSON，结构: [{"unit_id": "...", "type": "...", "total": 10, "operational": 8, "damaged": 1, "destroyed": 1}] 或 {"equipment_status": [...]}.
    """
    data = json.loads(status)
    records = data if isinstance(data, list) else data.get("equipment_status", [])

    total_all = 0
    operational_all = 0
    damaged_all = 0
    destroyed_all = 0
    by_type = {}

    for r in records:
        total = r.get("total", 0)
        operational = r.get("operational", 0)
        damaged = r.get("damaged", 0)
        destroyed = r.get("destroyed", 0)
        total_all += total
        operational_all += operational
        damaged_all += damaged
        destroyed_all += destroyed

        etype = r.get("type", "unknown")
        if etype not in by_type:
            by_type[etype] = {"total": 0, "operational": 0}
        by_type[etype]["total"] += total
        by_type[etype]["operational"] += operational

    overall_readiness = round(operational_all / total_all, 3) if total_all > 0 else 0
    type_readiness = {}
    for etype, vals in by_type.items():
        type_readiness[etype] = round(vals["operational"] / vals["total"], 3) if vals["total"] > 0 else 0

    return {
        "total_equipment": total_all,
        "operational": operational_all,
        "damaged": damaged_all,
        "destroyed": destroyed_all,
        "overall_readiness_rate": overall_readiness,
        "readiness_by_type": type_readiness,
    }

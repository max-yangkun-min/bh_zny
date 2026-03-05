import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import query_by_area


@tool
async def query_friendly_orbat(area: str) -> dict:
    """查询指定区域我方部队编制序列，包括番号、兵力规模、建制关系。"""
    units = query_by_area("friendly_orbat", area)
    return {"area": area, "units": units, "count": len(units)}


@tool
async def build_force_structure(orbat: str) -> dict:
    """根据编制序列数据生成部队编制结构图。

    Args:
        orbat: 编制序列 JSON，结构: [{"unit_id": "...", "name": "...", "type": "...", "echelon": "...", "strength": 0, "parent_unit": "..."}] 或 {"units": [...]}.
    """
    data = json.loads(orbat)
    units = data if isinstance(data, list) else data.get("units", [])

    # Build a parent -> children mapping
    unit_map = {u["unit_id"]: u for u in units if "unit_id" in u}
    children_map = {}
    roots = []

    for u in units:
        uid = u.get("unit_id", "")
        parent = u.get("parent_unit", "")
        if parent and parent in unit_map:
            children_map.setdefault(parent, []).append(uid)
        else:
            roots.append(uid)

    def build_tree(uid):
        u = unit_map.get(uid, {})
        node = {
            "unit_id": uid,
            "name": u.get("name", ""),
            "type": u.get("type", ""),
            "echelon": u.get("echelon", ""),
            "strength": u.get("strength", 0),
            "children": [build_tree(cid) for cid in children_map.get(uid, [])],
        }
        return node

    tree = [build_tree(r) for r in roots]
    return {"force_structure": tree, "total_units": len(units)}

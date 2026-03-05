import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import query_by_ids


@tool
async def query_equipment_specs(equipment_ids: str) -> dict:
    """查询指定装备的性能参数，包括型号、射程、精度、机动性等。

    Args:
        equipment_ids: 装备 ID 列表 JSON，结构: ["EQ-001", "EQ-002"]。
    """
    ids = json.loads(equipment_ids)
    records = query_by_ids("equipment_catalog", ids)
    return {"equipment": records, "count": len(records)}


@tool
async def compare_equipment(own_equipment: str, enemy_equipment: str) -> dict:
    """对比敌我装备技术优劣势，输出对比矩阵。

    Args:
        own_equipment: 我方装备 JSON，单个装备 {"name": "...", "max_range_km": 0, "speed_kmh": 0, ...} 或装备列表 [...]。对比维度: max_range_km, speed_kmh, armor_mm, firepower_index, weight_tons。
        enemy_equipment: 敌方装备 JSON，结构同 own_equipment。
    """
    own = json.loads(own_equipment)
    enemy = json.loads(enemy_equipment)

    own_list = own if isinstance(own, list) else [own]
    enemy_list = enemy if isinstance(enemy, list) else [enemy]

    comparison_dimensions = [
        "max_range_km", "speed_kmh", "armor_mm", "firepower_index", "weight_tons"
    ]

    comparisons = []
    for o in own_list:
        for e in enemy_list:
            row = {
                "own_name": o.get("name", o.get("equipment_id", "")),
                "enemy_name": e.get("name", e.get("equipment_id", "")),
                "dimensions": {},
            }
            for dim in comparison_dimensions:
                o_val = o.get(dim, 0)
                e_val = e.get(dim, 0)
                if e_val > 0:
                    ratio = round(o_val / e_val, 2)
                else:
                    ratio = 999.0 if o_val > 0 else 1.0
                if ratio > 1.1:
                    assessment = "我方优势"
                elif ratio < 0.9:
                    assessment = "敌方优势"
                else:
                    assessment = "基本持平"
                row["dimensions"][dim] = {
                    "own_value": o_val,
                    "enemy_value": e_val,
                    "ratio": ratio,
                    "assessment": assessment,
                }
            comparisons.append(row)

    return {"comparisons": comparisons, "count": len(comparisons)}

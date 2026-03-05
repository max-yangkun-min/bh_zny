import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool


@tool
async def build_blue_action_matrix(blue_coas: str, intensity_levels: str, directions: str) -> dict:
    """构建蓝方行动组合矩阵(强度x方向)。将蓝方各行动方案按不同强度等级和进攻/防御方向进行交叉组合，形成完整的行动组合矩阵。

    Args:
        blue_coas: 蓝方行动方案列表 JSON，结构: [{\"coa_id\": \"...\", \"name\": \"...\", \"description\": \"...\", \"forces\": [...]}] 或 {\"coas\": [...]}/{\"blue_coas\": [...]}.
        intensity_levels: 强度等级列表 JSON，结构: [\"low\", \"medium\", \"high\", \"max\"] 或 [{\"level_id\": \"...\", \"name\": \"...\", \"factor\": 1.0}] 或 {\"levels\": [...]}/{\"intensity_levels\": [...]}.
        directions: 方向列表 JSON，结构: [\"北\", \"东\"] 或 [{\"direction_id\": \"...\", \"name\": \"...\", \"bearing\": 0}] 或 {\"directions\": [...]}.
    """
    coas_data = json.loads(blue_coas) if isinstance(blue_coas, str) else blue_coas
    intensity_data = json.loads(intensity_levels) if isinstance(intensity_levels, str) else intensity_levels
    directions_data = json.loads(directions) if isinstance(directions, str) else directions

    coa_list = coas_data if isinstance(coas_data, list) else coas_data.get("coas", coas_data.get("blue_coas", []))
    intensities = intensity_data if isinstance(intensity_data, list) else intensity_data.get("levels", intensity_data.get("intensity_levels", []))
    dir_list = directions_data if isinstance(directions_data, list) else directions_data.get("directions", [])

    # Generate all combinations: COA x Intensity x Direction
    combinations = []
    combo_id = 0

    for coa in coa_list:
        coa_id = coa.get("coa_id") or coa.get("id", "")
        coa_name = coa.get("name", coa_id)
        coa_description = coa.get("description", "")
        coa_forces = coa.get("forces", [])

        for intensity in intensities:
            if isinstance(intensity, str):
                int_id = intensity
                int_name = intensity
                int_factor = {"low": 0.5, "medium": 1.0, "high": 1.5, "max": 2.0}.get(intensity.lower(), 1.0)
            elif isinstance(intensity, dict):
                int_id = intensity.get("level_id") or intensity.get("id", "")
                int_name = intensity.get("name", int_id)
                int_factor = intensity.get("factor", intensity.get("multiplier", 1.0))
            else:
                int_id = str(intensity)
                int_name = str(intensity)
                int_factor = float(intensity) if isinstance(intensity, (int, float)) else 1.0

            for direction in dir_list:
                if isinstance(direction, str):
                    dir_id = direction
                    dir_name = direction
                    dir_bearing = None
                elif isinstance(direction, dict):
                    dir_id = direction.get("direction_id") or direction.get("id", "")
                    dir_name = direction.get("name", dir_id)
                    dir_bearing = direction.get("bearing", direction.get("azimuth", None))
                else:
                    dir_id = str(direction)
                    dir_name = str(direction)
                    dir_bearing = None

                combo_id += 1
                combination = {
                    "combination_id": f"combo_{combo_id:03d}",
                    "coa_id": coa_id,
                    "coa_name": coa_name,
                    "coa_description": coa_description,
                    "intensity_level": int_id,
                    "intensity_name": int_name,
                    "intensity_factor": int_factor,
                    "direction_id": dir_id,
                    "direction_name": dir_name,
                    "label": f"{coa_name} / {int_name} / {dir_name}",
                }
                if dir_bearing is not None:
                    combination["bearing"] = dir_bearing
                if coa_forces:
                    combination["forces"] = coa_forces

                combinations.append(combination)

    # Build the matrix view: rows = COA x Intensity, columns = Directions
    matrix_view = []
    for coa in coa_list:
        coa_id = coa.get("coa_id") or coa.get("id", "")
        coa_name = coa.get("name", coa_id)

        for intensity in intensities:
            if isinstance(intensity, str):
                int_id = intensity
                int_name = intensity
            elif isinstance(intensity, dict):
                int_id = intensity.get("level_id") or intensity.get("id", "")
                int_name = intensity.get("name", int_id)
            else:
                int_id = str(intensity)
                int_name = str(intensity)

            row = {
                "row_label": f"{coa_name} / {int_name}",
                "coa_id": coa_id,
                "intensity_level": int_id,
                "directions": {},
            }

            for combo in combinations:
                if combo["coa_id"] == coa_id and combo["intensity_level"] == int_id:
                    row["directions"][combo["direction_id"]] = combo["combination_id"]

            matrix_view.append(row)

    return {
        "combinations": combinations,
        "total_combinations": len(combinations),
        "matrix_view": matrix_view,
        "dimensions": {
            "coas": len(coa_list),
            "intensity_levels": len(intensities),
            "directions": len(dir_list),
        },
        "coa_names": [c.get("name", c.get("coa_id", c.get("id", ""))) for c in coa_list],
        "intensity_names": [
            i if isinstance(i, str) else i.get("name", i.get("level_id", str(i)))
            for i in intensities
        ],
        "direction_names": [
            d if isinstance(d, str) else d.get("name", d.get("direction_id", str(d)))
            for d in dir_list
        ],
        "summary": (
            f"生成 {len(combinations)} 个行动组合 "
            f"({len(coa_list)} 方案 x {len(intensities)} 强度等级 x {len(dir_list)} 方向)。"
        ),
    }

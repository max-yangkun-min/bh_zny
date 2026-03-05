import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture


@tool
async def assess_air_superiority(area: str) -> dict:
    """评估指定区域的制空权态势，分析空中威胁和防空覆盖。"""
    data = load_fixture("space_assets")
    air_assets = data.get("air_assets", {}) if isinstance(data, dict) else {}

    friendly = air_assets.get("friendly", {})
    enemy = air_assets.get("enemy", {})

    # Compute air superiority ratio
    f_fighters = friendly.get("fighters", 0)
    e_fighters = enemy.get("fighters", 0)
    fighter_ratio = round(f_fighters / e_fighters, 2) if e_fighters > 0 else 999.0

    f_sam = friendly.get("sam_batteries", 0)
    e_sam = enemy.get("sam_batteries", 0)
    sam_ratio = round(f_sam / e_sam, 2) if e_sam > 0 else 999.0

    f_total = f_fighters + friendly.get("bombers", 0) + friendly.get("awacs", 0)
    e_total = e_fighters + enemy.get("bombers", 0) + enemy.get("awacs", 0)
    overall_ratio = round(f_total / e_total, 2) if e_total > 0 else 999.0

    if overall_ratio >= 2.0:
        assessment = "制空权优势"
    elif overall_ratio >= 1.2:
        assessment = "局部空中优势"
    elif overall_ratio >= 0.8:
        assessment = "空中均势"
    else:
        assessment = "空中劣势"

    return {
        "area": area,
        "friendly_air": friendly,
        "enemy_air": enemy,
        "fighter_ratio": fighter_ratio,
        "sam_ratio": sam_ratio,
        "overall_air_ratio": overall_ratio,
        "assessment": assessment,
    }


@tool
async def query_space_assets(area: str, time_range: str) -> dict:
    """查询指定区域和时间范围内可用的太空资产，包括卫星过顶窗口等。"""
    data = load_fixture("space_assets")
    records = data.get("records", []) if isinstance(data, dict) else data

    if area and area != "*":
        area_lower = area.lower()
        filtered = [
            r for r in records
            if area_lower in r.get("coverage_area", "").lower()
            or r.get("coverage_area", "") == "全域"
        ]
    else:
        filtered = records

    return {
        "area": area,
        "time_range": time_range,
        "space_assets": filtered,
        "count": len(filtered),
    }

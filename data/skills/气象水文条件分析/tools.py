import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture


@tool
async def query_weather_data(area: str, time_range: str) -> dict:
    """查询指定区域和时间范围的气象水文数据，包括天气、能见度、风向风速等。"""
    data = load_fixture("weather_conditions")
    records = data.get("records", []) if isinstance(data, dict) else data

    # Filter by area
    if area and area != "*":
        area_lower = area.lower()
        records = [r for r in records if area_lower in r.get("area", "").lower()]

    # Filter by time range (expected format: "start,end" or just a date substring)
    if time_range and time_range != "*":
        parts = time_range.split(",")
        if len(parts) == 2:
            start, end = parts[0].strip(), parts[1].strip()
            records = [
                r for r in records
                if start <= r.get("time", "") <= end
            ]
        else:
            tr_lower = time_range.strip().lower()
            records = [r for r in records if tr_lower in r.get("time", "").lower()]

    return {"area": area, "time_range": time_range, "weather_data": records, "count": len(records)}

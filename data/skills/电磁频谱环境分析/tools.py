import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture


@tool
async def analyze_electromagnetic_env(area: str) -> dict:
    """分析指定区域的电磁环境态势，包括频谱占用和电磁兼容性。"""
    data = load_fixture("electromagnetic_env")
    records = data.get("records", []) if isinstance(data, dict) else data

    if area and area != "*":
        area_lower = area.lower()
        filtered = [r for r in records if area_lower in r.get("area", "").lower()]
    else:
        filtered = records

    return {"area": area, "electromagnetic_environment": filtered, "count": len(filtered)}


@tool
async def detect_interference_sources(area: str) -> dict:
    """检测指定区域的电磁干扰源分布及其影响范围。"""
    data = load_fixture("electromagnetic_env")
    sources = data.get("interference_sources", []) if isinstance(data, dict) else []

    if area and area != "*":
        area_lower = area.lower()
        filtered = [s for s in sources if area_lower in json.dumps(s, ensure_ascii=False).lower()]
    else:
        filtered = sources

    return {"area": area, "interference_sources": filtered, "count": len(filtered)}

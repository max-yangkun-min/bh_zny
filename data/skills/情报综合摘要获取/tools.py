"""情报综合摘要获取 — get_intelligence_summary 工具，检索并汇总最新情报信息。"""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture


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

import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.engines.force_ratio import compute_force_ratio


@tool
async def calculate_force_ratio(friendly: str, enemy: str) -> dict:
    """计算敌我兵力比、火力比、信息比等维度的力量对比。

    Args:
        friendly: 我方力量数据 JSON，传给 compute_force_ratio.
        enemy: 敌方力量数据 JSON，传给 compute_force_ratio.
    """
    friendly_dict = json.loads(friendly)
    enemy_dict = json.loads(enemy)
    result = compute_force_ratio(friendly_dict, enemy_dict)
    return result

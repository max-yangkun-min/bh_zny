import json, sys, uuid
from pathlib import Path
from datetime import datetime
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _common.engines.wargame import run_lanchester_simulation
from langchain.tools import tool


@tool
async def run_wargame(red_plan: str, blue_coa: str, terrain: str, rules: str) -> dict:
    """执行兵棋推演/计算机仿真。基于红蓝双方方案、地形条件和推演规则，逐步骤进行对抗性推演，输出态势演变和结果数据。

    Args:
        red_plan: 红方方案 JSON，结构: {"plan_id": "...", "name": "...", "strength": 1000, "total_strength": 1000, "attrition_rate": 0.05}。
        blue_coa: 蓝方行动方案 JSON，结构: {"coa_id": "...", "name": "...", "strength": 800, "attrition_rate": 0.04}。
        terrain: 地形条件 JSON，结构: {"type": "flat|urban|mountain|forest|desert|river_crossing", "modifier": 1.0}。modifier 可选，默认按 type 自动计算。
        rules: 推演规则 JSON，结构: {"rounds": 10, "weather": "clear|rain|fog|snow|storm", "red_attrition_rate": 0.05, "blue_attrition_rate": 0.04}。
    """
    red_data = json.loads(red_plan)
    blue_data = json.loads(blue_coa)
    terrain_data = json.loads(terrain)
    rules_data = json.loads(rules)

    # Extract strength values from plans
    red_strength = red_data.get("strength", red_data.get("total_strength", 1000))
    blue_strength = blue_data.get("strength", blue_data.get("total_strength", 800))

    # Extract attrition rates (defaults reflect typical Lanchester parameters)
    red_attrition_rate = red_data.get("attrition_rate", rules_data.get("red_attrition_rate", 0.05))
    blue_attrition_rate = blue_data.get("attrition_rate", rules_data.get("blue_attrition_rate", 0.04))

    # Terrain modifier: e.g. urban/mountain terrain lowers attrition effectiveness
    terrain_type = terrain_data.get("type", "flat")
    terrain_modifiers = {
        "flat": 1.0,
        "urban": 0.7,
        "mountain": 0.8,
        "forest": 0.85,
        "desert": 1.1,
        "river_crossing": 0.6,
    }
    terrain_modifier = terrain_data.get("modifier", terrain_modifiers.get(terrain_type, 1.0))

    # Weather modifier
    weather = rules_data.get("weather", "clear")
    weather_modifiers = {
        "clear": 1.0,
        "rain": 0.85,
        "fog": 0.75,
        "snow": 0.7,
        "storm": 0.6,
    }
    weather_modifier = rules_data.get("weather_modifier", weather_modifiers.get(weather, 1.0))

    rounds = rules_data.get("rounds", rules_data.get("max_rounds", 10))

    # Run the Lanchester simulation
    result = run_lanchester_simulation(
        red_strength=red_strength,
        blue_strength=blue_strength,
        red_attrition_rate=red_attrition_rate,
        blue_attrition_rate=blue_attrition_rate,
        rounds=rounds,
        terrain_modifier=terrain_modifier,
        weather_modifier=weather_modifier,
    )

    # Enrich result with plan context
    result["red_plan"] = red_data.get("plan_id", red_data.get("name", "red_default"))
    result["blue_coa"] = blue_data.get("coa_id", blue_data.get("name", "blue_default"))
    result["terrain"] = terrain_type
    result["weather"] = weather
    result["terrain_modifier"] = terrain_modifier
    result["weather_modifier"] = weather_modifier

    return result


@tool
async def record_simulation_log(simulation_id: str) -> dict:
    """记录推演过程日志。将指定推演的完整过程记录为结构化日志，包括每回合的决策、行动和结果。"""
    # Generate a structured mock log for the given simulation_id
    log_entries = []
    num_rounds = 10
    actions_pool = [
        {"type": "fire_mission", "description": "炮兵火力打击"},
        {"type": "movement", "description": "部队机动"},
        {"type": "defense", "description": "构筑防御工事"},
        {"type": "air_strike", "description": "空中打击"},
        {"type": "resupply", "description": "后勤补给"},
        {"type": "reconnaissance", "description": "侦察行动"},
        {"type": "electronic_warfare", "description": "电子对抗"},
        {"type": "counterattack", "description": "反击行动"},
    ]

    for rnd in range(1, num_rounds + 1):
        red_action = actions_pool[(rnd * 3) % len(actions_pool)]
        blue_action = actions_pool[(rnd * 5 + 1) % len(actions_pool)]
        criticality = "high" if rnd in (3, 5, 7) else "medium" if rnd % 2 == 0 else "low"

        entry = {
            "round": rnd,
            "timestamp": f"T+{rnd * 2}h",
            "red_action": {
                "type": red_action["type"],
                "description": red_action["description"],
                "units_involved": max(1, (rnd * 7) % 5 + 1),
            },
            "blue_action": {
                "type": blue_action["type"],
                "description": blue_action["description"],
                "units_involved": max(1, (rnd * 3) % 4 + 1),
            },
            "result": {
                "red_casualties_pct": round((rnd * 2.3) % 8 + 1, 1),
                "blue_casualties_pct": round((rnd * 1.7) % 7 + 1.5, 1),
                "territory_change": round((rnd * 0.5) % 3 - 1, 1),
            },
            "criticality": criticality,
            "notes": f"第{rnd}回合推演记录",
        }
        log_entries.append(entry)

    return {
        "simulation_id": simulation_id,
        "generated_at": datetime.now().isoformat(),
        "total_rounds": num_rounds,
        "log_entries": log_entries,
        "summary": {
            "total_red_actions": num_rounds,
            "total_blue_actions": num_rounds,
            "high_criticality_rounds": [e["round"] for e in log_entries if e["criticality"] == "high"],
        },
    }

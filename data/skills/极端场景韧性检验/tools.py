import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _common.engines.wargame import run_lanchester_simulation
from langchain.tools import tool


@tool
async def define_extreme_scenarios(plan: str, risk_factors: str) -> dict:
    """定义极端情况场景。基于方案和已识别的风险因素，构建最坏情况场景，包括多重不利条件叠加的极端态势。

    Args:
        plan: 方案 JSON，结构: {"plan_id": "...", "name": "..."}。
        risk_factors: 风险因素 JSON，结构: {"factors": [{"type": "weather|terrain|supply|enemy_reinforcement|communication|morale|intelligence|air_superiority|cyber|chemical", "severity": 1.0}]} 或直接 ["weather", "supply"]。
    """
    plan_data = json.loads(plan)
    risk_data = json.loads(risk_factors)

    plan_name = plan_data.get("plan_id", plan_data.get("name", "default_plan"))
    factors = risk_data.get("factors", risk_data.get("risks", []))

    # Predefined extreme modifiers per risk category
    extreme_modifiers = {
        "weather": {"weather_modifier": 0.5, "description": "极端恶劣天气（暴风雪/沙尘暴）"},
        "terrain": {"terrain_modifier": 0.5, "description": "极端不利地形条件"},
        "supply": {"attrition_rate_increase": 0.03, "description": "补给线完全中断"},
        "enemy_reinforcement": {"enemy_strength_multiplier": 1.5, "description": "敌方获得大量增援"},
        "communication": {"attrition_rate_increase": 0.02, "description": "通信系统完全失效"},
        "morale": {"strength_reduction": 0.2, "description": "部队士气严重下降"},
        "intelligence": {"attrition_rate_increase": 0.02, "description": "情报完全错误"},
        "air_superiority": {"enemy_attrition_boost": 0.03, "description": "完全丧失制空权"},
        "cyber": {"attrition_rate_increase": 0.015, "description": "网络系统被瘫痪"},
        "chemical": {"strength_reduction": 0.15, "description": "遭受化学武器攻击"},
    }

    scenarios = []

    # Generate individual extreme scenarios for each risk factor
    for factor in factors:
        factor_type = factor if isinstance(factor, str) else factor.get("type", factor.get("name", "unknown"))
        factor_severity = 1.0 if isinstance(factor, str) else factor.get("severity", 1.0)

        modifier_info = extreme_modifiers.get(factor_type, {
            "attrition_rate_increase": 0.02,
            "description": f"极端{factor_type}风险场景",
        })

        scenario = {
            "scenario_id": f"extreme_{factor_type}",
            "name": f"极端场景-{factor_type}",
            "description": modifier_info["description"],
            "risk_factor": factor_type,
            "severity": factor_severity,
            "modifiers": {k: v for k, v in modifier_info.items() if k != "description"},
        }
        scenarios.append(scenario)

    # Generate a worst-case compound scenario combining all risk factors
    compound_modifiers = {}
    combined_attrition_increase = 0.0
    combined_strength_reduction = 0.0
    compound_desc_parts = []

    for factor in factors:
        factor_type = factor if isinstance(factor, str) else factor.get("type", factor.get("name", "unknown"))
        modifier_info = extreme_modifiers.get(factor_type, {"attrition_rate_increase": 0.02})
        combined_attrition_increase += modifier_info.get("attrition_rate_increase", 0)
        combined_strength_reduction += modifier_info.get("strength_reduction", 0)
        if "weather_modifier" in modifier_info:
            compound_modifiers["weather_modifier"] = min(
                compound_modifiers.get("weather_modifier", 1.0),
                modifier_info["weather_modifier"]
            )
        if "terrain_modifier" in modifier_info:
            compound_modifiers["terrain_modifier"] = min(
                compound_modifiers.get("terrain_modifier", 1.0),
                modifier_info["terrain_modifier"]
            )
        if "enemy_strength_multiplier" in modifier_info:
            compound_modifiers["enemy_strength_multiplier"] = max(
                compound_modifiers.get("enemy_strength_multiplier", 1.0),
                modifier_info["enemy_strength_multiplier"]
            )
        if "enemy_attrition_boost" in modifier_info:
            combined_attrition_increase += modifier_info["enemy_attrition_boost"]
        compound_desc_parts.append(modifier_info.get("description", factor_type))

    compound_modifiers["attrition_rate_increase"] = round(combined_attrition_increase, 4)
    compound_modifiers["strength_reduction"] = round(min(combined_strength_reduction, 0.5), 4)

    compound_scenario = {
        "scenario_id": "extreme_compound",
        "name": "最坏情况-多重风险叠加",
        "description": "；".join(compound_desc_parts),
        "risk_factor": "compound",
        "severity": 1.0,
        "modifiers": compound_modifiers,
    }
    scenarios.append(compound_scenario)

    return {
        "plan_id": plan_name,
        "scenario_count": len(scenarios),
        "scenarios": scenarios,
        "analysis_notes": f"基于{len(factors)}个风险因素生成{len(scenarios)}个极端场景（含1个复合场景）",
    }


@tool
async def simulate_extreme_scenario(plan: str, scenario: str) -> dict:
    """推演极端情况下方案的承受能力。在极端场景下推演方案执行过程，评估方案的抗压能力、崩溃临界点和可用应急措施。

    Args:
        plan: 方案 JSON，结构: {"plan_id": "...", "strength": 1000, "enemy_strength": 800, "attrition_rate": 0.05, "enemy_attrition_rate": 0.04, "rounds": 10}。
        scenario: 极端场景 JSON，可直接使用 define_extreme_scenarios 输出中的某个 scenario 对象，结构: {"scenario_id": "...", "name": "...", "risk_factor": "weather|...", "modifiers": {"terrain_modifier": 0.5, "weather_modifier": 0.5, ...}}。
    """
    plan_data = json.loads(plan)
    scenario_data = json.loads(scenario)

    plan_name = plan_data.get("plan_id", plan_data.get("name", "default_plan"))
    red_strength = plan_data.get("strength", plan_data.get("total_strength", 1000))
    blue_strength = plan_data.get("enemy_strength", plan_data.get("blue_strength", 800))
    base_red_attrition = plan_data.get("attrition_rate", 0.05)
    base_blue_attrition = plan_data.get("enemy_attrition_rate", 0.04)
    rounds = plan_data.get("rounds", 10)

    modifiers = scenario_data.get("modifiers", {})
    scenario_name = scenario_data.get("name", scenario_data.get("scenario_id", "unknown"))

    # Apply modifiers
    terrain_modifier = modifiers.get("terrain_modifier", 1.0)
    weather_modifier = modifiers.get("weather_modifier", 1.0)
    attrition_increase = modifiers.get("attrition_rate_increase", 0)
    strength_reduction = modifiers.get("strength_reduction", 0)
    enemy_strength_multiplier = modifiers.get("enemy_strength_multiplier", 1.0)
    enemy_attrition_boost = modifiers.get("enemy_attrition_boost", 0)

    # Modify parameters for extreme conditions
    adjusted_red_strength = red_strength * (1.0 - strength_reduction)
    adjusted_blue_strength = blue_strength * enemy_strength_multiplier
    adjusted_red_attrition = base_red_attrition + attrition_increase
    adjusted_blue_attrition = base_blue_attrition + enemy_attrition_boost

    # Run simulation under extreme conditions
    result = run_lanchester_simulation(
        red_strength=adjusted_red_strength,
        blue_strength=adjusted_blue_strength,
        red_attrition_rate=adjusted_red_attrition,
        blue_attrition_rate=adjusted_blue_attrition,
        rounds=rounds,
        terrain_modifier=terrain_modifier,
        weather_modifier=weather_modifier,
    )

    # Determine collapse point (the round where red drops below 30%)
    collapse_round = None
    for entry in result["timeline"]:
        if entry["red_remaining"] / adjusted_red_strength < 0.3:
            collapse_round = entry["round"]
            break

    # Assess resilience
    red_loss_pct = result["red_losses_pct"]
    if red_loss_pct < 20:
        resilience = "高"
        resilience_score = 0.9
    elif red_loss_pct < 40:
        resilience = "中高"
        resilience_score = 0.7
    elif red_loss_pct < 60:
        resilience = "中"
        resilience_score = 0.5
    elif red_loss_pct < 80:
        resilience = "低"
        resilience_score = 0.3
    else:
        resilience = "极低"
        resilience_score = 0.1

    # Suggest contingency measures based on scenario type
    risk_factor = scenario_data.get("risk_factor", "unknown")
    contingency_map = {
        "weather": ["启动恶劣天气预案", "调整行军路线", "增加防护装备"],
        "terrain": ["调整部署方案", "工兵开辟替代路线", "增加地形适应训练"],
        "supply": ["启用战略储备", "开辟替代补给路线", "减少非必要消耗"],
        "enemy_reinforcement": ["请求上级预备队支援", "调整防御部署", "实施延缓作战"],
        "communication": ["启用备用通信手段", "加强信使传递", "分散指挥权限"],
        "compound": ["启动全面应急预案", "请求上级紧急支援", "转入防御态势", "保存有生力量"],
    }
    contingencies = contingency_map.get(risk_factor, ["启动通用应急预案", "向上级报告态势"])

    return {
        "plan_id": plan_name,
        "scenario": scenario_name,
        "simulation_result": {
            "outcome": result["outcome"],
            "red_losses_pct": result["red_losses_pct"],
            "blue_losses_pct": result["blue_losses_pct"],
            "rounds_played": result["rounds"],
            "territory_change_pct": result["territory_change_pct"],
        },
        "extreme_parameters": {
            "adjusted_red_strength": round(adjusted_red_strength, 1),
            "adjusted_blue_strength": round(adjusted_blue_strength, 1),
            "adjusted_red_attrition": round(adjusted_red_attrition, 4),
            "adjusted_blue_attrition": round(adjusted_blue_attrition, 4),
            "terrain_modifier": terrain_modifier,
            "weather_modifier": weather_modifier,
        },
        "resilience_assessment": {
            "resilience_level": resilience,
            "resilience_score": resilience_score,
            "collapse_round": collapse_round,
            "can_sustain_mission": red_loss_pct < 50,
        },
        "contingency_measures": contingencies,
        "timeline": result["timeline"],
        "key_events": result["key_events"],
    }

import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uuid
from datetime import datetime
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


@tool
async def identify_key_engagements(simulation_log: str) -> dict:
    """从推演日志中识别决定性交战节点。分析推演过程日志，找出对战局走向具有决定性影响的交战和转折点。

    Args:
        simulation_log: 推演日志 JSON，结构: {"timeline": [...], "log_entries": [...], "key_events": [...]}。每条 timeline 条目含: {"round": 1, "red_remaining": 0, "blue_remaining": 0, "red_loss_this_round": 0, "blue_loss_this_round": 0, "criticality": "high|medium|low"}。
    """
    log_data = json.loads(simulation_log)

    timeline = log_data.get("timeline", log_data.get("log_entries", []))
    key_events = log_data.get("key_events", [])
    engagements = []

    for entry in timeline:
        criticality_score = 0.0
        round_num = entry.get("round", 0)

        # Check for high casualty rounds
        red_loss = entry.get("red_loss_this_round", 0)
        blue_loss = entry.get("blue_loss_this_round", 0)
        red_casualties_pct = entry.get("result", {}).get("red_casualties_pct", 0)
        blue_casualties_pct = entry.get("result", {}).get("blue_casualties_pct", 0)
        total_loss = red_loss + blue_loss + red_casualties_pct + blue_casualties_pct

        # High total losses indicate significant engagement
        if total_loss > 0:
            criticality_score += min(total_loss / 10.0, 5.0)

        # Check explicit criticality markers
        if entry.get("criticality") == "high":
            criticality_score += 3.0
        elif entry.get("criticality") == "medium":
            criticality_score += 1.0

        # Check if this round corresponds to a key event
        for evt in key_events:
            if evt.get("round") == round_num:
                criticality_score += 4.0

        # Check for large territory changes
        territory_change = entry.get("result", {}).get("territory_change", 0)
        territory_change_abs = abs(entry.get("territory_change_pct", territory_change))
        if territory_change_abs > 2:
            criticality_score += 2.0

        # Check remaining strength ratios for turning points
        red_remaining = entry.get("red_remaining", 0)
        blue_remaining = entry.get("blue_remaining", 0)
        if red_remaining > 0 and blue_remaining > 0:
            ratio = red_remaining / blue_remaining
            if ratio < 0.5 or ratio > 2.0:
                criticality_score += 1.5

        engagements.append({
            "round": round_num,
            "criticality_score": round(criticality_score, 2),
            "red_loss": red_loss or red_casualties_pct,
            "blue_loss": blue_loss or blue_casualties_pct,
            "details": entry,
        })

    # Sort by criticality and pick the most critical engagements
    engagements.sort(key=lambda x: x["criticality_score"], reverse=True)

    threshold = 3.0
    key_engagements = [e for e in engagements if e["criticality_score"] >= threshold]

    # If none meet the threshold, take top 3
    if not key_engagements:
        key_engagements = engagements[:3]

    return {
        "total_rounds_analyzed": len(timeline),
        "key_engagements": key_engagements,
        "engagement_count": len(key_engagements),
        "max_criticality_score": key_engagements[0]["criticality_score"] if key_engagements else 0,
        "analysis_notes": "关键交战节点按影响力评分降序排列",
    }


@tool
async def deep_simulate_engagement(engagement: str, params: str) -> dict:
    """对关键交战节点进行深度推演。针对特定交战节点，通过调整参数进行多次深度推演，分析不同结果的可能性和影响。

    Args:
        engagement: 交战节点 JSON，结构: {"round": 5, "details": {"red_remaining": 500, "blue_remaining": 400}, "criticality_score": 5.0}。可直接使用 identify_key_engagements 的输出。
        params: 推演参数 JSON，结构: {"red_attrition_rate": 0.05, "blue_attrition_rate": 0.04, "sub_rounds": 5, "variations": 3, "terrain_modifier": 1.0, "weather_modifier": 1.0}。
    """
    engagement_data = json.loads(engagement)
    params_data = json.loads(params)

    # Extract engagement context
    base_round = engagement_data.get("round", 1)
    red_remaining = engagement_data.get("details", {}).get("red_remaining",
                        engagement_data.get("red_remaining", 500))
    blue_remaining = engagement_data.get("details", {}).get("blue_remaining",
                        engagement_data.get("blue_remaining", 400))

    # Parameters for sub-simulation
    red_attrition = params_data.get("red_attrition_rate", 0.05)
    blue_attrition = params_data.get("blue_attrition_rate", 0.04)
    sub_rounds = params_data.get("sub_rounds", params_data.get("rounds", 5))
    variations = params_data.get("variations", 3)
    terrain_modifier = params_data.get("terrain_modifier", 1.0)
    weather_modifier = params_data.get("weather_modifier", 1.0)

    # Run multiple variations with slight parameter perturbations
    variation_results = []
    for i in range(variations):
        # Perturb attrition rates by +/- 20% across variations
        factor = 0.8 + (i * 0.4 / max(variations - 1, 1))
        adj_red_attrition = red_attrition * factor
        adj_blue_attrition = blue_attrition * (2.0 - factor)

        result = run_lanchester_simulation(
            red_strength=red_remaining,
            blue_strength=blue_remaining,
            red_attrition_rate=adj_red_attrition,
            blue_attrition_rate=adj_blue_attrition,
            rounds=sub_rounds,
            terrain_modifier=terrain_modifier,
            weather_modifier=weather_modifier,
        )

        variation_results.append({
            "variation": i + 1,
            "label": ["悲观", "基准", "乐观"][i] if variations == 3 else f"变体{i + 1}",
            "attrition_factor": round(factor, 2),
            "outcome": result["outcome"],
            "red_losses_pct": result["red_losses_pct"],
            "blue_losses_pct": result["blue_losses_pct"],
            "rounds_played": result["rounds"],
            "timeline": result["timeline"],
        })

    # Summarize across variations
    outcomes = [v["outcome"] for v in variation_results]
    red_loss_avg = round(sum(v["red_losses_pct"] for v in variation_results) / len(variation_results), 1)
    blue_loss_avg = round(sum(v["blue_losses_pct"] for v in variation_results) / len(variation_results), 1)

    return {
        "engagement_round": base_round,
        "sub_simulation_count": variations,
        "variations": variation_results,
        "summary": {
            "avg_red_losses_pct": red_loss_avg,
            "avg_blue_losses_pct": blue_loss_avg,
            "outcome_distribution": {o: outcomes.count(o) for o in set(outcomes)},
            "most_likely_outcome": max(set(outcomes), key=outcomes.count),
        },
        "analysis_notes": f"基于第{base_round}回合态势进行{variations}次深度推演",
    }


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


@tool
async def identify_sensitive_parameters(plan: str, simulation_results: str) -> dict:
    """识别影响方案效果的关键参数。通过分析仿真结果，找出对方案成败具有显著影响的敏感参数及其影响权重。

    Args:
        plan: 方案 JSON，结构: {"plan_id": "...", "strength": 1000, "enemy_strength": 800, "attrition_rate": 0.05, "enemy_attrition_rate": 0.04, "rounds": 10}。
        simulation_results: 推演结果 JSON，结构: {"red_losses_pct": 30.0, "blue_losses_pct": 40.0, ...}。可使用 run_wargame 的输出。
    """
    plan_data = json.loads(plan)
    results_data = json.loads(simulation_results)

    plan_name = plan_data.get("plan_id", plan_data.get("name", "default_plan"))

    # Base simulation parameters
    red_strength = plan_data.get("strength", plan_data.get("total_strength", 1000))
    blue_strength = plan_data.get("enemy_strength", plan_data.get("blue_strength", 800))
    red_attrition = plan_data.get("attrition_rate", 0.05)
    blue_attrition = plan_data.get("enemy_attrition_rate", 0.04)
    rounds = plan_data.get("rounds", 10)

    # Baseline outcome
    base_red_loss = results_data.get("red_losses_pct", 30.0)
    base_blue_loss = results_data.get("blue_losses_pct", 40.0)
    base_metric = base_blue_loss - base_red_loss  # net advantage for red

    # Define candidate parameters and perturbation
    parameters = {
        "red_strength": {
            "base_value": red_strength,
            "perturbation": 0.1,
            "description": "红方兵力规模",
        },
        "blue_strength": {
            "base_value": blue_strength,
            "perturbation": 0.1,
            "description": "蓝方兵力规模",
        },
        "red_attrition_rate": {
            "base_value": red_attrition,
            "perturbation": 0.1,
            "description": "红方打击效率",
        },
        "blue_attrition_rate": {
            "base_value": blue_attrition,
            "perturbation": 0.1,
            "description": "蓝方打击效率",
        },
        "terrain_modifier": {
            "base_value": 1.0,
            "perturbation": 0.1,
            "description": "地形条件修正",
        },
        "weather_modifier": {
            "base_value": 1.0,
            "perturbation": 0.1,
            "description": "天气条件修正",
        },
    }

    sensitivity_results = []
    for param_name, param_info in parameters.items():
        base_val = param_info["base_value"]
        delta = base_val * param_info["perturbation"]
        if delta == 0:
            delta = 0.01

        # Simulate with parameter increased by 10%
        kwargs = {
            "red_strength": red_strength,
            "blue_strength": blue_strength,
            "red_attrition_rate": red_attrition,
            "blue_attrition_rate": blue_attrition,
            "rounds": rounds,
            "terrain_modifier": 1.0,
            "weather_modifier": 1.0,
        }
        kwargs[param_name] = base_val + delta
        result_up = run_lanchester_simulation(**kwargs)
        metric_up = result_up["blue_losses_pct"] - result_up["red_losses_pct"]

        # Simulate with parameter decreased by 10%
        kwargs[param_name] = max(base_val - delta, 0.01)
        result_down = run_lanchester_simulation(**kwargs)
        metric_down = result_down["blue_losses_pct"] - result_down["red_losses_pct"]

        # Sensitivity = change in output metric / change in parameter
        param_range = (base_val + delta) - max(base_val - delta, 0.01)
        if param_range > 0:
            sensitivity = abs(metric_up - metric_down) / param_range
        else:
            sensitivity = 0

        sensitivity_results.append({
            "parameter": param_name,
            "description": param_info["description"],
            "base_value": base_val,
            "sensitivity_index": round(sensitivity, 4),
            "metric_when_increased": round(metric_up, 2),
            "metric_when_decreased": round(metric_down, 2),
            "impact_direction": "positive" if metric_up > metric_down else "negative",
        })

    # Sort by sensitivity index (highest first)
    sensitivity_results.sort(key=lambda x: x["sensitivity_index"], reverse=True)

    # Assign weights based on relative sensitivity
    total_sensitivity = sum(s["sensitivity_index"] for s in sensitivity_results)
    for s in sensitivity_results:
        s["weight"] = round(s["sensitivity_index"] / total_sensitivity, 4) if total_sensitivity > 0 else 0

    return {
        "plan_id": plan_name,
        "baseline_metric": round(base_metric, 2),
        "parameters_analyzed": len(sensitivity_results),
        "sensitive_parameters": sensitivity_results,
        "most_sensitive": sensitivity_results[0]["parameter"] if sensitivity_results else None,
        "analysis_notes": "敏感度指标越高表示该参数对战局结果影响越大",
    }


@tool
async def run_sensitivity_sweep(plan: str, parameters: str, ranges: str) -> dict:
    """对关键参数进行扫描式推演分析。在指定范围内系统性变化关键参数值，观察方案效果变化，绘制参数-效果关系曲线。

    Args:
        plan: 方案 JSON，结构: {"plan_id": "...", "strength": 1000, "enemy_strength": 800, "attrition_rate": 0.05, "enemy_attrition_rate": 0.04, "rounds": 10}。
        parameters: 要扫描的参数名称列表 JSON，可选: ["red_strength", "blue_strength", "red_attrition_rate", "blue_attrition_rate", "terrain_modifier", "weather_modifier"]。
        ranges: 参数范围 JSON，结构: {"red_attrition_rate": {"min": 0.01, "max": 0.1, "steps": 5}, ...}。
    """
    plan_data = json.loads(plan)
    params_data = json.loads(parameters)
    ranges_data = json.loads(ranges)

    plan_name = plan_data.get("plan_id", plan_data.get("name", "default_plan"))
    red_strength = plan_data.get("strength", plan_data.get("total_strength", 1000))
    blue_strength = plan_data.get("enemy_strength", plan_data.get("blue_strength", 800))
    red_attrition = plan_data.get("attrition_rate", 0.05)
    blue_attrition = plan_data.get("enemy_attrition_rate", 0.04)
    rounds = plan_data.get("rounds", 10)

    # Parameters to sweep: list of parameter names
    param_list = params_data if isinstance(params_data, list) else params_data.get("parameters", [])
    # Ranges: dict mapping parameter name to {min, max, steps}
    range_map = ranges_data if isinstance(ranges_data, dict) else {}

    sweep_results = {}
    total_simulations = 0

    for param_name in param_list:
        param_range = range_map.get(param_name, {})
        p_min = param_range.get("min", 0.01)
        p_max = param_range.get("max", 0.1)
        steps = param_range.get("steps", 5)

        step_size = (p_max - p_min) / max(steps - 1, 1)
        data_points = []

        for i in range(steps):
            value = p_min + i * step_size

            kwargs = {
                "red_strength": red_strength,
                "blue_strength": blue_strength,
                "red_attrition_rate": red_attrition,
                "blue_attrition_rate": blue_attrition,
                "rounds": rounds,
                "terrain_modifier": 1.0,
                "weather_modifier": 1.0,
            }
            kwargs[param_name] = round(value, 6)

            result = run_lanchester_simulation(**kwargs)
            total_simulations += 1

            data_points.append({
                "parameter_value": round(value, 6),
                "outcome": result["outcome"],
                "red_losses_pct": result["red_losses_pct"],
                "blue_losses_pct": result["blue_losses_pct"],
                "territory_change_pct": result["territory_change_pct"],
                "net_advantage": round(result["blue_losses_pct"] - result["red_losses_pct"], 2),
            })

        # Calculate trend
        if len(data_points) >= 2:
            first_adv = data_points[0]["net_advantage"]
            last_adv = data_points[-1]["net_advantage"]
            if last_adv > first_adv + 2:
                trend = "正相关（参数增大，红方优势增大）"
            elif last_adv < first_adv - 2:
                trend = "负相关（参数增大，红方优势减小）"
            else:
                trend = "影响较小"
        else:
            trend = "数据不足"

        # Find threshold / tipping point
        tipping_point = None
        for j in range(1, len(data_points)):
            if data_points[j - 1]["outcome"] != data_points[j]["outcome"]:
                tipping_point = {
                    "between": [data_points[j - 1]["parameter_value"], data_points[j]["parameter_value"]],
                    "from_outcome": data_points[j - 1]["outcome"],
                    "to_outcome": data_points[j]["outcome"],
                }
                break

        sweep_results[param_name] = {
            "range": {"min": p_min, "max": p_max, "steps": steps},
            "data_points": data_points,
            "trend": trend,
            "tipping_point": tipping_point,
        }

    return {
        "plan_id": plan_name,
        "total_simulations": total_simulations,
        "parameters_swept": len(param_list),
        "sweep_results": sweep_results,
        "analysis_notes": "扫描结果展示各参数变化对战局结果的影响趋势和临界转折点",
    }

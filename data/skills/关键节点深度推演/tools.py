import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _common.engines.wargame import run_lanchester_simulation
from langchain.tools import tool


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

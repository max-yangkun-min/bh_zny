import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool


@tool
async def calculate_failure_probability(simulation_results: str) -> dict:
    """计算各方案失败概率。基于多次仿真结果进行统计分析，计算各方案在不同敌情下的失败概率和最大可能损失。

    Args:
        simulation_results: 仿真结果 JSON，支持单次或多次结果。单次: {"plan_id": "...", "outcome": "...", "red_losses_pct": 30.0, "blue_losses_pct": 40.0}。多次: [{"outcome": "...", ...}, ...] 或 {"simulations": [...]}。outcome 取值: 红方胜利/红方优势/僵持/蓝方优势/蓝方胜利。
    """
    results_data = json.loads(simulation_results)

    # Support both single result and list of simulation results
    if isinstance(results_data, list):
        simulations = results_data
    else:
        simulations = results_data.get("simulations", [results_data])

    plan_id = simulations[0].get("plan_id", simulations[0].get("red_plan", "unknown")) if simulations else "unknown"
    total_runs = len(simulations)

    # Analyze outcomes across all simulations
    failure_count = 0
    partial_success_count = 0
    success_count = 0
    red_losses = []
    blue_losses = []

    failure_outcomes = {"蓝方胜利", "蓝方优势"}
    partial_outcomes = {"僵持"}
    success_outcomes = {"红方胜利", "红方优势"}

    for sim in simulations:
        outcome = sim.get("outcome", "")
        r_loss = sim.get("red_losses_pct", 0)
        b_loss = sim.get("blue_losses_pct", 0)
        red_losses.append(r_loss)
        blue_losses.append(b_loss)

        if outcome in failure_outcomes:
            failure_count += 1
        elif outcome in partial_outcomes:
            partial_success_count += 1
        else:
            success_count += 1

    # Calculate probabilities
    if total_runs > 0:
        failure_probability = round(failure_count / total_runs, 4)
        partial_probability = round(partial_success_count / total_runs, 4)
        success_probability = round(success_count / total_runs, 4)
        avg_red_loss = round(sum(red_losses) / total_runs, 1)
        avg_blue_loss = round(sum(blue_losses) / total_runs, 1)
        max_red_loss = round(max(red_losses), 1)
        min_red_loss = round(min(red_losses), 1)
    else:
        failure_probability = 0
        partial_probability = 0
        success_probability = 0
        avg_red_loss = 0
        avg_blue_loss = 0
        max_red_loss = 0
        min_red_loss = 0

    # Risk dimensions analysis
    risk_dimensions = []

    # 1. Casualty risk
    casualty_risk = min(avg_red_loss / 100, 1.0)
    risk_dimensions.append({
        "dimension": "人员伤亡风险",
        "probability": round(casualty_risk, 4),
        "severity": "高" if casualty_risk > 0.3 else "中" if casualty_risk > 0.15 else "低",
        "max_loss_pct": max_red_loss,
    })

    # 2. Mission failure risk
    risk_dimensions.append({
        "dimension": "任务失败风险",
        "probability": failure_probability,
        "severity": "高" if failure_probability > 0.3 else "中" if failure_probability > 0.1 else "低",
        "failure_scenarios": failure_count,
    })

    # 3. Force destruction risk (losing more than 50% forces)
    force_destruction_count = sum(1 for r in red_losses if r > 50)
    force_destruction_prob = round(force_destruction_count / total_runs, 4) if total_runs > 0 else 0
    risk_dimensions.append({
        "dimension": "兵力覆灭风险",
        "probability": force_destruction_prob,
        "severity": "高" if force_destruction_prob > 0.2 else "中" if force_destruction_prob > 0.05 else "低",
        "scenarios_above_50pct_loss": force_destruction_count,
    })

    # 4. Stalemate risk
    risk_dimensions.append({
        "dimension": "陷入僵持风险",
        "probability": partial_probability,
        "severity": "高" if partial_probability > 0.4 else "中" if partial_probability > 0.2 else "低",
        "stalemate_scenarios": partial_success_count,
    })

    # Composite risk score (weighted average of dimension probabilities)
    dimension_weights = [0.3, 0.35, 0.2, 0.15]
    dimension_probs = [casualty_risk, failure_probability, force_destruction_prob, partial_probability]
    composite_risk = round(sum(w * p for w, p in zip(dimension_weights, dimension_probs)), 4)

    # Risk level
    if composite_risk > 0.4:
        risk_level = "极高风险"
    elif composite_risk > 0.25:
        risk_level = "高风险"
    elif composite_risk > 0.15:
        risk_level = "中等风险"
    elif composite_risk > 0.05:
        risk_level = "较低风险"
    else:
        risk_level = "低风险"

    return {
        "plan_id": plan_id,
        "total_simulations": total_runs,
        "outcome_distribution": {
            "success": success_count,
            "partial_success": partial_success_count,
            "failure": failure_count,
        },
        "probabilities": {
            "success": success_probability,
            "partial_success": partial_probability,
            "failure": failure_probability,
        },
        "loss_statistics": {
            "avg_own_loss_pct": avg_red_loss,
            "max_own_loss_pct": max_red_loss,
            "min_own_loss_pct": min_red_loss,
            "avg_enemy_loss_pct": avg_blue_loss,
        },
        "risk_dimensions": risk_dimensions,
        "composite_risk_score": composite_risk,
        "risk_level": risk_level,
        "assessment": f"方案综合风险等级为{risk_level}，失败概率{failure_probability * 100:.1f}%",
    }

import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _common.engines.wargame import run_lanchester_simulation
from langchain.tools import tool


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

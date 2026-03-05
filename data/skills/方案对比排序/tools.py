import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.engines.scoring import (
    build_comparison_matrix as _build_comparison_matrix,
    multi_criteria_rank,
)


@tool
async def build_comparison_matrix(plans: str, dimensions: str) -> dict:
    """构建多方案多维度对比矩阵，从作战效果、代价、时间、风险、资源需求等维度横向对比。

    Args:
        plans: 方案列表 JSON，结构: [{\"plan_id\": \"...\", \"name\": \"...\", ...}] 或 {\"plans\": [...]}.
        dimensions: 评估维度列表 JSON，结构: [\"mission_completion\", \"casualty_rate\", \"time_hours\", ...] 或 {\"dimensions\": [...]}.
    """
    plans_data = json.loads(plans) if isinstance(plans, str) else plans
    dims_data = json.loads(dimensions) if isinstance(dimensions, str) else dimensions

    plan_list = plans_data if isinstance(plans_data, list) else plans_data.get("plans", [])
    dim_list = dims_data if isinstance(dims_data, list) else dims_data.get("dimensions", [])

    matrix = _build_comparison_matrix(plan_list, dim_list)

    # Add per-dimension statistics (min, max, avg) for context
    dim_stats = {}
    for dim in dim_list:
        values = [row.get(dim, 0) for row in matrix.get("matrix", [])]
        if values:
            dim_stats[dim] = {
                "min": min(values),
                "max": max(values),
                "avg": round(sum(values) / len(values), 2),
            }
        else:
            dim_stats[dim] = {"min": 0, "max": 0, "avg": 0}

    matrix["dimension_stats"] = dim_stats

    return matrix


@tool
async def score_plans(matrix: str, weights: str) -> dict:
    """根据对比矩阵和维度权重对各方案进行加权评分，生成方案排名。

    Args:
        matrix: 对比矩阵 JSON (build_comparison_matrix 的输出)，结构: {\"matrix\": [{\"plan_id\": \"...\", \"name\": \"...\", dim1: score, dim2: score, ...}], \"dimensions\": [...]}.
        weights: 维度权重 JSON，结构: [{\"dimension\": \"...\", \"weight\": 1.0}] 或 {\"dimension_name\": weight_value} 或 {\"weights\": {...}}.
    """
    matrix_data = json.loads(matrix) if isinstance(matrix, str) else matrix
    weights_data = json.loads(weights) if isinstance(weights, str) else weights

    # Extract plan items from the comparison matrix
    matrix_rows = matrix_data.get("matrix", [])
    dimensions = matrix_data.get("dimensions", [])

    # Parse weights: can be a dict or a list of {dimension, weight}
    if isinstance(weights_data, list):
        weight_map = {}
        for w in weights_data:
            dim = w.get("dimension") or w.get("name", "")
            weight = w.get("weight", 1.0)
            weight_map[dim] = weight
    elif isinstance(weights_data, dict):
        weight_map = weights_data.get("weights", weights_data)
    else:
        weight_map = {}

    # Ensure all dimensions have a weight (default to 1.0)
    for dim in dimensions:
        if dim not in weight_map:
            weight_map[dim] = 1.0

    # Build items in the format expected by multi_criteria_rank
    items = []
    for row in matrix_rows:
        scores = {dim: row.get(dim, 0) for dim in dimensions}
        items.append({
            "plan_id": row.get("plan_id", ""),
            "name": row.get("name", ""),
            "scores": scores,
        })

    ranked = multi_criteria_rank(items, dimensions, weight_map)

    return {
        "ranked_plans": ranked,
        "dimensions": dimensions,
        "weights": weight_map,
        "best_plan": ranked[0] if ranked else None,
        "plan_count": len(ranked),
        "summary": (
            f"共评估 {len(ranked)} 个方案，"
            + (f"最优方案为 {ranked[0].get('name', ranked[0].get('plan_id', ''))}，"
               f"综合得分 {ranked[0].get('total_score', 0)}" if ranked else "无可评估方案")
            + "。"
        ),
    }

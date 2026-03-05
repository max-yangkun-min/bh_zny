import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.engines.scoring import weighted_score, multi_criteria_rank


@tool
async def build_evaluation_model(dimensions: str, weights: str) -> dict:
    """建立综合评估指标体系。根据评估维度和权重配置，构建多维度加权评估模型，支持方案量化比较。

    Args:
        dimensions: 评估维度列表 JSON，结构: ["任务达成度", "毁伤效果", "我方伤亡", ...] 或 [{"name": "...", "description": "...", "scale": {"min": 0, "max": 100}}]。
        weights: 权重配置 JSON，结构: {"任务达成度": 0.3, "毁伤效果": 0.25, ...} 或 {"weights": {...}}。
    """
    dimensions_data = json.loads(dimensions)
    weights_data = json.loads(weights)

    # dimensions_data can be a list of dimension names/dicts or a dict with a 'dimensions' key
    if isinstance(dimensions_data, list):
        dim_list = dimensions_data
    else:
        dim_list = dimensions_data.get("dimensions", [])

    # weights_data can be a dict of {dim_name: weight} or a dict with a 'weights' key
    if isinstance(weights_data, dict) and "weights" in weights_data:
        weight_map = weights_data["weights"]
    else:
        weight_map = weights_data

    # Build structured model
    model_dimensions = []
    total_weight = sum(weight_map.values()) if weight_map else 0

    for dim in dim_list:
        if isinstance(dim, str):
            dim_name = dim
            dim_description = dim
            dim_scale = {"min": 0, "max": 100}
        else:
            dim_name = dim.get("name", dim.get("id", ""))
            dim_description = dim.get("description", dim_name)
            dim_scale = dim.get("scale", {"min": 0, "max": 100})

        raw_weight = weight_map.get(dim_name, 1.0)
        normalized_weight = round(raw_weight / total_weight, 4) if total_weight > 0 else 0

        model_dimensions.append({
            "name": dim_name,
            "description": dim_description,
            "weight": raw_weight,
            "normalized_weight": normalized_weight,
            "scale": dim_scale,
        })

    # Validate weights sum
    weight_sum = sum(d["weight"] for d in model_dimensions)

    model = {
        "model_id": "eval_model_001",
        "dimensions": model_dimensions,
        "dimension_names": [d["name"] for d in model_dimensions],
        "weights": {d["name"]: d["weight"] for d in model_dimensions},
        "normalized_weights": {d["name"]: d["normalized_weight"] for d in model_dimensions},
        "total_weight": weight_sum,
        "dimension_count": len(model_dimensions),
        "scoring_method": "weighted_average",
        "notes": f"综合评估模型包含{len(model_dimensions)}个评估维度，总权重{weight_sum}",
    }

    return model


@tool
async def score_and_rank_plans(model: str, evaluations: str) -> dict:
    """对各方案量化评分并排序。使用评估模型对各方案的评估数据进行量化计算，生成综合得分和排名。

    Args:
        model: 评估模型 JSON，可直接使用 build_evaluation_model 的输出。需包含: {"dimension_names": [...], "weights": {...}}。
        evaluations: 方案评估数据 JSON，结构: [{"plan_id": "...", "name": "...", "scores": {"维度名": 85.0, ...}}] 或 {"plans": [...]}。scores 的 key 需与 model 的 dimension_names 对应。
    """
    model_data = json.loads(model)
    evaluations_data = json.loads(evaluations)

    dimension_names = model_data.get("dimension_names", [])
    weights = model_data.get("weights", {})

    # evaluations_data can be a list of plan evaluations or a dict with 'plans' key
    if isinstance(evaluations_data, list):
        plan_evaluations = evaluations_data
    else:
        plan_evaluations = evaluations_data.get("plans", evaluations_data.get("evaluations", []))

    # Prepare items for multi_criteria_rank
    items = []
    for plan_eval in plan_evaluations:
        plan_id = plan_eval.get("plan_id", plan_eval.get("name", "unknown"))
        scores = plan_eval.get("scores", {})

        # If scores are nested (e.g., {dim: {score: X}}), flatten them
        flat_scores = {}
        for dim_name in dimension_names:
            val = scores.get(dim_name, 0)
            if isinstance(val, dict):
                flat_scores[dim_name] = val.get("score", val.get("value", 0))
            else:
                flat_scores[dim_name] = val

        items.append({
            "plan_id": plan_id,
            "name": plan_eval.get("name", plan_id),
            "scores": flat_scores,
        })

    # Use multi_criteria_rank from the scoring engine
    ranked = multi_criteria_rank(items, dimension_names, weights)

    # Add comparative analysis
    if len(ranked) >= 2:
        best = ranked[0]
        second = ranked[1]
        score_gap = round(best["total_score"] - second["total_score"], 2)
        comparative_note = (
            f"排名第一的方案（{best.get('plan_id', best.get('name', ''))}）"
            f"综合得分{best['total_score']}，"
            f"领先第二名{score_gap}分"
        )

        # Find strongest dimensions for each plan
        strengths = {}
        for plan in ranked:
            pid = plan.get("plan_id", plan.get("name", ""))
            dim_scores = plan.get("dimension_scores", {})
            if dim_scores:
                best_dim = max(dim_scores, key=dim_scores.get)
                strengths[pid] = {
                    "strongest_dimension": best_dim,
                    "score": dim_scores[best_dim],
                }
    else:
        comparative_note = "仅有一个方案参与评估"
        strengths = {}

    return {
        "model_id": model_data.get("model_id", "eval_model_001"),
        "plans_evaluated": len(ranked),
        "rankings": ranked,
        "best_plan": ranked[0] if ranked else None,
        "comparative_analysis": {
            "note": comparative_note,
            "plan_strengths": strengths,
        },
        "scoring_method": "weighted_average",
        "dimensions_used": dimension_names,
        "weights_used": weights,
    }

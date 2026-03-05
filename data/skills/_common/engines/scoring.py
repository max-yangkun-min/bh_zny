"""Multi-dimensional weighted scoring engine."""
from typing import Dict, List, Any, Tuple


def weighted_score(scores: Dict[str, float], weights: Dict[str, float]) -> float:
    """Compute weighted score from dimension scores and weights."""
    total_weight = sum(weights.values())
    if total_weight == 0:
        return 0.0
    result = sum(scores.get(k, 0) * w for k, w in weights.items()) / total_weight
    return round(result, 2)


def multi_criteria_rank(
    items: List[Dict[str, Any]],
    dimensions: List[str],
    weights: Dict[str, float],
) -> List[Dict[str, Any]]:
    """Rank items by weighted multi-criteria score.

    Each item should have a 'scores' dict with dimension keys.
    """
    scored = []
    for item in items:
        item_scores = item.get("scores", {})
        total = weighted_score(item_scores, weights)
        scored.append({
            **item,
            "total_score": total,
            "dimension_scores": {d: item_scores.get(d, 0) for d in dimensions},
        })

    scored.sort(key=lambda x: x["total_score"], reverse=True)
    for i, s in enumerate(scored):
        s["rank"] = i + 1

    return scored


def build_comparison_matrix(
    plans: List[Dict[str, Any]],
    dimensions: List[str],
) -> Dict[str, Any]:
    """Build a comparison matrix for plans across dimensions."""
    matrix = []
    for plan in plans:
        row = {"plan_id": plan.get("plan_id", ""), "name": plan.get("name", "")}
        scores = plan.get("scores", {})
        for dim in dimensions:
            row[dim] = scores.get(dim, 0)
        matrix.append(row)

    return {
        "dimensions": dimensions,
        "matrix": matrix,
        "plan_count": len(plans),
    }

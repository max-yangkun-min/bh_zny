"""Force ratio calculation engine."""
from typing import Dict, List, Any


_DIMENSIONS = ["personnel", "armor", "artillery", "air_defense", "aviation"]

_ASSESSMENT_THRESHOLDS = [
    (3.0, "decisive_advantage"),
    (2.0, "significant_advantage"),
    (1.5, "moderate_advantage"),
    (1.0, "parity"),
    (0.67, "moderate_disadvantage"),
    (0.5, "significant_disadvantage"),
    (0.0, "decisive_disadvantage"),
]


def _assess(ratio: float) -> str:
    for threshold, label in _ASSESSMENT_THRESHOLDS:
        if ratio >= threshold:
            return label
    return "decisive_disadvantage"


def compute_force_ratio(friendly: Dict[str, Any], enemy: Dict[str, Any]) -> Dict[str, Any]:
    """Compute force comparison across multiple dimensions.

    Expects dicts with keys matching _DIMENSIONS, each containing numeric values.
    """
    dimensions = []
    total_f = 0.0
    total_e = 0.0

    for dim in _DIMENSIONS:
        f_val = float(friendly.get(dim, 0))
        e_val = float(enemy.get(dim, 1))
        ratio = f_val / e_val if e_val > 0 else 999.0
        total_f += f_val
        total_e += e_val
        dimensions.append({
            "dimension": dim,
            "friendly_value": f_val,
            "enemy_value": e_val,
            "ratio": round(ratio, 2),
            "assessment": _assess(ratio),
        })

    overall = total_f / total_e if total_e > 0 else 999.0

    if overall >= 2.0:
        rec = "可发起进攻作战"
    elif overall >= 1.5:
        rec = "可在局部形成优势后发起进攻"
    elif overall >= 1.0:
        rec = "建议采取防御或迟滞作战"
    else:
        rec = "建议转入防御并请求增援"

    return {
        "overall_ratio": round(overall, 2),
        "overall_assessment": _assess(overall),
        "dimensions": dimensions,
        "recommendation": rec,
    }

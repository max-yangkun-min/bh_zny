"""Combat power index calculation engine."""
from typing import Dict, List, Any


# Weights for each dimension
_WEIGHTS = {
    "firepower": 0.30,
    "maneuver": 0.20,
    "protection": 0.15,
    "command": 0.15,
    "logistics": 0.20,
}

_GRADE_THRESHOLDS = [
    (80, "A"), (60, "B"), (40, "C"), (20, "D"), (0, "E"),
]


def _grade(score: float) -> str:
    for threshold, grade in _GRADE_THRESHOLDS:
        if score >= threshold:
            return grade
    return "E"


def compute_combat_power(unit: Dict[str, Any]) -> Dict[str, Any]:
    """Compute combat power index for a unit.

    Expects unit dict with keys: unit_id, name, strength, equipment_count,
    training_level (0-100), morale (0-100), logistics_readiness (0-100).
    """
    strength = unit.get("strength", 100)
    equipment = unit.get("equipment_count", 10)
    training = unit.get("training_level", 50)
    morale = unit.get("morale", 50)
    logistics_readiness = unit.get("logistics_readiness", 50)

    # Compute dimension scores (0-100 scale)
    firepower = min(100, (equipment * 2.5) + (training * 0.3))
    maneuver = min(100, (training * 0.5) + (morale * 0.3) + (equipment * 0.5))
    protection = min(100, (equipment * 1.5) + (strength * 0.05))
    command = min(100, (training * 0.6) + (morale * 0.4))
    logistics = min(100, logistics_readiness)

    total = (
        firepower * _WEIGHTS["firepower"]
        + maneuver * _WEIGHTS["maneuver"]
        + protection * _WEIGHTS["protection"]
        + command * _WEIGHTS["command"]
        + logistics * _WEIGHTS["logistics"]
    )

    return {
        "unit_id": unit.get("unit_id", ""),
        "unit_name": unit.get("name", ""),
        "firepower": round(firepower, 1),
        "maneuver": round(maneuver, 1),
        "protection": round(protection, 1),
        "command": round(command, 1),
        "logistics": round(logistics, 1),
        "total_index": round(total, 1),
        "grade": _grade(total),
    }

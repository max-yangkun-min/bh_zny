from typing import TypedDict, List, Optional


class CombatPowerIndex(TypedDict):
    unit_id: str
    unit_name: str
    firepower: float
    maneuver: float
    protection: float
    command: float
    logistics: float
    total_index: float
    grade: str


class ForceRatio(TypedDict):
    dimension: str
    friendly_value: float
    enemy_value: float
    ratio: float
    assessment: str


class ForceComparison(TypedDict):
    overall_ratio: float
    overall_assessment: str
    dimensions: List[ForceRatio]
    recommendation: str

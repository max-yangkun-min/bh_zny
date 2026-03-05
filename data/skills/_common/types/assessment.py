from typing import TypedDict, List, Optional


class BDAResult(TypedDict):
    target_id: str
    target_name: str
    damage_level: str  # destroyed / severe / moderate / light / none
    confidence: float
    observation_source: str
    functional_impact: str
    requires_restrike: bool


class MissionCompletionResult(TypedDict):
    objective_id: str
    description: str
    completion_pct: float
    status: str
    evidence: list


class CostEffectiveness(TypedDict):
    metric: str
    ammo_expended: int
    targets_destroyed: int
    cost_per_kill: float
    efficiency_rating: str


class FailureProbability(TypedDict):
    scenario: str
    failure_modes: list
    overall_probability: float
    risk_level: str
    mitigations: list


class DeviationReport(TypedDict):
    item: str
    planned_value: str
    actual_value: str
    deviation_pct: float
    severity: str
    corrective_action: str


class ChangeDetection(TypedDict):
    change_id: str
    entity_type: str
    entity_id: str
    field: str
    old_value: str
    new_value: str
    detected_at: str
    significance: str

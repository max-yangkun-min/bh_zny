from typing import TypedDict, List, Optional


class WargameResult(TypedDict):
    simulation_id: str
    red_plan: str
    blue_coa: str
    rounds: int
    red_losses_pct: float
    blue_losses_pct: float
    territory_change_pct: float
    outcome: str
    timeline: list
    key_events: list


class SimulationLog(TypedDict):
    simulation_id: str
    round_number: int
    timestamp: str
    actor: str
    action: str
    target: str
    result: str
    red_remaining_pct: float
    blue_remaining_pct: float


class EngagementNode(TypedDict):
    engagement_id: str
    location: str
    time: str
    red_forces: list
    blue_forces: list
    terrain_type: str
    weather_impact: float
    criticality: str
    outcome: str


class ExtremeScenario(TypedDict):
    scenario_id: str
    name: str
    description: str
    risk_factor: str
    probability: float
    impact: str
    mitigation: str


class SensitivityResult(TypedDict):
    parameter: str
    base_value: float
    test_range: list
    outcome_values: list
    sensitivity_index: float
    is_critical: bool

from typing import TypedDict, List, Optional


class Objective(TypedDict):
    objective_id: str
    description: str
    priority: str
    type: str
    target_area: str
    success_criteria: str


class Phase(TypedDict):
    phase_id: str
    name: str
    start_time: str
    end_time: str
    objectives: list
    forces_involved: list
    key_actions: list


class Plan(TypedDict):
    plan_id: str
    name: str
    type: str
    phases: List[Phase]
    objectives: List[Objective]
    forces: list
    constraints: list


class COA(TypedDict):
    coa_id: str
    name: str
    description: str
    attack_direction: str
    main_effort: str
    phases: list
    advantages: list
    risks: list


class ROE(TypedDict):
    rule_id: str
    category: str
    description: str
    authority_level: str
    conditions: str
    restrictions: list

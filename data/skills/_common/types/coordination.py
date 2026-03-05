from typing import TypedDict, List, Optional


class SyncMatrix(TypedDict):
    matrix_id: str
    phases: list
    rows: list  # each row: {unit, actions_by_phase}
    time_markers: list
    notes: list


class SpacetimeConflict(TypedDict):
    conflict_id: str
    type: str  # time / space / fire
    units_involved: list
    location: str
    time_window: str
    severity: str
    description: str


class ConflictResolution(TypedDict):
    conflict_id: str
    resolution_type: str
    adjusted_unit: str
    original_value: str
    new_value: str
    reason: str


class AreaBoundary(TypedDict):
    boundary_id: str
    unit_id: str
    area_type: str  # AO, zone, sector
    coordinates: list
    effective_time: str
    notes: str

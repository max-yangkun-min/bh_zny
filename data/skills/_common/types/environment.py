from typing import TypedDict, List, Optional


class EMEnvironment(TypedDict):
    area: str
    frequency_usage: list
    congestion_level: str
    friendly_emitters: int
    enemy_emitters: int
    jamming_zones: list


class InterferenceSource(TypedDict):
    source_id: str
    type: str
    frequency_mhz: float
    power_dbm: float
    position: dict
    affected_radius_km: float
    impact: str


class CivilianFacility(TypedDict):
    facility_id: str
    name: str
    type: str
    position: dict
    population: int
    protected_status: bool
    notes: str


class SpaceAsset(TypedDict):
    asset_id: str
    name: str
    type: str
    orbit_type: str
    coverage_area: str
    revisit_time_min: float
    resolution_m: float
    status: str


class AirSuperiorityAssessment(TypedDict):
    area: str
    friendly_aircraft: int
    enemy_aircraft: int
    friendly_sam_systems: int
    enemy_sam_systems: int
    air_superiority_level: str  # supremacy / superiority / parity / inferiority
    recommended_actions: list

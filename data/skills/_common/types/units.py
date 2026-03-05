from typing import TypedDict, List, Optional


class Coordinate(TypedDict):
    lat: float
    lon: float


class OrbatEntry(TypedDict):
    unit_id: str
    name: str
    type: str
    echelon: str
    strength: int
    position: Coordinate
    status: str
    parent_unit: str


class AdjacentForce(TypedDict):
    unit_id: str
    name: str
    direction: str
    distance_km: float
    contact_info: str
    current_task: str
    position: Coordinate

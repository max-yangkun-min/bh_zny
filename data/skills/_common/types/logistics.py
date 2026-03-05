from typing import TypedDict, List, Optional


class AmmoRequirement(TypedDict):
    ammo_type: str
    required_qty: int
    on_hand_qty: int
    shortfall: int
    priority: str


class FuelRequirement(TypedDict):
    unit_id: str
    vehicle_type: str
    fuel_type: str
    required_liters: float
    on_hand_liters: float
    consumption_rate_lph: float
    endurance_hours: float


class SupplyRoute(TypedDict):
    route_id: str
    from_depot: str
    to_unit: str
    distance_km: float
    travel_time_hours: float
    capacity_tons: float
    risk_level: str


class MedicalStation(TypedDict):
    station_id: str
    name: str
    type: str
    position: dict
    capacity: int
    current_load: int
    capabilities: list


class RefuelingPoint(TypedDict):
    point_id: str
    position: dict
    capacity_liters: float
    fuel_types: list
    serving_units: list
    resupply_interval_hours: float


class RepairTeam(TypedDict):
    team_id: str
    name: str
    position: dict
    capabilities: list
    capacity_per_day: int
    current_workload: int
    assigned_units: list

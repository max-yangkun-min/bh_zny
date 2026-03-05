from typing import TypedDict, List, Optional


class EquipmentSpec(TypedDict):
    equipment_id: str
    name: str
    type: str
    category: str
    max_range_km: float
    speed_kmh: float
    armor_mm: float
    firepower_index: float
    crew: int
    weight_tons: float


class EquipmentStatus(TypedDict):
    equipment_id: str
    unit_id: str
    name: str
    type: str
    total: int
    operational: int
    damaged: int
    destroyed: int
    readiness_rate: float


class EquipmentComparison(TypedDict):
    dimension: str
    own_value: float
    enemy_value: float
    ratio: float
    advantage: str

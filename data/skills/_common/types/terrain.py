from typing import TypedDict, List, Optional


class TerrainCell(TypedDict):
    cell_id: str
    position: dict  # Coordinate
    elevation_m: float
    terrain_type: str
    vegetation: str
    slope_deg: float
    trafficability: float  # 0-1
    concealment: float  # 0-1


class TerrainData(TypedDict):
    area: str
    cells: List[TerrainCell]
    avg_elevation: float
    dominant_terrain: str


class KeyTerrainFeature(TypedDict):
    feature_id: str
    name: str
    type: str  # high_ground, pass, crossing, urban
    position: dict
    military_value: str
    control_status: str


class Route(TypedDict):
    route_id: str
    name: str
    start: dict
    end: dict
    distance_km: float
    road_type: str
    capacity: str
    condition: str
    waypoints: list


class TrafficabilityResult(TypedDict):
    area: str
    vehicle_type: str
    passable_ratio: float
    avg_speed_factor: float
    obstacles: list
    recommended_routes: list

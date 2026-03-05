from typing import TypedDict, List, Optional


class WeatherData(TypedDict):
    area: str
    time: str
    temperature_c: float
    humidity_pct: float
    wind_speed_ms: float
    wind_direction: str
    visibility_km: float
    precipitation: str
    cloud_cover_pct: float
    impact_on_operations: str
    movement_factor: float  # multiplier 0-1
    observation_factor: float  # multiplier 0-1

"""Movement time and route calculation engine."""
from typing import Dict, List, Any
import math

# Terrain type speed factors
_TERRAIN_FACTORS = {
    "road": 1.0,
    "highway": 1.2,
    "trail": 0.6,
    "open": 0.7,
    "forest": 0.4,
    "mountain": 0.3,
    "urban": 0.5,
    "marsh": 0.2,
    "desert": 0.6,
    "snow": 0.35,
}

# Weather impact on speed
_WEATHER_FACTORS = {
    "clear": 1.0,
    "cloudy": 0.95,
    "rain": 0.7,
    "heavy_rain": 0.5,
    "snow": 0.4,
    "fog": 0.6,
    "storm": 0.3,
}


def compute_movement_time(
    distance_km: float,
    speed_kmh: float,
    terrain_type: str = "road",
    weather: str = "clear",
) -> Dict[str, Any]:
    """Compute movement time: time = distance / (speed * terrain_factor * weather_factor)."""
    t_factor = _TERRAIN_FACTORS.get(terrain_type, 0.5)
    w_factor = _WEATHER_FACTORS.get(weather, 0.8)
    effective_speed = speed_kmh * t_factor * w_factor
    if effective_speed <= 0:
        effective_speed = 1.0
    time_hours = distance_km / effective_speed
    return {
        "distance_km": distance_km,
        "base_speed_kmh": speed_kmh,
        "terrain_factor": t_factor,
        "weather_factor": w_factor,
        "effective_speed_kmh": round(effective_speed, 1),
        "time_hours": round(time_hours, 2),
    }


def compute_route_time(waypoints: List[Dict], speed_kmh: float, terrain_type: str = "road", weather: str = "clear") -> Dict[str, Any]:
    """Compute total route time from a list of waypoints with lat/lon."""
    total_dist = 0.0
    segments = []
    for i in range(len(waypoints) - 1):
        p1, p2 = waypoints[i], waypoints[i + 1]
        dist = _haversine(p1.get("lat", 0), p1.get("lon", 0), p2.get("lat", 0), p2.get("lon", 0))
        total_dist += dist
        segments.append({"from": p1, "to": p2, "distance_km": round(dist, 2)})

    mt = compute_movement_time(total_dist, speed_kmh, terrain_type, weather)
    mt["segments"] = segments
    mt["waypoint_count"] = len(waypoints)
    return mt


def _haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Haversine distance in km."""
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

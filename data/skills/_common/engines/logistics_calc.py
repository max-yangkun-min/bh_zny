"""Logistics consumption calculation engine."""
from typing import Dict, List, Any


# Fuel consumption rates (liters per km) by vehicle type
_FUEL_RATES = {
    "tank": 4.5,
    "apc": 1.8,
    "ifv": 2.2,
    "truck": 0.35,
    "artillery_sp": 3.0,
    "helicopter": 250.0,  # per flight hour
    "jeep": 0.15,
    "default": 1.0,
}

# Ammo consumption rates (rounds per hour of combat) by weapon type
_AMMO_RATES = {
    "tank_main_gun": 8,
    "autocannon": 60,
    "rifle": 30,
    "mg": 200,
    "mortar": 15,
    "howitzer": 10,
    "rocket_launcher": 4,
    "atgm": 2,
    "default": 10,
}


def compute_fuel_consumption(
    vehicle_type: str,
    distance_km: float = 0,
    flight_hours: float = 0,
) -> Dict[str, Any]:
    """Compute fuel consumption for a movement or flight."""
    rate = _FUEL_RATES.get(vehicle_type, _FUEL_RATES["default"])
    if vehicle_type == "helicopter":
        consumption = rate * flight_hours
    else:
        consumption = rate * distance_km
    return {
        "vehicle_type": vehicle_type,
        "rate": rate,
        "distance_km": distance_km,
        "flight_hours": flight_hours,
        "consumption_liters": round(consumption, 1),
    }


def compute_ammo_consumption(
    weapon_type: str,
    combat_hours: float,
    intensity: float = 1.0,
) -> Dict[str, Any]:
    """Compute ammo consumption for combat duration."""
    rate = _AMMO_RATES.get(weapon_type, _AMMO_RATES["default"])
    consumption = rate * combat_hours * intensity
    return {
        "weapon_type": weapon_type,
        "rate_per_hour": rate,
        "combat_hours": combat_hours,
        "intensity": intensity,
        "total_rounds": round(consumption),
    }


def compute_sustainment_duration(
    on_hand: Dict[str, float],
    consumption_rates: Dict[str, float],
) -> Dict[str, Any]:
    """Compute how long supplies last given current stock and consumption rates."""
    durations = {}
    min_duration = float("inf")
    limiting_item = ""
    for item, stock in on_hand.items():
        rate = consumption_rates.get(item, 1.0)
        if rate > 0:
            dur = stock / rate
        else:
            dur = float("inf")
        durations[item] = round(dur, 1)
        if dur < min_duration:
            min_duration = dur
            limiting_item = item

    return {
        "durations_hours": durations,
        "limiting_factor": limiting_item,
        "max_sustainment_hours": round(min_duration, 1) if min_duration != float("inf") else 999,
    }

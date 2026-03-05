import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import math
from langchain.tools import tool
from _common.data.loader import load_fixture
from _common.engines.logistics_calc import compute_ammo_consumption
from _common.engines.logistics_calc import compute_fuel_consumption

# --- from 4-3-3-medical-support ---
def _haversine(lat1, lon1, lat2, lon2):
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

# --- from 4-3-4-equipment-repair ---
# Default repair time (hours) by equipment category
_REPAIR_TIMES = {
    "tank": {"minor": 4, "moderate": 12, "major": 48},
    "ifv": {"minor": 3, "moderate": 8, "major": 36},
    "apc": {"minor": 2, "moderate": 6, "major": 24},
    "self_propelled_howitzer": {"minor": 4, "moderate": 10, "major": 40},
    "truck": {"minor": 1, "moderate": 4, "major": 16},
    "jeep": {"minor": 1, "moderate": 3, "major": 12},
    "attack_helicopter": {"minor": 6, "moderate": 24, "major": 72},
    "sam": {"minor": 4, "moderate": 16, "major": 48},
    "radar": {"minor": 3, "moderate": 12, "major": 36},
    "default": {"minor": 2, "moderate": 8, "major": 24},
}

# Repair team composition by equipment type
_REPAIR_TEAM_SIZES = {
    "tank": {"minor": 2, "moderate": 4, "major": 8},
    "ifv": {"minor": 2, "moderate": 3, "major": 6},
    "self_propelled_howitzer": {"minor": 2, "moderate": 4, "major": 7},
    "attack_helicopter": {"minor": 3, "moderate": 6, "major": 10},
    "default": {"minor": 1, "moderate": 3, "major": 5},
}


@tool
async def calculate_ammo_requirements(fire_plan: str, duration: str) -> dict:
    """计算各阶段弹药需求量。根据火力计划、作战持续时间和弹药消耗率计算各类弹药需求基数。

    Args:
        fire_plan: 火力计划 JSON，结构: {\"fire_units\": [{\"unit_id\": \"...\", \"weapon_type\": \"howitzer\", \"count\": 6, \"ammo_id\": \"...\"}]} 或 {\"units\": [...]}/{\"entries\": [...]}.
        duration: 持续时间 JSON，结构: 数字(小时) 或 {\"total_hours\": 24, \"phases\": [{\"phase\": \"...\", \"hours\": 8, \"intensity\": 1.0}]}.
    """
    plan_data = json.loads(fire_plan) if isinstance(fire_plan, str) else fire_plan
    duration_data = json.loads(duration) if isinstance(duration, str) else duration

    # Load ammo catalog for reference
    try:
        ammo_catalog = load_fixture("ammo_catalog")
        catalog_records = ammo_catalog.get("records", []) if isinstance(ammo_catalog, dict) else ammo_catalog
    except Exception:
        catalog_records = []

    catalog_by_id = {r.get("ammo_id", ""): r for r in catalog_records}

    # Extract fire plan entries
    fire_units = plan_data.get("fire_units", plan_data.get("units", plan_data.get("entries", [])))
    if not isinstance(fire_units, list):
        fire_units = [plan_data]

    # Extract duration parameters
    if isinstance(duration_data, (int, float)):
        combat_hours = float(duration_data)
        phases = [{"phase": "全程", "hours": combat_hours, "intensity": 1.0}]
    elif isinstance(duration_data, dict):
        combat_hours = duration_data.get("total_hours", duration_data.get("hours", 24))
        phases = duration_data.get("phases", [{"phase": "全程", "hours": combat_hours, "intensity": 1.0}])
    else:
        combat_hours = 24
        phases = [{"phase": "全程", "hours": combat_hours, "intensity": 1.0}]

    # Calculate ammo requirements per unit per phase
    requirements = []
    total_by_type = {}

    for unit_entry in fire_units:
        unit_id = unit_entry.get("unit_id", unit_entry.get("id", "unknown"))
        weapon_type = unit_entry.get("weapon_type", unit_entry.get("type", "howitzer"))
        weapon_count = unit_entry.get("count", unit_entry.get("weapon_count", 1))
        ammo_id = unit_entry.get("ammo_id", "")

        unit_phases = []
        unit_total_rounds = 0

        for phase in phases:
            phase_name = phase.get("phase", phase.get("name", ""))
            phase_hours = phase.get("hours", combat_hours)
            intensity = phase.get("intensity", 1.0)

            consumption = compute_ammo_consumption(
                weapon_type=weapon_type,
                combat_hours=phase_hours,
                intensity=intensity,
            )

            # Multiply by weapon count
            rounds_per_weapon = consumption.get("total_rounds", 0)
            total_rounds = rounds_per_weapon * weapon_count

            unit_phases.append({
                "phase": phase_name,
                "hours": phase_hours,
                "intensity": intensity,
                "rounds_per_weapon": rounds_per_weapon,
                "weapon_count": weapon_count,
                "total_rounds": total_rounds,
            })
            unit_total_rounds += total_rounds

        # Accumulate totals by weapon type
        total_by_type[weapon_type] = total_by_type.get(weapon_type, 0) + unit_total_rounds

        # Get weight info from catalog
        weight_per_round = 0
        if ammo_id and ammo_id in catalog_by_id:
            weight_per_round = catalog_by_id[ammo_id].get("weight_kg", 0)

        requirements.append({
            "unit_id": unit_id,
            "weapon_type": weapon_type,
            "ammo_id": ammo_id,
            "weapon_count": weapon_count,
            "phases": unit_phases,
            "total_rounds": unit_total_rounds,
            "total_weight_kg": round(unit_total_rounds * weight_per_round, 1) if weight_per_round else 0,
        })

    grand_total_rounds = sum(r["total_rounds"] for r in requirements)
    grand_total_weight = sum(r["total_weight_kg"] for r in requirements)

    return {
        "requirements": requirements,
        "total_by_weapon_type": total_by_type,
        "grand_total_rounds": grand_total_rounds,
        "grand_total_weight_kg": round(grand_total_weight, 1),
        "combat_hours": combat_hours,
        "phases_count": len(phases),
        "fire_units_count": len(fire_units),
    }


@tool
async def plan_ammo_supply_route(depots: str, units: str) -> dict:
    """规划弹药补给路线和时机。根据弹药库位置、部队分布和作战节奏确定补给路线和补给时间节点。

    Args:
        depots: 弹药库列表 JSON，结构: [{\"depot_id\": \"...\", \"name\": \"...\", \"position\": {\"lat\": 0, \"lon\": 0}}] 或 {\"depots\": [...]}.
        units: 部队列表 JSON，结构: [{\"unit_id\": \"...\", \"name\": \"...\", \"position\": {\"lat\": 0, \"lon\": 0}}] 或 {\"units\": [...]}.
    """
    depots_data = json.loads(depots) if isinstance(depots, str) else depots
    units_data = json.loads(units) if isinstance(units, str) else units

    depot_list = depots_data if isinstance(depots_data, list) else depots_data.get("depots", [])
    unit_list = units_data if isinstance(units_data, list) else units_data.get("units", [])

    supply_routes = []

    for unit in unit_list:
        unit_id = unit.get("unit_id", unit.get("id", "unknown"))
        unit_name = unit.get("name", unit_id)
        unit_pos = unit.get("position", {})
        unit_lat = unit_pos.get("lat", 0)
        unit_lon = unit_pos.get("lon", 0)

        # Find nearest depot
        best_depot = None
        best_dist = float("inf")
        for depot in depot_list:
            depot_pos = depot.get("position", {})
            dist = _haversine(unit_lat, unit_lon, depot_pos.get("lat", 0), depot_pos.get("lon", 0))
            if dist < best_dist:
                best_dist = dist
                best_depot = depot

        if best_depot is None:
            continue

        # Estimate supply trip time (truck speed ~40 km/h on road)
        trip_time_hours = round(best_dist / 40, 2)
        round_trip_hours = round(trip_time_hours * 2 + 1, 2)  # +1h for loading/unloading

        supply_routes.append({
            "unit_id": unit_id,
            "unit_name": unit_name,
            "unit_position": unit_pos,
            "depot_id": best_depot.get("depot_id", best_depot.get("id", "")),
            "depot_name": best_depot.get("name", ""),
            "depot_position": best_depot.get("position", {}),
            "distance_km": round(best_dist, 2),
            "one_way_time_hours": trip_time_hours,
            "round_trip_hours": round_trip_hours,
            "recommended_schedule": {
                "initial_supply": "H-2h",
                "first_resupply": f"H+{round(round_trip_hours + 4, 1)}h",
                "resupply_interval_hours": round(round_trip_hours + 2, 1),
            },
            "transport_capacity": {
                "trucks_per_trip": 4,
                "tons_per_trip": 20,
            },
        })

    # Sort by distance
    supply_routes.sort(key=lambda r: r["distance_km"])

    return {
        "supply_routes": supply_routes,
        "total_routes": len(supply_routes),
        "depots_used": len(set(r["depot_id"] for r in supply_routes)),
        "units_served": len(supply_routes),
        "avg_distance_km": round(sum(r["distance_km"] for r in supply_routes) / max(len(supply_routes), 1), 2),
    }


@tool
async def calculate_fuel_requirements(units: str, movement_plan: str) -> dict:
    """计算各装备油料需求。根据装备类型、数量、机动距离和作战持续时间计算油料总需求。

    Args:
        units: 部队列表 JSON，结构: [{\"unit_id\": \"...\", \"name\": \"...\", \"vehicles\": [{\"vehicle_type\": \"tank\", \"count\": 10}]}] 或 {\"units\": [...]}.
        movement_plan: 机动计划 JSON，结构: [{\"unit_id\": \"...\", \"distance_km\": 100}] 或 {\"movements\": [...]}/{\"routes\": [...]} 或 {\"default_distance_km\": 100}.
    """
    units_data = json.loads(units) if isinstance(units, str) else units
    plan_data = json.loads(movement_plan) if isinstance(movement_plan, str) else movement_plan

    # Load fuel specs for vehicle range info
    try:
        fuel_specs = load_fixture("fuel_specs")
        fuel_records = fuel_specs.get("records", []) if isinstance(fuel_specs, dict) else fuel_specs
    except Exception:
        fuel_records = []

    fuel_spec_lookup = {r.get("vehicle_type", ""): r for r in fuel_records}

    unit_list = units_data if isinstance(units_data, list) else units_data.get("units", [])
    movements = plan_data if isinstance(plan_data, list) else plan_data.get("movements", plan_data.get("routes", []))

    # Build movement distance lookup by unit_id
    movement_lookup = {}
    for m in movements:
        uid = m.get("unit_id", m.get("id", ""))
        dist = m.get("distance_km", m.get("total_distance_km", 0))
        movement_lookup[uid] = dist

    # Default movement distance if not specified per unit
    default_distance = plan_data.get("default_distance_km", 100) if isinstance(plan_data, dict) else 100

    requirements = []
    total_fuel_liters = 0
    fuel_by_type = {}

    for unit in unit_list:
        unit_id = unit.get("unit_id", unit.get("id", "unknown"))
        unit_name = unit.get("name", unit_id)
        vehicles = unit.get("vehicles", unit.get("equipment", []))

        # If vehicles not specified as list, try to construct from unit type info
        if not isinstance(vehicles, list) or len(vehicles) == 0:
            vehicle_type = unit.get("vehicle_type", unit.get("type", "truck"))
            count = unit.get("vehicle_count", unit.get("count", unit.get("equipment_count", 1)))
            vehicles = [{"vehicle_type": vehicle_type, "count": count}]

        distance_km = movement_lookup.get(unit_id, unit.get("distance_km", default_distance))

        unit_fuel_total = 0
        vehicle_details = []

        for veh in vehicles:
            veh_type = veh.get("vehicle_type", veh.get("type", "truck"))
            veh_count = veh.get("count", veh.get("quantity", 1))
            flight_hours = veh.get("flight_hours", 0)

            consumption = compute_fuel_consumption(
                vehicle_type=veh_type,
                distance_km=distance_km,
                flight_hours=flight_hours,
            )

            per_vehicle_liters = consumption.get("consumption_liters", 0)
            total_liters = round(per_vehicle_liters * veh_count, 1)

            # Get fuel type from specs
            spec = fuel_spec_lookup.get(veh_type, {})
            fuel_type = spec.get("fuel_type", "diesel")
            tank_capacity = spec.get("tank_capacity_liters", 0)
            max_range = spec.get("max_range_km", 0)

            vehicle_details.append({
                "vehicle_type": veh_type,
                "count": veh_count,
                "distance_km": distance_km,
                "fuel_type": fuel_type,
                "consumption_per_vehicle_liters": per_vehicle_liters,
                "total_liters": total_liters,
                "tank_capacity_liters": tank_capacity,
                "max_range_km": max_range,
                "refueling_needed": distance_km > max_range if max_range > 0 else False,
            })

            unit_fuel_total += total_liters
            fuel_by_type[fuel_type] = fuel_by_type.get(fuel_type, 0) + total_liters

        requirements.append({
            "unit_id": unit_id,
            "unit_name": unit_name,
            "distance_km": distance_km,
            "vehicles": vehicle_details,
            "unit_total_liters": round(unit_fuel_total, 1),
        })

        total_fuel_liters += unit_fuel_total

    return {
        "requirements": requirements,
        "fuel_by_type": {k: round(v, 1) for k, v in fuel_by_type.items()},
        "total_fuel_liters": round(total_fuel_liters, 1),
        "total_fuel_tons": round(total_fuel_liters * 0.85 / 1000, 2),  # diesel ~0.85 kg/L
        "units_count": len(requirements),
    }


@tool
async def plan_refueling_points(routes: str, fuel_depots: str) -> dict:
    """规划加油点和油库设置。根据机动路线、装备续航能力和后方油库位置确定前方加油点。

    Args:
        routes: 机动路线列表 JSON，结构: [{\"route_id\": \"...\", \"name\": \"...\", \"waypoints\": [{\"lat\": 0, \"lon\": 0}], \"distance_km\": 0}] 或 {\"routes\": [...]}.
        fuel_depots: 油库列表 JSON，结构: [{\"depot_id\": \"...\", \"name\": \"...\", \"position\": {\"lat\": 0, \"lon\": 0}}] 或 {\"depots\": [...]}.
    """
    routes_data = json.loads(routes) if isinstance(routes, str) else routes
    depots_data = json.loads(fuel_depots) if isinstance(fuel_depots, str) else fuel_depots

    route_list = routes_data if isinstance(routes_data, list) else routes_data.get("routes", [])

    # Load fuel specs for vehicle ranges
    try:
        fuel_specs = load_fixture("fuel_specs")
        fuel_records = fuel_specs.get("records", []) if isinstance(fuel_specs, dict) else fuel_specs
        depots_from_fixture = fuel_specs.get("depots", []) if isinstance(fuel_specs, dict) else []
    except Exception:
        fuel_records = []
        depots_from_fixture = []

    fuel_spec_lookup = {r.get("vehicle_type", ""): r for r in fuel_records}

    # Use provided depots or fallback to fixture depots
    depot_list = depots_data if isinstance(depots_data, list) else depots_data.get("depots", depots_from_fixture)

    # Determine the minimum vehicle range to set refueling interval
    min_range_km = 300  # conservative default
    for spec in fuel_records:
        veh_range = spec.get("max_range_km", 999)
        if veh_range > 0:
            min_range_km = min(min_range_km, veh_range)

    # Refueling point placement: every ~70% of min vehicle range
    refuel_interval_km = max(50, min_range_km * 0.7)

    all_refueling_plans = []

    for route in route_list:
        route_id = route.get("route_id", route.get("id", "unknown"))
        route_name = route.get("name", route_id)
        waypoints = route.get("waypoints", [])
        distance_km = route.get("distance_km", 0)

        # Calculate cumulative distances along waypoints
        cumulative_distances = [0.0]
        for i in range(1, len(waypoints)):
            d = _haversine(
                waypoints[i - 1].get("lat", 0), waypoints[i - 1].get("lon", 0),
                waypoints[i].get("lat", 0), waypoints[i].get("lon", 0)
            )
            cumulative_distances.append(cumulative_distances[-1] + d)

        total_route_dist = cumulative_distances[-1] if cumulative_distances else distance_km

        # Determine refueling point positions
        refueling_points = []
        num_refuel = max(0, int(total_route_dist / refuel_interval_km))

        for rp_idx in range(1, num_refuel + 1):
            target_km = rp_idx * refuel_interval_km

            # Find the waypoint closest to this distance
            best_wp_idx = 0
            for wi in range(len(cumulative_distances)):
                if cumulative_distances[wi] <= target_km:
                    best_wp_idx = wi

            wp = waypoints[min(best_wp_idx, len(waypoints) - 1)]

            # Find nearest depot to this refueling point
            nearest_depot = None
            nearest_dist = float("inf")
            for depot in depot_list:
                d_pos = depot.get("position", {})
                dd = _haversine(wp.get("lat", 0), wp.get("lon", 0),
                                d_pos.get("lat", 0), d_pos.get("lon", 0))
                if dd < nearest_dist:
                    nearest_dist = dd
                    nearest_depot = depot

            refueling_points.append({
                "refuel_point_id": f"{route_id}-RP-{rp_idx:03d}",
                "position": {"lat": wp.get("lat", 0), "lon": wp.get("lon", 0)},
                "distance_from_start_km": round(target_km, 2),
                "nearest_depot": {
                    "depot_id": nearest_depot.get("depot_id", "") if nearest_depot else "",
                    "name": nearest_depot.get("name", "") if nearest_depot else "",
                    "distance_km": round(nearest_dist, 2) if nearest_depot else 0,
                } if nearest_depot else None,
                "capacity_liters": 30000,
                "fuel_types": ["diesel"],
                "vehicles_per_hour": 15,
                "setup_time_hours": 2,
            })

        all_refueling_plans.append({
            "route_id": route_id,
            "route_name": route_name,
            "total_distance_km": round(total_route_dist, 2),
            "refuel_interval_km": round(refuel_interval_km, 2),
            "refueling_points": refueling_points,
            "refueling_points_count": len(refueling_points),
        })

    return {
        "refueling_plans": all_refueling_plans,
        "total_routes": len(all_refueling_plans),
        "total_refueling_points": sum(p["refueling_points_count"] for p in all_refueling_plans),
        "min_vehicle_range_km": round(min_range_km, 2),
        "refuel_interval_km": round(refuel_interval_km, 2),
        "depots_available": len(depot_list),
    }


@tool
async def plan_medical_stations(units: str, expected_casualties: str) -> dict:
    """规划救护站位置。根据部队部署、预期伤亡规模和地形条件确定各级救护站的设置位置。

    Args:
        units: 部队列表 JSON，结构: [{\"unit_id\": \"...\", \"name\": \"...\", \"strength\": 100, \"position\": {\"lat\": 0, \"lon\": 0}}] 或 {\"units\": [...]}.
        expected_casualties: 预期伤亡 JSON，结构: 数字(总数) 或 {\"total_expected\": 100, \"casualty_rate\": 0.05}.
    """
    units_data = json.loads(units) if isinstance(units, str) else units
    casualties_data = json.loads(expected_casualties) if isinstance(expected_casualties, str) else expected_casualties

    # Load medical facilities fixture
    try:
        med_data = load_fixture("medical_facilities")
        existing_stations = med_data.get("records", []) if isinstance(med_data, dict) else med_data
        evac_hospitals = med_data.get("evacuation_hospitals", []) if isinstance(med_data, dict) else []
    except Exception:
        existing_stations = []
        evac_hospitals = []

    unit_list = units_data if isinstance(units_data, list) else units_data.get("units", [])

    # Extract casualty parameters
    if isinstance(casualties_data, (int, float)):
        total_expected = int(casualties_data)
        casualty_rate = 0.05
    elif isinstance(casualties_data, dict):
        total_expected = casualties_data.get("total_expected", casualties_data.get("count", 0))
        casualty_rate = casualties_data.get("casualty_rate", 0.05)
    else:
        total_expected = 0
        casualty_rate = 0.05

    # If total not provided, estimate from unit strengths
    if total_expected == 0:
        total_strength = sum(u.get("strength", 0) for u in unit_list)
        total_expected = int(total_strength * casualty_rate)

    # Classify expected casualties
    kia_rate = 0.25  # killed in action
    wia_serious_rate = 0.35  # seriously wounded
    wia_light_rate = 0.40  # lightly wounded
    kia = int(total_expected * kia_rate)
    wia_serious = int(total_expected * wia_serious_rate)
    wia_light = int(total_expected * wia_light_rate)

    # Plan station placement based on unit positions
    # Level 1: Forward Aid Points (close to front line units)
    # Level 2: Brigade Aid Stations (behind brigade positions)
    # Level 3: Field Hospital (division rear area)

    planned_stations = []

    # Determine average front line and rear positions
    unit_positions = []
    for u in unit_list:
        pos = u.get("position", {})
        if pos:
            unit_positions.append(pos)

    if unit_positions:
        avg_lat = sum(p.get("lat", 0) for p in unit_positions) / len(unit_positions)
        avg_lon = sum(p.get("lon", 0) for p in unit_positions) / len(unit_positions)
    else:
        avg_lat, avg_lon = 40.0, 117.0

    # Check existing stations and recommend adjustments
    for station in existing_stations:
        station_type = station.get("type", "")
        capacity = station.get("capacity", 0)
        current_load = station.get("current_load", 0)
        available = capacity - current_load

        # Determine if station can handle expected load
        if station_type == "field_hospital":
            expected_load = wia_serious
        elif station_type == "brigade_aid_station":
            expected_load = int((wia_serious + wia_light) / max(1, sum(1 for s in existing_stations if s.get("type") == "brigade_aid_station")))
        elif station_type == "forward_aid_point":
            expected_load = int(wia_light / max(1, sum(1 for s in existing_stations if s.get("type") == "forward_aid_point")))
        else:
            expected_load = 0

        status = "adequate" if available >= expected_load else "overloaded"
        shortfall = max(0, expected_load - available)

        planned_stations.append({
            "station_id": station.get("station_id", ""),
            "name": station.get("name", ""),
            "type": station_type,
            "position": station.get("position", {}),
            "capacity": capacity,
            "current_load": current_load,
            "expected_load": expected_load,
            "available_capacity": available,
            "status": status,
            "shortfall": shortfall,
            "capabilities": station.get("capabilities", []),
            "recommendation": f"需增设{shortfall}个床位" if shortfall > 0 else "容量充足",
        })

    # Check if additional forward aid points are needed
    forward_points = [s for s in planned_stations if s["type"] == "forward_aid_point"]
    if len(forward_points) < max(2, len(unit_list) // 3):
        additional_needed = max(2, len(unit_list) // 3) - len(forward_points)
        for i in range(additional_needed):
            if i < len(unit_list):
                u_pos = unit_list[i].get("position", {})
                planned_stations.append({
                    "station_id": f"MS-NEW-{i + 1:03d}",
                    "name": f"新增前沿急救点{chr(67 + i)}",
                    "type": "forward_aid_point",
                    "position": {
                        "lat": u_pos.get("lat", avg_lat) - 0.02,  # slightly behind the unit
                        "lon": u_pos.get("lon", avg_lon),
                    },
                    "capacity": 20,
                    "current_load": 0,
                    "expected_load": int(wia_light / max(1, len(forward_points) + additional_needed)),
                    "available_capacity": 20,
                    "status": "planned",
                    "shortfall": 0,
                    "capabilities": ["急救", "止血"],
                    "recommendation": "建议新增前沿急救点",
                })

    return {
        "planned_stations": planned_stations,
        "total_stations": len(planned_stations),
        "casualty_estimate": {
            "total_expected": total_expected,
            "casualty_rate": casualty_rate,
            "kia": kia,
            "wia_serious": wia_serious,
            "wia_light": wia_light,
        },
        "capacity_summary": {
            "total_capacity": sum(s.get("capacity", 0) for s in planned_stations),
            "total_current_load": sum(s.get("current_load", 0) for s in planned_stations),
            "overloaded_stations": sum(1 for s in planned_stations if s.get("status") == "overloaded"),
        },
        "evacuation_hospitals_available": len(evac_hospitals),
    }


@tool
async def plan_evacuation_routes(stations: str, hospitals: str) -> dict:
    """规划伤员后送路线。根据救护站和后方医院位置规划伤员分级后送路线和转运方式。

    Args:
        stations: 救护站列表 JSON (plan_medical_stations 的输出)，结构: [{\"station_id\": \"...\", \"name\": \"...\", \"type\": \"forward_aid_point|brigade_aid_station|field_hospital\", \"position\": {\"lat\": 0, \"lon\": 0}}] 或 {\"planned_stations\": [...]}/{\"stations\": [...]}.
        hospitals: 后方医院列表 JSON，结构: [{\"hospital_id\": \"...\", \"name\": \"...\", \"position\": {\"lat\": 0, \"lon\": 0}}] 或 {\"hospitals\": [...]}/{\"evacuation_hospitals\": [...]}. 留空则自动加载 medical_facilities fixture.
    """
    stations_data = json.loads(stations) if isinstance(stations, str) else stations
    hospitals_data = json.loads(hospitals) if isinstance(hospitals, str) else hospitals

    station_list = stations_data if isinstance(stations_data, list) else stations_data.get("planned_stations", stations_data.get("stations", []))
    hospital_list = hospitals_data if isinstance(hospitals_data, list) else hospitals_data.get("hospitals", hospitals_data.get("evacuation_hospitals", []))

    # If no hospitals provided, load from fixture
    if not hospital_list:
        try:
            med_data = load_fixture("medical_facilities")
            hospital_list = med_data.get("evacuation_hospitals", []) if isinstance(med_data, dict) else []
        except Exception:
            hospital_list = []

    # Build evacuation chain:
    # Forward Aid Point -> Brigade Aid Station -> Field Hospital -> Rear Hospital/Evacuation Hospital
    station_by_type = {}
    for s in station_list:
        stype = s.get("type", "")
        station_by_type.setdefault(stype, []).append(s)

    evacuation_routes = []

    # Forward -> Brigade
    for fap in station_by_type.get("forward_aid_point", []):
        # Find nearest brigade aid station
        best_bas = None
        best_dist = float("inf")
        fap_pos = fap.get("position", {})
        for bas in station_by_type.get("brigade_aid_station", []):
            bas_pos = bas.get("position", {})
            dist = _haversine(fap_pos.get("lat", 0), fap_pos.get("lon", 0),
                              bas_pos.get("lat", 0), bas_pos.get("lon", 0))
            if dist < best_dist:
                best_dist = dist
                best_bas = bas

        if best_bas:
            evacuation_routes.append({
                "route_id": f"EVAC-{len(evacuation_routes) + 1:03d}",
                "from_station": fap.get("station_id", ""),
                "from_name": fap.get("name", ""),
                "from_type": "forward_aid_point",
                "to_station": best_bas.get("station_id", ""),
                "to_name": best_bas.get("name", ""),
                "to_type": "brigade_aid_station",
                "distance_km": round(best_dist, 2),
                "transport_mode": "装甲救护车/担架",
                "estimated_time_min": round(best_dist / 30 * 60, 0),  # ~30 km/h
                "casualty_types": ["轻伤", "中度伤"],
                "priority": "routine",
            })

    # Brigade -> Field Hospital
    for bas in station_by_type.get("brigade_aid_station", []):
        best_fh = None
        best_dist = float("inf")
        bas_pos = bas.get("position", {})
        for fh in station_by_type.get("field_hospital", []):
            fh_pos = fh.get("position", {})
            dist = _haversine(bas_pos.get("lat", 0), bas_pos.get("lon", 0),
                              fh_pos.get("lat", 0), fh_pos.get("lon", 0))
            if dist < best_dist:
                best_dist = dist
                best_fh = fh

        if best_fh:
            evacuation_routes.append({
                "route_id": f"EVAC-{len(evacuation_routes) + 1:03d}",
                "from_station": bas.get("station_id", ""),
                "from_name": bas.get("name", ""),
                "from_type": "brigade_aid_station",
                "to_station": best_fh.get("station_id", ""),
                "to_name": best_fh.get("name", ""),
                "to_type": "field_hospital",
                "distance_km": round(best_dist, 2),
                "transport_mode": "野战救护车",
                "estimated_time_min": round(best_dist / 40 * 60, 0),
                "casualty_types": ["重伤", "需手术"],
                "priority": "urgent",
            })

    # Field Hospital -> Rear Hospital
    for fh in station_by_type.get("field_hospital", []):
        fh_pos = fh.get("position", {})
        for hosp in hospital_list:
            hosp_pos = hosp.get("position", {})
            dist = _haversine(fh_pos.get("lat", 0), fh_pos.get("lon", 0),
                              hosp_pos.get("lat", 0), hosp_pos.get("lon", 0))
            evacuation_routes.append({
                "route_id": f"EVAC-{len(evacuation_routes) + 1:03d}",
                "from_station": fh.get("station_id", ""),
                "from_name": fh.get("name", ""),
                "from_type": "field_hospital",
                "to_station": hosp.get("hospital_id", hosp.get("station_id", "")),
                "to_name": hosp.get("name", ""),
                "to_type": "rear_hospital",
                "distance_km": round(dist, 2),
                "transport_mode": "救护车/直升机",
                "estimated_time_min": round(dist / 50 * 60, 0),
                "casualty_types": ["危重伤", "需专科治疗"],
                "priority": "emergency",
            })

    # Check for medevac helicopter routes (direct from forward to field hospital)
    medevac_units = station_by_type.get("medevac", [])
    for mv in medevac_units:
        mv_pos = mv.get("position", {})
        for fh in station_by_type.get("field_hospital", []):
            fh_pos = fh.get("position", {})
            dist = _haversine(mv_pos.get("lat", 0), mv_pos.get("lon", 0),
                              fh_pos.get("lat", 0), fh_pos.get("lon", 0))
            evacuation_routes.append({
                "route_id": f"EVAC-AIR-{len(evacuation_routes) + 1:03d}",
                "from_station": mv.get("station_id", ""),
                "from_name": mv.get("name", ""),
                "from_type": "medevac",
                "to_station": fh.get("station_id", ""),
                "to_name": fh.get("name", ""),
                "to_type": "field_hospital",
                "distance_km": round(dist, 2),
                "transport_mode": "医疗直升机",
                "estimated_time_min": round(dist / 200 * 60, 0),  # ~200 km/h
                "casualty_types": ["危重伤", "紧急后送"],
                "priority": "emergency",
            })

    return {
        "evacuation_routes": evacuation_routes,
        "total_routes": len(evacuation_routes),
        "ground_routes": sum(1 for r in evacuation_routes if "AIR" not in r.get("route_id", "")),
        "air_routes": sum(1 for r in evacuation_routes if "AIR" in r.get("route_id", "")),
        "evacuation_chain": [
            "前沿急救点 -> 旅救护所 (装甲救护车/担架)",
            "旅救护所 -> 师野战医院 (野战救护车)",
            "师野战医院 -> 后方医院 (救护车/直升机)",
        ],
        "hospitals_available": len(hospital_list),
    }


@tool
async def plan_repair_teams(units: str, expected_damage: str) -> dict:
    """配置维修力量和抢修优先级。根据装备编成和预期战损确定维修分队部署和装备抢修优先顺序。

    Args:
        units: 部队列表 JSON，结构: [{\"unit_id\": \"...\", \"name\": \"...\", \"equipment_type\": \"tank\", \"equipment_count\": 10}] 或 {\"units\": [...]}.
        expected_damage: 预期战损 JSON，结构: {\"default_rate\": 0.10, \"damages\": [...]} 或 {\"tank\": 0.15, \"ifv\": 0.10, \"damage_rate\": 0.10}.
    """
    units_data = json.loads(units) if isinstance(units, str) else units
    damage_data = json.loads(expected_damage) if isinstance(expected_damage, str) else expected_damage

    # Load equipment status for current state
    try:
        equip_status = load_fixture("equipment_status")
        status_records = equip_status.get("records", []) if isinstance(equip_status, dict) else equip_status
    except Exception:
        status_records = []

    unit_list = units_data if isinstance(units_data, list) else units_data.get("units", [])
    damage_rates = damage_data if isinstance(damage_data, dict) else {}
    damage_list = damage_data.get("damages", damage_data.get("expected_damages", [])) if isinstance(damage_data, dict) else []

    # Default damage rate if not provided as detailed list
    default_damage_rate = damage_rates.get("default_rate", 0.10)

    # Build repair assignments
    repair_assignments = []
    total_repair_teams_needed = 0
    total_minor = 0
    total_moderate = 0
    total_major = 0

    # Priority mapping: critical combat systems first
    priority_order = {
        "tank": 1,
        "ifv": 2,
        "self_propelled_howitzer": 3,
        "sam": 3,
        "attack_helicopter": 2,
        "radar": 4,
        "truck": 5,
        "jeep": 6,
    }

    for unit in unit_list:
        unit_id = unit.get("unit_id", unit.get("id", "unknown"))
        unit_name = unit.get("name", unit_id)

        # Get equipment for this unit from status records
        unit_equipment = [r for r in status_records if r.get("unit_id") == unit_id]
        if not unit_equipment:
            # Create synthetic equipment list from unit data
            equip_type = unit.get("equipment_type", unit.get("type", "default"))
            equip_count = unit.get("equipment_count", 10)
            unit_equipment = [{"equipment_id": f"{unit_id}-EQ", "type": equip_type, "total": equip_count, "damaged": int(equip_count * default_damage_rate)}]

        equipment_plans = []
        for equip in unit_equipment:
            eq_type = equip.get("type", "default")
            eq_total = equip.get("total", 0)
            already_damaged = equip.get("damaged", 0)

            # Get expected damage rate for this type
            type_damage_rate = damage_rates.get(eq_type, damage_rates.get("damage_rate", default_damage_rate))
            expected_new_damage = max(0, int(eq_total * type_damage_rate) - already_damaged)
            total_damaged = already_damaged + expected_new_damage

            # Classify damage severity
            minor_count = int(total_damaged * 0.5)
            moderate_count = int(total_damaged * 0.35)
            major_count = total_damaged - minor_count - moderate_count

            total_minor += minor_count
            total_moderate += moderate_count
            total_major += major_count

            # Calculate repair team requirements
            repair_times = _REPAIR_TIMES.get(eq_type, _REPAIR_TIMES["default"])
            team_sizes = _REPAIR_TEAM_SIZES.get(eq_type, _REPAIR_TEAM_SIZES["default"])

            teams_for_minor = math.ceil(minor_count * team_sizes.get("minor", 1) / 4)
            teams_for_moderate = math.ceil(moderate_count * team_sizes.get("moderate", 3) / 2)
            teams_for_major = math.ceil(major_count * team_sizes.get("major", 5) / 1)
            teams_needed = teams_for_minor + teams_for_moderate + teams_for_major
            total_repair_teams_needed += teams_needed

            priority = priority_order.get(eq_type, 5)

            equipment_plans.append({
                "equipment_id": equip.get("equipment_id", ""),
                "equipment_type": eq_type,
                "equipment_name": equip.get("name", eq_type),
                "total_count": eq_total,
                "currently_damaged": already_damaged,
                "expected_new_damage": expected_new_damage,
                "damage_breakdown": {
                    "minor": minor_count,
                    "moderate": moderate_count,
                    "major": major_count,
                },
                "repair_time_hours": {
                    "minor": repair_times["minor"],
                    "moderate": repair_times["moderate"],
                    "major": repair_times["major"],
                },
                "teams_needed": teams_needed,
                "repair_priority": priority,
            })

        # Sort equipment by priority
        equipment_plans.sort(key=lambda e: e["repair_priority"])

        repair_assignments.append({
            "unit_id": unit_id,
            "unit_name": unit_name,
            "equipment_plans": equipment_plans,
            "total_teams_needed": sum(e["teams_needed"] for e in equipment_plans),
        })

    return {
        "repair_assignments": repair_assignments,
        "total_units": len(repair_assignments),
        "total_repair_teams_needed": total_repair_teams_needed,
        "damage_summary": {
            "total_minor": total_minor,
            "total_moderate": total_moderate,
            "total_major": total_major,
            "total_damaged": total_minor + total_moderate + total_major,
        },
        "priority_guidance": [
            "优先级1: 坦克、步战车 - 恢复主战装备战斗力",
            "优先级2: 武装直升机 - 恢复空中火力支援",
            "优先级3: 自行火炮、防空导弹 - 恢复火力和防空能力",
            "优先级4: 雷达、通信设备 - 恢复态势感知",
            "优先级5: 运输车辆 - 恢复后勤保障能力",
        ],
    }


@tool
async def plan_spare_parts(equipment: str, failure_rates: str) -> dict:
    """规划抢修器材储备。根据装备类型、数量和战场故障率计算所需备件和维修器材储备量。

    Args:
        equipment: 装备列表 JSON，结构: [{\"equipment_id\": \"...\", \"type\": \"tank\", \"name\": \"...\", \"total\": 20}] 或 {\"equipment\": [...]}/{\"records\": [...]}.
        failure_rates: 故障率参数 JSON，结构: {\"combat_days\": 7, \"default_rate\": 0.02, \"rates\": {\"tank\": 0.03}}.
    """
    equip_data = json.loads(equipment) if isinstance(equipment, str) else equipment
    rates_data = json.loads(failure_rates) if isinstance(failure_rates, str) else failure_rates

    equip_list = equip_data if isinstance(equip_data, list) else equip_data.get("equipment", equip_data.get("records", []))
    combat_days = rates_data.get("combat_days", 7) if isinstance(rates_data, dict) else 7
    default_failure_rate = rates_data.get("default_rate", 0.02) if isinstance(rates_data, dict) else 0.02
    rate_overrides = rates_data.get("rates", {}) if isinstance(rates_data, dict) else {}

    # Common spare parts by equipment category
    _SPARE_PARTS_CATALOG = {
        "tank": [
            {"part": "履带板", "quantity_per_repair": 4, "weight_kg": 12},
            {"part": "发动机滤清器", "quantity_per_repair": 2, "weight_kg": 3},
            {"part": "液压油管", "quantity_per_repair": 3, "weight_kg": 2},
            {"part": "炮管清洁器材", "quantity_per_repair": 1, "weight_kg": 5},
            {"part": "观瞄镜片", "quantity_per_repair": 1, "weight_kg": 1},
        ],
        "ifv": [
            {"part": "轮胎/负重轮", "quantity_per_repair": 2, "weight_kg": 15},
            {"part": "发动机滤清器", "quantity_per_repair": 2, "weight_kg": 2},
            {"part": "液压密封件", "quantity_per_repair": 4, "weight_kg": 0.5},
            {"part": "电气接插件", "quantity_per_repair": 3, "weight_kg": 0.3},
        ],
        "self_propelled_howitzer": [
            {"part": "驻锄液压缸", "quantity_per_repair": 1, "weight_kg": 20},
            {"part": "火控计算机板卡", "quantity_per_repair": 1, "weight_kg": 2},
            {"part": "弹药输送机构件", "quantity_per_repair": 2, "weight_kg": 5},
            {"part": "履带板", "quantity_per_repair": 3, "weight_kg": 10},
        ],
        "truck": [
            {"part": "轮胎", "quantity_per_repair": 1, "weight_kg": 25},
            {"part": "风扇皮带", "quantity_per_repair": 1, "weight_kg": 0.5},
            {"part": "刹车片", "quantity_per_repair": 2, "weight_kg": 2},
            {"part": "灯泡组", "quantity_per_repair": 1, "weight_kg": 0.3},
        ],
        "default": [
            {"part": "通用密封件套装", "quantity_per_repair": 1, "weight_kg": 1},
            {"part": "紧固件套装", "quantity_per_repair": 1, "weight_kg": 2},
            {"part": "电气维修套件", "quantity_per_repair": 1, "weight_kg": 3},
        ],
    }

    spare_parts_plan = []
    total_parts = 0
    total_weight_kg = 0

    for equip in equip_list:
        eq_id = equip.get("equipment_id", equip.get("id", "unknown"))
        eq_type = equip.get("type", equip.get("equipment_type", "default"))
        eq_name = equip.get("name", eq_type)
        eq_count = equip.get("total", equip.get("count", equip.get("operational", 1)))

        failure_rate = rate_overrides.get(eq_type, rate_overrides.get(eq_id, default_failure_rate))

        # Expected failures over combat period
        expected_failures = math.ceil(eq_count * failure_rate * combat_days)

        # Add safety margin of 20%
        planned_repairs = math.ceil(expected_failures * 1.2)

        # Get parts list for this equipment type
        parts_template = _SPARE_PARTS_CATALOG.get(eq_type, _SPARE_PARTS_CATALOG["default"])

        parts_required = []
        equip_weight = 0
        equip_parts_count = 0
        for part in parts_template:
            qty = part["quantity_per_repair"] * planned_repairs
            weight = part["weight_kg"] * qty
            parts_required.append({
                "part_name": part["part"],
                "quantity_per_repair": part["quantity_per_repair"],
                "total_quantity": qty,
                "unit_weight_kg": part["weight_kg"],
                "total_weight_kg": round(weight, 1),
            })
            equip_weight += weight
            equip_parts_count += qty

        total_parts += equip_parts_count
        total_weight_kg += equip_weight

        spare_parts_plan.append({
            "equipment_id": eq_id,
            "equipment_name": eq_name,
            "equipment_type": eq_type,
            "total_count": eq_count,
            "failure_rate_per_day": failure_rate,
            "combat_days": combat_days,
            "expected_failures": expected_failures,
            "planned_repairs": planned_repairs,
            "parts_required": parts_required,
            "total_parts_count": equip_parts_count,
            "total_weight_kg": round(equip_weight, 1),
        })

    return {
        "spare_parts_plan": spare_parts_plan,
        "total_equipment_types": len(spare_parts_plan),
        "total_parts_items": total_parts,
        "total_weight_kg": round(total_weight_kg, 1),
        "total_weight_tons": round(total_weight_kg / 1000, 2),
        "combat_days": combat_days,
        "planning_parameters": {
            "default_failure_rate": default_failure_rate,
            "safety_margin": "20%",
        },
    }

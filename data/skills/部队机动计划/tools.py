import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import math
from langchain.tools import tool
from _common.data.loader import load_fixture
from _common.engines.movement import compute_movement_time

# --- from 4-2-1-route-planning ---
def _interpolate_waypoints(start_pos, end_pos, num_waypoints, offset_factor=0.0):
    """Generate intermediate waypoints between start and end with optional lateral offset."""
    waypoints = [start_pos]
    for i in range(1, num_waypoints + 1):
        fraction = i / (num_waypoints + 1)
        lat = start_pos.get("lat", 0) + (end_pos.get("lat", 0) - start_pos.get("lat", 0)) * fraction
        lon = start_pos.get("lon", 0) + (end_pos.get("lon", 0) - start_pos.get("lon", 0)) * fraction
        # Apply lateral offset for alternate routes
        lat += offset_factor * math.sin(fraction * math.pi)
        lon += offset_factor * math.cos(fraction * math.pi) * 0.5
        waypoints.append({
            "lat": round(lat, 4),
            "lon": round(lon, 4),
            "waypoint_id": f"WP-{i:03d}",
        })
    waypoints.append(end_pos)
    return waypoints


def _haversine(lat1, lon1, lat2, lon2):
    """Haversine distance in km."""
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _compute_route_distance(waypoints):
    """Compute total distance along waypoints."""
    total = 0.0
    for i in range(len(waypoints) - 1):
        p1, p2 = waypoints[i], waypoints[i + 1]
        total += _haversine(p1.get("lat", 0), p1.get("lon", 0), p2.get("lat", 0), p2.get("lon", 0))
    return round(total, 2)

@tool
async def plan_movement_routes(start: str, end: str, terrain: str, threats: str) -> dict:
    """规划主备机动路线。综合考虑地形、道路条件、敌方威胁和通行能力规划主路线和备选路线。

    Args:
        start: 起点 JSON，结构: {"position": {"lat": 0, "lon": 0}} 或直接 {"lat": 0, "lon": 0}。
        end: 终点 JSON，结构同 start。
        terrain: 地形条件 JSON，结构: {"type": "road|trail|open", "weather": "clear|rain|fog|snow|storm"}。
        threats: 威胁信息 JSON，结构: [{"position": {"lat": 0, "lon": 0}, "range_km": 5}] 或 {"threats": [...]}。
    """
    start_data = json.loads(start) if isinstance(start, str) else start
    end_data = json.loads(end) if isinstance(end, str) else end
    terrain_data = json.loads(terrain) if isinstance(terrain, str) else terrain
    threats_data = json.loads(threats) if isinstance(threats, str) else threats

    start_pos = start_data.get("position", start_data) if isinstance(start_data, dict) else start_data
    end_pos = end_data.get("position", end_data) if isinstance(end_data, dict) else end_data

    # Load terrain grid for enrichment
    try:
        terrain_grid = load_fixture("terrain_grid")
        terrain_cells = terrain_grid.get("cells", []) if isinstance(terrain_grid, dict) else terrain_grid
    except Exception:
        terrain_cells = []

    terrain_type = terrain_data.get("type", terrain_data.get("terrain_type", "road"))
    weather = terrain_data.get("weather", "clear")

    threat_list = threats_data if isinstance(threats_data, list) else threats_data.get("threats", threats_data.get("threat_zones", []))
    threat_count = len(threat_list)

    # Generate 3 route options with different characteristics
    route_configs = [
        {"name": "主路线-公路快速通行", "terrain_type": "road", "offset": 0.0, "waypoints": 4,
         "description": "沿主要公路快速机动，速度快但暴露风险较高"},
        {"name": "备用路线-越野隐蔽", "terrain_type": "trail", "offset": 0.03, "waypoints": 5,
         "description": "利用小路和地形隐蔽机动，速度较慢但安全性高"},
        {"name": "备用路线-迂回避威胁", "terrain_type": "open", "offset": -0.05, "waypoints": 6,
         "description": "迂回绕过已知威胁区域，距离较远但避开敌方火力"},
    ]

    routes = []
    for idx, config in enumerate(route_configs):
        waypoints = _interpolate_waypoints(start_pos, end_pos, config["waypoints"], config["offset"])
        distance_km = _compute_route_distance(waypoints)

        # Compute movement time
        move_result = compute_movement_time(distance_km, speed_kmh=40, terrain_type=config["terrain_type"], weather=weather)

        # Evaluate threat exposure (simplified)
        threat_exposure = 0
        for wp in waypoints:
            for threat in threat_list:
                t_pos = threat.get("position", {})
                t_range = threat.get("range_km", threat.get("radius_km", 5))
                dist_to_threat = _haversine(wp.get("lat", 0), wp.get("lon", 0),
                                            t_pos.get("lat", 0), t_pos.get("lon", 0))
                if dist_to_threat < t_range:
                    threat_exposure += 1

        # Score the route (lower is better)
        time_hours = move_result.get("time_hours", 999)
        safety_score = max(0, 100 - threat_exposure * 15)
        speed_score = max(0, 100 - time_hours * 10)
        overall_score = round((safety_score * 0.6 + speed_score * 0.4), 1)

        route_entry = {
            "route_id": f"ROUTE-{idx + 1:02d}",
            "name": config["name"],
            "description": config["description"],
            "terrain_type": config["terrain_type"],
            "waypoints": waypoints,
            "waypoint_count": len(waypoints),
            "distance_km": distance_km,
            "movement_time": move_result,
            "threat_exposure_points": threat_exposure,
            "evaluation": {
                "safety_score": safety_score,
                "speed_score": speed_score,
                "overall_score": overall_score,
            },
            "recommended": idx == 0,
        }
        routes.append(route_entry)

    # Mark the best route as recommended
    best_route = max(routes, key=lambda r: r["evaluation"]["overall_score"])
    for r in routes:
        r["recommended"] = (r["route_id"] == best_route["route_id"])

    return {
        "routes": routes,
        "total_routes": len(routes),
        "recommended_route": best_route["route_id"],
        "start_position": start_pos,
        "end_position": end_pos,
        "threat_count": threat_count,
    }


@tool
async def identify_route_support_points(routes: str) -> dict:
    """识别沿途保障点位。在机动路线上标识适合设置油料、弹药、饮食、医疗等保障的点位。"""
    routes_data = json.loads(routes) if isinstance(routes, str) else routes

    route_list = routes_data if isinstance(routes_data, list) else routes_data.get("routes", [])

    all_support_points = []

    for route in route_list:
        route_id = route.get("route_id", route.get("id", "unknown"))
        waypoints = route.get("waypoints", [])
        distance_km = route.get("distance_km", 0)

        support_points = []
        # Place support points approximately every 30-50 km along the route
        support_interval_km = 40
        num_support = max(1, int(distance_km / support_interval_km))

        # Use waypoints to place support points
        support_types = [
            {"type": "refueling", "name": "加油点", "interval_priority": 1},
            {"type": "rest", "name": "休息点", "interval_priority": 2},
            {"type": "rally", "name": "集结点", "interval_priority": 3},
            {"type": "medical", "name": "医疗救护点", "interval_priority": 2},
            {"type": "ammo", "name": "弹药补给点", "interval_priority": 3},
        ]

        for i, wp in enumerate(waypoints):
            if i == 0 or i == len(waypoints) - 1:
                continue  # Skip start and end

            # Determine what kind of support point to place here
            point_types = []
            if i % 2 == 1:
                point_types.append("refueling")
                point_types.append("rest")
            if i == len(waypoints) // 2:
                point_types.append("rally")
                point_types.append("medical")
                point_types.append("ammo")
            if not point_types:
                point_types.append("rest")

            for pt in point_types:
                type_info = next((s for s in support_types if s["type"] == pt), support_types[0])
                sp = {
                    "support_point_id": f"{route_id}-SP-{len(support_points) + 1:03d}",
                    "route_id": route_id,
                    "type": pt,
                    "name": f"{type_info['name']}-{route_id}-{i}",
                    "position": {
                        "lat": wp.get("lat", 0),
                        "lon": wp.get("lon", 0),
                    },
                    "waypoint_index": i,
                    "capabilities": _get_support_capabilities(pt),
                    "capacity": _get_support_capacity(pt),
                }
                support_points.append(sp)

        all_support_points.append({
            "route_id": route_id,
            "route_name": route.get("name", route_id),
            "support_points": support_points,
            "total_support_points": len(support_points),
        })

    return {
        "route_support_points": all_support_points,
        "total_routes": len(all_support_points),
        "total_support_points": sum(r["total_support_points"] for r in all_support_points),
    }


def _get_support_capabilities(support_type):
    """Return capabilities for a support point type."""
    caps = {
        "refueling": ["柴油加注", "航空煤油加注", "油料检测"],
        "rest": ["人员休息", "饮食供应", "饮水供应"],
        "rally": ["部队集结", "指挥协调", "通信中继"],
        "medical": ["战场急救", "止血包扎", "伤员转运"],
        "ammo": ["弹药分发", "弹药储存", "引信检查"],
    }
    return caps.get(support_type, ["基本保障"])


def _get_support_capacity(support_type):
    """Return default capacity for a support point type."""
    caps = {
        "refueling": {"vehicles_per_hour": 20, "fuel_reserve_liters": 50000},
        "rest": {"personnel_capacity": 500, "meal_capacity": 300},
        "rally": {"unit_capacity": "营级", "vehicle_capacity": 100},
        "medical": {"beds": 20, "ambulances": 4},
        "ammo": {"storage_tons": 50, "distribution_rate": "连级/小时"},
    }
    return caps.get(support_type, {})


@tool
async def calculate_movement_times(routes: str, unit_speeds: str) -> dict:
    """计算各经过点到达时间。根据路线距离、道路条件和部队行军速度推算各关键点的预计到达时间。"""
    routes_data = json.loads(routes) if isinstance(routes, str) else routes
    speeds_data = json.loads(unit_speeds) if isinstance(unit_speeds, str) else unit_speeds

    route_list = routes_data if isinstance(routes_data, list) else routes_data.get("routes", [])
    unit_list = speeds_data if isinstance(speeds_data, list) else speeds_data.get("units", speeds_data.get("unit_speeds", []))

    all_results = []

    for route in route_list:
        route_id = route.get("route_id", route.get("id", "unknown"))
        waypoints = route.get("waypoints", [])
        terrain_type = route.get("terrain_type", "road")
        weather = route.get("weather", "clear")

        for unit in unit_list:
            unit_id = unit.get("unit_id", unit.get("id", "unknown"))
            unit_name = unit.get("name", unit_id)
            speed_kmh = unit.get("speed_kmh", unit.get("march_speed", 30))

            segment_times = []
            cumulative_hours = 0.0

            for i in range(len(waypoints) - 1):
                p1 = waypoints[i]
                p2 = waypoints[i + 1]
                dist = _haversine(
                    p1.get("lat", 0), p1.get("lon", 0),
                    p2.get("lat", 0), p2.get("lon", 0)
                )

                move_result = compute_movement_time(
                    distance_km=dist,
                    speed_kmh=speed_kmh,
                    terrain_type=terrain_type,
                    weather=weather,
                )

                seg_time = move_result.get("time_hours", 0)
                segment_times.append({
                    "segment": i + 1,
                    "from_waypoint": p1.get("waypoint_id", f"WP-{i}"),
                    "to_waypoint": p2.get("waypoint_id", f"WP-{i + 1}"),
                    "distance_km": round(dist, 2),
                    "effective_speed_kmh": move_result.get("effective_speed_kmh", speed_kmh),
                    "time_hours": seg_time,
                    "cumulative_start_hours": round(cumulative_hours, 2),
                    "cumulative_end_hours": round(cumulative_hours + seg_time, 2),
                })
                cumulative_hours += seg_time

            total_distance = sum(s["distance_km"] for s in segment_times)

            all_results.append({
                "route_id": route_id,
                "unit_id": unit_id,
                "unit_name": unit_name,
                "base_speed_kmh": speed_kmh,
                "terrain_type": terrain_type,
                "weather": weather,
                "segments": segment_times,
                "total_distance_km": round(total_distance, 2),
                "total_time_hours": round(cumulative_hours, 2),
            })

    return {
        "movement_times": all_results,
        "total_combinations": len(all_results),
        "routes_count": len(route_list),
        "units_count": len(unit_list),
    }


@tool
async def build_movement_timetable(times: str, units: str) -> dict:
    """生成完整机动时间表。将各部队各经过点时间汇总为统一的机动时间表文档。"""
    times_data = json.loads(times) if isinstance(times, str) else times
    units_data = json.loads(units) if isinstance(units, str) else units

    movement_times = times_data if isinstance(times_data, list) else times_data.get("movement_times", [])
    unit_list = units_data if isinstance(units_data, list) else units_data.get("units", [])

    # Build a lookup for unit info
    unit_lookup = {}
    for u in unit_list:
        uid = u.get("unit_id", u.get("id", ""))
        unit_lookup[uid] = u

    # Build timetable: rows are units, columns are waypoints
    timetable_entries = []
    h_hour = units_data.get("h_hour", "2024-03-15T06:00") if isinstance(units_data, dict) else "2024-03-15T06:00"

    for mt in movement_times:
        unit_id = mt.get("unit_id", "unknown")
        route_id = mt.get("route_id", "unknown")
        unit_info = unit_lookup.get(unit_id, {})
        unit_name = mt.get("unit_name", unit_info.get("name", unit_id))

        waypoint_arrivals = []

        # Start point
        segments = mt.get("segments", [])
        if segments:
            waypoint_arrivals.append({
                "waypoint": segments[0].get("from_waypoint", "SP"),
                "arrival_offset_hours": 0.0,
                "arrival_time_description": f"H+0.0h",
                "status": "出发点",
            })

            for seg in segments:
                wp_id = seg.get("to_waypoint", "")
                arrival = seg.get("cumulative_end_hours", 0)
                waypoint_arrivals.append({
                    "waypoint": wp_id,
                    "arrival_offset_hours": round(arrival, 2),
                    "arrival_time_description": f"H+{round(arrival, 1)}h",
                    "status": "经过点",
                })

            # Mark last as destination
            if waypoint_arrivals:
                waypoint_arrivals[-1]["status"] = "目的地"

        timetable_entries.append({
            "unit_id": unit_id,
            "unit_name": unit_name,
            "route_id": route_id,
            "echelon": unit_info.get("echelon", mt.get("echelon", "")),
            "total_time_hours": mt.get("total_time_hours", 0),
            "total_distance_km": mt.get("total_distance_km", 0),
            "waypoint_arrivals": waypoint_arrivals,
        })

    # Build matrix view: collect all unique waypoints
    all_waypoints = []
    seen_wp = set()
    for entry in timetable_entries:
        for wa in entry.get("waypoint_arrivals", []):
            wp = wa["waypoint"]
            if wp not in seen_wp:
                all_waypoints.append(wp)
                seen_wp.add(wp)

    matrix_rows = []
    for entry in timetable_entries:
        wp_map = {wa["waypoint"]: wa["arrival_offset_hours"] for wa in entry.get("waypoint_arrivals", [])}
        row = {
            "unit_id": entry["unit_id"],
            "unit_name": entry["unit_name"],
            "route_id": entry["route_id"],
        }
        for wp in all_waypoints:
            row[wp] = f"H+{wp_map[wp]}h" if wp in wp_map else "-"
        matrix_rows.append(row)

    return {
        "timetable": timetable_entries,
        "matrix": {
            "columns": ["unit_id", "unit_name", "route_id"] + all_waypoints,
            "rows": matrix_rows,
        },
        "h_hour": h_hour,
        "total_units": len(timetable_entries),
        "total_waypoints": len(all_waypoints),
    }

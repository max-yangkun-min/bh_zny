import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.engines.diff import detect_spacetime_conflicts
from _common.engines.geo import make_polygon, make_feature_collection
import math
from _common.engines.ballistics import compute_pk, compute_ammo_required

# --- from 2-3-3-fire-coordination ---
def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute distance in km between two lat/lon points using haversine formula."""
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) *
         math.sin(dlon / 2) ** 2)
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


@tool
async def build_sync_matrix(forces: str, actions: str, timeline: str) -> dict:
    """构建各力量行动同步矩阵，明确各力量在各时间节点的行动内容和协同关系。

    Args:
        forces: 力量列表 JSON，结构: [{\"force_id\": \"...\", \"name\": \"...\"}] 或 {\"forces\": [...]}.
        actions: 行动列表 JSON，结构: [{\"action_id\": \"...\", \"force_id\": \"...\", \"description\": \"...\", \"type\": \"...\", \"phase_id\": \"...\", \"start_time\": \"...\", \"end_time\": \"...\", \"area\": \"...\"}] 或 {\"actions\": [...]}.
        timeline: 阶段时间线 JSON，结构: [{\"phase_id\": \"...\", \"name\": \"...\", \"start_time\": \"...\", \"end_time\": \"...\"}] 或 {\"phases\": [...]}.
    """
    forces_data = json.loads(forces) if isinstance(forces, str) else forces
    actions_data = json.loads(actions) if isinstance(actions, str) else actions
    timeline_data = json.loads(timeline) if isinstance(timeline, str) else timeline

    force_list = forces_data if isinstance(forces_data, list) else forces_data.get("forces", [])
    action_list = actions_data if isinstance(actions_data, list) else actions_data.get("actions", [])
    phases = timeline_data if isinstance(timeline_data, list) else timeline_data.get("phases", [])

    # Build action lookup by force_id
    action_by_force = {}
    for action in action_list:
        fid = action.get("force_id") or action.get("unit_id", "")
        if fid not in action_by_force:
            action_by_force[fid] = []
        action_by_force[fid].append(action)

    # Build the synchronization matrix: rows = forces, columns = phases
    matrix_rows = []
    for force in force_list:
        force_id = force.get("force_id") or force.get("unit_id") or force.get("id", "")
        force_name = force.get("name", force_id)

        row = {
            "force_id": force_id,
            "force_name": force_name,
            "phase_actions": [],
        }

        force_actions = action_by_force.get(force_id, [])

        for phase in phases:
            phase_id = phase.get("phase_id") or phase.get("id", "")
            phase_name = phase.get("name", phase_id)
            phase_start = phase.get("start_time", "")
            phase_end = phase.get("end_time", "")

            # Find actions that belong to this force and fall within this phase
            matched_actions = []
            for act in force_actions:
                act_phase = act.get("phase_id") or act.get("phase", "")
                act_start = act.get("start_time", "")
                act_end = act.get("end_time", "")

                # Match by explicit phase_id or by time overlap
                if act_phase == phase_id:
                    matched_actions.append(act)
                elif phase_start and phase_end and act_start and act_end:
                    if act_start <= phase_end and act_end >= phase_start:
                        matched_actions.append(act)

            cell = {
                "phase_id": phase_id,
                "phase_name": phase_name,
                "start_time": phase_start,
                "end_time": phase_end,
                "actions": [
                    {
                        "action_id": a.get("action_id") or a.get("id", ""),
                        "description": a.get("description") or a.get("name", ""),
                        "type": a.get("type", ""),
                        "start_time": a.get("start_time", phase_start),
                        "end_time": a.get("end_time", phase_end),
                        "area": a.get("area", ""),
                    }
                    for a in matched_actions
                ],
                "status": "assigned" if matched_actions else "idle",
            }
            row["phase_actions"].append(cell)

        matrix_rows.append(row)

    # Build coordination links (forces acting in the same phase and area)
    coordination_links = []
    for phase in phases:
        phase_id = phase.get("phase_id") or phase.get("id", "")
        # Gather all forces active in this phase
        active_in_phase = []
        for row in matrix_rows:
            for pa in row["phase_actions"]:
                if pa["phase_id"] == phase_id and pa["status"] == "assigned":
                    active_in_phase.append({
                        "force_id": row["force_id"],
                        "force_name": row["force_name"],
                        "actions": pa["actions"],
                    })
        # If multiple forces active in same phase, create coordination link
        if len(active_in_phase) > 1:
            coordination_links.append({
                "phase_id": phase_id,
                "coordinating_forces": [f["force_id"] for f in active_in_phase],
                "description": f"阶段 {phase_id}: {len(active_in_phase)} 个力量需协同行动",
            })

    return {
        "matrix": matrix_rows,
        "phases": [
            {
                "phase_id": p.get("phase_id") or p.get("id", ""),
                "name": p.get("name", ""),
                "start_time": p.get("start_time", ""),
                "end_time": p.get("end_time", ""),
            }
            for p in phases
        ],
        "forces_count": len(force_list),
        "phases_count": len(phases),
        "coordination_links": coordination_links,
    }


@tool
async def detect_timing_conflicts(sync_matrix: str) -> dict:
    """检测同步矩阵中的时间冲突，发现行动重叠、间隙或时序不合理之处。

    Args:
        sync_matrix: 同步矩阵 JSON (build_sync_matrix 的输出)，结构: {\"matrix\": [{\"force_id\": \"...\", \"phase_actions\": [{\"phase_id\": \"...\", \"actions\": [...], \"status\": \"assigned|idle\"}]}]}.
    """
    matrix_data = json.loads(sync_matrix) if isinstance(sync_matrix, str) else sync_matrix

    matrix_rows = matrix_data.get("matrix", [])

    # Collect all actions with their time and area info for spacetime conflict detection
    all_actions = []
    for row in matrix_rows:
        force_id = row.get("force_id", "")
        force_name = row.get("force_name", "")
        for pa in row.get("phase_actions", []):
            for action in pa.get("actions", []):
                all_actions.append({
                    "unit_id": force_id,
                    "name": f"{force_name}: {action.get('description', '')}",
                    "start_time": action.get("start_time", ""),
                    "end_time": action.get("end_time", ""),
                    "area": action.get("area", ""),
                    "action_id": action.get("action_id", ""),
                })

    # Use the diff engine for spacetime conflict detection
    spacetime_conflicts = detect_spacetime_conflicts(all_actions)

    # Additional: detect gaps between phases for each force
    gaps = []
    for row in matrix_rows:
        force_id = row.get("force_id", "")
        force_name = row.get("force_name", "")
        phase_actions = row.get("phase_actions", [])

        # Check for consecutive idle phases (potential gaps)
        consecutive_idle = 0
        for pa in phase_actions:
            if pa.get("status") == "idle":
                consecutive_idle += 1
                if consecutive_idle >= 2:
                    gaps.append({
                        "type": "action_gap",
                        "force_id": force_id,
                        "force_name": force_name,
                        "phase_id": pa.get("phase_id", ""),
                        "severity": "low",
                        "description": f"{force_name} 在阶段 {pa.get('phase_id', '')} 连续空闲，可能存在行动间隙",
                    })
            else:
                consecutive_idle = 0

    # Check for same-force overlapping actions within a phase
    internal_overlaps = []
    for row in matrix_rows:
        force_id = row.get("force_id", "")
        force_name = row.get("force_name", "")
        for pa in row.get("phase_actions", []):
            actions = pa.get("actions", [])
            for i in range(len(actions)):
                for j in range(i + 1, len(actions)):
                    a1 = actions[i]
                    a2 = actions[j]
                    s1, e1 = a1.get("start_time", ""), a1.get("end_time", "")
                    s2, e2 = a2.get("start_time", ""), a2.get("end_time", "")
                    if s1 and e1 and s2 and e2 and s1 <= e2 and s2 <= e1:
                        internal_overlaps.append({
                            "type": "internal_overlap",
                            "force_id": force_id,
                            "force_name": force_name,
                            "action_1": a1.get("action_id", ""),
                            "action_2": a2.get("action_id", ""),
                            "severity": "medium",
                            "description": (
                                f"{force_name} 在同一阶段内有重叠行动: "
                                f"{a1.get('description', '')} 与 {a2.get('description', '')}"
                            ),
                        })

    all_conflicts = spacetime_conflicts + gaps + internal_overlaps

    return {
        "conflicts": all_conflicts,
        "conflict_count": len(all_conflicts),
        "spacetime_conflicts": len(spacetime_conflicts),
        "gap_warnings": len(gaps),
        "internal_overlaps": len(internal_overlaps),
        "has_critical": any(
            c.get("severity") == "high" or c.get("type") == "spacetime"
            for c in all_conflicts
        ),
        "summary": (
            f"检测到 {len(all_conflicts)} 个问题: "
            f"{len(spacetime_conflicts)} 个时空冲突, "
            f"{len(gaps)} 个行动间隙, "
            f"{len(internal_overlaps)} 个内部重叠。"
        ),
    }


@tool
async def define_area_boundaries(forces: str, areas: str) -> dict:
    """划分各力量作战区域和边界，明确各部队责任区和分界线坐标。

    Args:
        forces: 力量列表 JSON，结构: [{\"force_id\": \"...\", \"name\": \"...\", \"type\": \"...\", \"area_id\": \"...\"}] 或 {\"forces\": [...]}.
        areas: 作战区域列表 JSON，结构: [{\"area_id\": \"...\", \"name\": \"...\", \"zone_type\": \"AO|...\", \"coordinates\": [[lon, lat], ...], \"adjacent_forces\": [...]}] 或 {\"areas\": [...]}.
    """
    forces_data = json.loads(forces) if isinstance(forces, str) else forces
    areas_data = json.loads(areas) if isinstance(areas, str) else areas

    force_list = forces_data if isinstance(forces_data, list) else forces_data.get("forces", [])
    area_list = areas_data if isinstance(areas_data, list) else areas_data.get("areas", [])

    # Build area lookup
    area_lookup = {}
    for area in area_list:
        aid = area.get("area_id") or area.get("id", "")
        area_lookup[aid] = area

    assignments = []
    boundary_features = []
    unassigned_forces = []
    unassigned_areas = list(area_lookup.keys())

    for force in force_list:
        force_id = force.get("force_id") or force.get("unit_id") or force.get("id", "")
        force_name = force.get("name", force_id)
        force_type = force.get("type", "")

        # Check if force has a pre-assigned area
        assigned_area_id = force.get("area_id") or force.get("assigned_area", "")
        assigned_area = None

        if assigned_area_id and assigned_area_id in area_lookup:
            assigned_area = area_lookup[assigned_area_id]
            if assigned_area_id in unassigned_areas:
                unassigned_areas.remove(assigned_area_id)
        elif unassigned_areas:
            # Auto-assign: pick the first unassigned area
            assigned_area_id = unassigned_areas.pop(0)
            assigned_area = area_lookup[assigned_area_id]

        if assigned_area is None:
            unassigned_forces.append({
                "force_id": force_id,
                "force_name": force_name,
                "reason": "无可用区域分配",
            })
            continue

        # Extract boundary coordinates
        coords = assigned_area.get("coordinates", assigned_area.get("boundary", []))
        zone_type = assigned_area.get("zone_type", assigned_area.get("type", "AO"))
        area_name = assigned_area.get("name", assigned_area_id)

        # Build boundary definition
        boundary_def = {
            "force_id": force_id,
            "force_name": force_name,
            "area_id": assigned_area_id,
            "area_name": area_name,
            "zone_type": zone_type,
            "coordinates": coords,
            "constraints": assigned_area.get("constraints", []),
            "adjacent_forces": assigned_area.get("adjacent_forces", []),
        }

        # Compute rough area size if coordinates are given as polygon
        if coords and len(coords) >= 3:
            # Compute approximate bounding box
            lats = [c[1] if isinstance(c, list) and len(c) >= 2 else c.get("lat", 0) for c in coords]
            lons = [c[0] if isinstance(c, list) and len(c) >= 2 else c.get("lon", 0) for c in coords]
            boundary_def["bounding_box"] = {
                "min_lat": min(lats),
                "max_lat": max(lats),
                "min_lon": min(lons),
                "max_lon": max(lons),
            }

            # Build GeoJSON polygon feature
            if isinstance(coords[0], list):
                geo_coords = coords
            else:
                geo_coords = [[c.get("lon", 0), c.get("lat", 0)] for c in coords]

            feature = make_polygon(geo_coords, {
                "force_id": force_id,
                "force_name": force_name,
                "area_id": assigned_area_id,
                "zone_type": zone_type,
            })
            boundary_features.append(feature)

        assignments.append(boundary_def)

    # Build boundary lines between adjacent areas
    boundary_lines = []
    for i in range(len(assignments)):
        for j in range(i + 1, len(assignments)):
            a1 = assignments[i]
            a2 = assignments[j]
            # Check adjacency by looking at bounding box overlap or explicit adjacency
            adj1 = a1.get("adjacent_forces", [])
            adj2 = a2.get("adjacent_forces", [])
            if a2["force_id"] in adj1 or a1["force_id"] in adj2:
                boundary_lines.append({
                    "between": [a1["force_id"], a2["force_id"]],
                    "between_names": [a1["force_name"], a2["force_name"]],
                    "type": "分界线",
                    "description": f"{a1['force_name']} 与 {a2['force_name']} 之间的分界线",
                })

    geojson = make_feature_collection(boundary_features, {
        "type": "area_boundaries",
        "total_areas": len(assignments),
    })

    return {
        "assignments": assignments,
        "boundary_lines": boundary_lines,
        "unassigned_forces": unassigned_forces,
        "unassigned_areas": unassigned_areas,
        "total_assigned": len(assignments),
        "geojson": geojson,
        "summary": (
            f"共分配 {len(assignments)} 个作战区域，"
            f"建立 {len(boundary_lines)} 条分界线，"
            f"{len(unassigned_forces)} 个力量未分配区域。"
        ),
    }


@tool
async def assign_fire_targets(fire_units: str, targets: str) -> dict:
    """为各火力单元分配目标，明确打击优先级和射击时序安排。

    Args:
        fire_units: 火力单元列表 JSON，结构: [{\"unit_id\": \"...\", \"name\": \"...\", \"position\": {\"lat\": 0, \"lon\": 0}, \"max_range_km\": 50, \"pk_single\": 0.3, \"capable_target_types\": [...], \"max_concurrent_targets\": 3}] 或 {\"units\": [...]}/{\"fire_units\": [...]}.
        targets: 目标列表 JSON，结构: [{\"target_id\": \"...\", \"name\": \"...\", \"position\": {\"lat\": 0, \"lon\": 0}, \"type\": \"...\", \"priority\": 1, \"desired_pk\": 0.8}] 或 {\"targets\": [...]}.
    """
    units_data = json.loads(fire_units) if isinstance(fire_units, str) else fire_units
    targets_data = json.loads(targets) if isinstance(targets, str) else targets

    unit_list = units_data if isinstance(units_data, list) else units_data.get("units", units_data.get("fire_units", []))
    target_list = targets_data if isinstance(targets_data, list) else targets_data.get("targets", [])

    assignments = []
    unassigned_targets = []

    # Sort targets by priority (higher priority = should be assigned first)
    sorted_targets = sorted(
        target_list,
        key=lambda t: t.get("priority", 5),
        reverse=True,
    )

    # Track unit workload (number of targets assigned)
    unit_workload = {
        (u.get("unit_id") or u.get("id", f"unit_{i}")): 0
        for i, u in enumerate(unit_list)
    }

    for target in sorted_targets:
        target_id = target.get("target_id") or target.get("id", "unknown")
        target_name = target.get("name", target_id)
        target_pos = target.get("position", {})
        target_lat = target_pos.get("lat", 0)
        target_lon = target_pos.get("lon", 0)
        target_type = target.get("type", "")
        priority = target.get("priority", 5)

        best_unit = None
        best_score = -1
        best_distance = float("inf")

        for unit in unit_list:
            uid = unit.get("unit_id") or unit.get("id", "")
            unit_pos = unit.get("position", {})
            unit_lat = unit_pos.get("lat", 0)
            unit_lon = unit_pos.get("lon", 0)
            max_range = unit.get("max_range_km", unit.get("range", 50))
            min_range = unit.get("min_range_km", unit.get("min_range", 0))
            capable_types = unit.get("capable_target_types", unit.get("target_types", []))
            max_concurrent = unit.get("max_concurrent_targets", 3)

            # Compute distance to target
            distance = _haversine_km(unit_lat, unit_lon, target_lat, target_lon)

            # Check range capability
            if distance > max_range or distance < min_range:
                continue

            # Check target type capability (if specified)
            if capable_types and target_type and target_type not in capable_types:
                continue

            # Check workload capacity
            if unit_workload.get(uid, 0) >= max_concurrent:
                continue

            # Score: prefer closer units with less workload
            range_score = 1.0 - (distance / max_range) if max_range > 0 else 0
            workload_score = 1.0 - (unit_workload.get(uid, 0) / max_concurrent) if max_concurrent > 0 else 0
            score = range_score * 0.6 + workload_score * 0.4

            if score > best_score:
                best_score = score
                best_unit = unit
                best_distance = distance

        if best_unit is not None:
            uid = best_unit.get("unit_id") or best_unit.get("id", "")
            unit_workload[uid] = unit_workload.get(uid, 0) + 1
            pk_single = best_unit.get("pk_single", 0.3)
            desired_pk = target.get("desired_pk", 0.8)
            rounds_needed = compute_ammo_required(desired_pk, pk_single)

            assignments.append({
                "target_id": target_id,
                "target_name": target_name,
                "target_type": target_type,
                "priority": priority,
                "assigned_unit_id": uid,
                "assigned_unit_name": best_unit.get("name", uid),
                "distance_km": round(best_distance, 2),
                "pk_single": pk_single,
                "desired_pk": desired_pk,
                "rounds_required": rounds_needed,
                "achieved_pk": compute_pk(pk_single, rounds_needed),
                "assignment_score": round(best_score, 3),
            })
        else:
            unassigned_targets.append({
                "target_id": target_id,
                "target_name": target_name,
                "priority": priority,
                "reason": "无满足射程和能力要求的可用火力单元",
            })

    return {
        "assignments": assignments,
        "unassigned_targets": unassigned_targets,
        "total_targets": len(target_list),
        "assigned_count": len(assignments),
        "unassigned_count": len(unassigned_targets),
        "unit_workload": {uid: count for uid, count in unit_workload.items() if count > 0},
        "summary": (
            f"共 {len(target_list)} 个目标，成功分配 {len(assignments)} 个，"
            f"未分配 {len(unassigned_targets)} 个。"
        ),
    }


@tool
async def calculate_safe_distances(fire_plan: str, friendly_positions: str) -> dict:
    """根据火力计划和友军位置计算安全距离，设置安全约束防止误伤。

    Args:
        fire_plan: 火力计划 JSON，结构: {\"missions\": [{\"mission_id\": \"...\", \"target_position\": {\"lat\": 0, \"lon\": 0}, \"weapon_type\": \"artillery|mortar|rocket|...\", \"cep_m\": 50}]} 或 {\"fire_missions\": [...]}/{\"assignments\": [...]}.
        friendly_positions: 友军位置列表 JSON，结构: [{\"unit_id\": \"...\", \"name\": \"...\", \"position\": {\"lat\": 0, \"lon\": 0}}] 或 {\"positions\": [...]}/{\"units\": [...]}.
    """
    plan_data = json.loads(fire_plan) if isinstance(fire_plan, str) else fire_plan
    friendly_data = json.loads(friendly_positions) if isinstance(friendly_positions, str) else friendly_positions

    missions = plan_data.get("missions", plan_data.get("fire_missions", plan_data.get("assignments", [])))
    friendlies = friendly_data if isinstance(friendly_data, list) else friendly_data.get("positions", friendly_data.get("units", []))

    # Safe distance thresholds by weapon/ammo type (in meters)
    safe_distance_thresholds = {
        "artillery": 600,
        "howitzer": 600,
        "mortar": 400,
        "rocket": 1000,
        "mlrs": 1500,
        "bomb": 1000,
        "missile": 800,
        "default": 500,
    }

    results = []
    conflicts = []

    for mission in missions:
        mission_id = mission.get("mission_id") or mission.get("id", "unknown")
        target_pos = mission.get("target_position", mission.get("position", {}))
        target_lat = target_pos.get("lat", 0)
        target_lon = target_pos.get("lon", 0)
        weapon_type = mission.get("weapon_type", mission.get("type", "default")).lower()

        # Get safe distance threshold
        threshold_m = safe_distance_thresholds.get(weapon_type, safe_distance_thresholds["default"])
        threshold_km = threshold_m / 1000.0

        # Compute circular error probable (CEP) factor if available
        cep_m = mission.get("cep_m", mission.get("accuracy_m", 50))
        # Adjust threshold by CEP (larger CEP = larger safe distance)
        adjusted_threshold_m = threshold_m + cep_m * 2
        adjusted_threshold_km = adjusted_threshold_m / 1000.0

        nearest_friendly = None
        nearest_distance = float("inf")
        flagged_friendlies = []

        for friendly in friendlies:
            fid = friendly.get("unit_id") or friendly.get("id", "")
            fname = friendly.get("name", fid)
            fpos = friendly.get("position", {})
            flat = fpos.get("lat", friendly.get("lat", 0))
            flon = fpos.get("lon", friendly.get("lon", 0))

            distance_km = _haversine_km(target_lat, target_lon, flat, flon)
            distance_m = distance_km * 1000

            if distance_km < nearest_distance:
                nearest_distance = distance_km
                nearest_friendly = {
                    "unit_id": fid,
                    "name": fname,
                    "distance_m": round(distance_m, 1),
                }

            # Check if within danger zone
            if distance_m < adjusted_threshold_m:
                risk_level = "critical" if distance_m < threshold_m * 0.5 else "high" if distance_m < threshold_m else "warning"
                flagged_entry = {
                    "unit_id": fid,
                    "name": fname,
                    "distance_m": round(distance_m, 1),
                    "safe_distance_m": adjusted_threshold_m,
                    "risk_level": risk_level,
                }
                flagged_friendlies.append(flagged_entry)

                conflicts.append({
                    "mission_id": mission_id,
                    "friendly_unit_id": fid,
                    "friendly_name": fname,
                    "distance_m": round(distance_m, 1),
                    "safe_distance_m": adjusted_threshold_m,
                    "risk_level": risk_level,
                    "weapon_type": weapon_type,
                    "description": (
                        f"火力任务 {mission_id} 打击点距友军 {fname} 仅 {round(distance_m, 1)}m，"
                        f"小于安全距离 {adjusted_threshold_m}m"
                    ),
                })

        results.append({
            "mission_id": mission_id,
            "weapon_type": weapon_type,
            "base_safe_distance_m": threshold_m,
            "cep_m": cep_m,
            "adjusted_safe_distance_m": adjusted_threshold_m,
            "nearest_friendly": nearest_friendly,
            "flagged_friendlies": flagged_friendlies,
            "is_safe": len(flagged_friendlies) == 0,
        })

    critical_count = sum(1 for c in conflicts if c["risk_level"] == "critical")
    high_count = sum(1 for c in conflicts if c["risk_level"] == "high")

    return {
        "mission_results": results,
        "conflicts": conflicts,
        "total_missions": len(missions),
        "safe_missions": sum(1 for r in results if r["is_safe"]),
        "unsafe_missions": sum(1 for r in results if not r["is_safe"]),
        "critical_conflicts": critical_count,
        "high_risk_conflicts": high_count,
        "has_critical": critical_count > 0,
        "summary": (
            f"共 {len(missions)} 个火力任务，{sum(1 for r in results if r['is_safe'])} 个安全，"
            f"{sum(1 for r in results if not r['is_safe'])} 个存在安全距离冲突 "
            f"(其中 {critical_count} 个严重, {high_count} 个高风险)。"
        ),
    }

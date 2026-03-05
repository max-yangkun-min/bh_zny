import json
import sys
from pathlib import Path
from typing import Annotated

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import load_fixture
from _common.engines.ballistics import compute_ammo_required, compute_sortie_requirements, compute_pk


def _parse_json_arg(raw, fallback=None):
    """Safely parse a JSON string argument. Returns fallback when parsing fails."""
    if not isinstance(raw, str):
        return raw
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return fallback if fallback is not None else raw

# Target type to recommended ammo mapping
_TARGET_TYPE_AMMO_MAP = {
    "command": {"default_ammo": "PGM", "fallback_pk": 0.45},
    "air_defense": {"default_ammo": "ARM", "fallback_pk": 0.40},
    "missile": {"default_ammo": "PGM", "fallback_pk": 0.40},
    "artillery": {"default_ammo": "HE", "fallback_pk": 0.30},
    "armor": {"default_ammo": "HEAT", "fallback_pk": 0.25},
    "mechanized_infantry": {"default_ammo": "HE", "fallback_pk": 0.25},
    "motorized_infantry": {"default_ammo": "HE", "fallback_pk": 0.30},
    "electronic_warfare": {"default_ammo": "PGM", "fallback_pk": 0.35},
    "signal": {"default_ammo": "PGM", "fallback_pk": 0.35},
    "reconnaissance": {"default_ammo": "HE", "fallback_pk": 0.30},
    "logistics": {"default_ammo": "HE", "fallback_pk": 0.35},
    "engineer": {"default_ammo": "HE", "fallback_pk": 0.30},
    "medical": {"default_ammo": "HE", "fallback_pk": 0.25},
}


@tool
async def build_target_list(hvt: str, objectives: str) -> dict:
    """构建打击目标清单，包含目标编号、名称、类型、坐标等信息。根据高价值目标信息和作战目标生成结构化目标清单。

    Args:
        hvt: 高价值目标列表 JSON，结构: [{"target_id": "...", "name": "...", "type": "command|air_defense|missile|artillery|armor|...", "position": {"lat": 0, "lon": 0}, "strength": 100}] 或 {"targets": [...]}。
        objectives: 作战目标列表 JSON，结构: [{"name": "...", "description": "..."}] 或 {"objectives": [...]}。
    """
    hvt_data = _parse_json_arg(hvt, fallback=[{"name": hvt}])
    obj_data = _parse_json_arg(objectives, fallback=[objectives])

    # Load enemy ORBAT for enrichment
    try:
        enemy_orbat = load_fixture("enemy_orbat")
        enemy_records = enemy_orbat.get("records", []) if isinstance(enemy_orbat, dict) else enemy_orbat
    except Exception:
        enemy_records = []

    enemy_lookup = {r.get("unit_id", ""): r for r in enemy_records}

    # Normalize hvt_data to a list
    hvt_list = hvt_data if isinstance(hvt_data, list) else hvt_data.get("targets", hvt_data.get("hvt", []))
    obj_list = obj_data if isinstance(obj_data, list) else obj_data.get("objectives", [])

    # Build objective keywords for priority scoring
    obj_keywords = set()
    for obj in obj_list:
        name = obj if isinstance(obj, str) else obj.get("name", obj.get("description", ""))
        for word in str(name).lower().split():
            obj_keywords.add(word)

    # Priority mapping by target type
    type_priority = {
        "command": 1,
        "air_defense": 2,
        "missile": 2,
        "artillery": 3,
        "armor": 4,
        "logistics": 5,
        "signal": 5,
        "electronic_warfare": 3,
        "reconnaissance": 4,
        "mechanized_infantry": 5,
        "motorized_infantry": 6,
        "engineer": 7,
        "medical": 8,
    }

    # Engagement criteria by target type
    engagement_criteria = {
        "command": "优先使用精确制导武器打击，确保首轮摧毁",
        "air_defense": "使用防区外武器或电子压制后打击",
        "missile": "发现即打击，使用远程精确火力",
        "artillery": "使用反炮兵雷达定位后集中火力压制",
        "armor": "使用反坦克导弹或航空火力打击",
        "logistics": "使用远程火力切断补给线",
        "signal": "使用电子干扰配合火力打击",
        "electronic_warfare": "使用精确打击消除电子威胁",
        "reconnaissance": "使用防空火力或电子干扰",
    }

    target_list = []
    for idx, hvt_item in enumerate(hvt_list):
        target_id = hvt_item.get("target_id", hvt_item.get("unit_id", hvt_item.get("id", f"TGT-{idx + 1:03d}")))
        target_name = hvt_item.get("name", hvt_item.get("target_name", f"目标{idx + 1}"))
        target_type = hvt_item.get("type", hvt_item.get("target_type", "unknown"))
        position = hvt_item.get("position", hvt_item.get("location", {}))

        # Enrich from enemy ORBAT if possible
        enrichment = enemy_lookup.get(target_id, {})
        if not position and enrichment:
            position = enrichment.get("position", {})
        if target_type == "unknown" and enrichment:
            target_type = enrichment.get("type", "unknown")

        # Calculate priority
        base_priority = type_priority.get(target_type, 6)
        # Boost priority if target matches objective keywords
        name_lower = target_name.lower()
        keyword_match = any(kw in name_lower for kw in obj_keywords if len(kw) > 1)
        if keyword_match:
            base_priority = max(1, base_priority - 1)
        # Apply explicit priority if provided
        priority = hvt_item.get("priority", base_priority)

        criteria = hvt_item.get("engagement_criteria",
                                engagement_criteria.get(target_type, "根据态势选择合适打击方式"))

        strength = hvt_item.get("strength", enrichment.get("strength", 0))
        equipment_count = hvt_item.get("equipment_count", enrichment.get("equipment_count", 0))

        target_entry = {
            "target_id": target_id,
            "target_name": target_name,
            "target_type": target_type,
            "priority": priority,
            "position": position,
            "strength": strength,
            "equipment_count": equipment_count,
            "engagement_criteria": criteria,
            "status": hvt_item.get("status", enrichment.get("status", "active")),
            "notes": hvt_item.get("notes", ""),
        }
        target_list.append(target_entry)

    # Sort by priority (lower number = higher priority)
    target_list.sort(key=lambda t: t["priority"])

    # Assign sequence numbers
    for i, tgt in enumerate(target_list):
        tgt["sequence"] = i + 1

    return {
        "target_list": target_list,
        "total_targets": len(target_list),
        "priority_summary": {
            "critical": sum(1 for t in target_list if t["priority"] <= 2),
            "high": sum(1 for t in target_list if t["priority"] == 3),
            "medium": sum(1 for t in target_list if t["priority"] == 4),
            "low": sum(1 for t in target_list if t["priority"] >= 5),
        },
        "objectives_count": len(obj_list),
    }


@tool
async def calculate_strike_windows(targets: str, constraints: str) -> dict:
    """计算各目标最优打击时间窗口。根据目标特征、敌方活动规律和作战约束确定打击时间范围。

    Args:
        targets: 目标列表 JSON，结构: [{"target_id": "...", "target_name": "...", "target_type": "...", "priority": 1, "area": "..."}] 或 {"targets": [...]} 或 {"target_list": [...]}。
        constraints: 约束条件 JSON，结构: {"weather": {"min_visibility_km": 3, "max_wind_speed_ms": 15}, "h_hour": "2024-03-15T06:00", "time_horizon_hours": 48}。
    """
    targets_data = _parse_json_arg(targets, fallback=[])
    constraints_data = _parse_json_arg(constraints, fallback={})

    # Load weather conditions for environmental constraints
    try:
        weather_data = load_fixture("weather_conditions")
        weather_records = weather_data.get("records", []) if isinstance(weather_data, dict) else weather_data
    except Exception:
        weather_records = []

    target_list = targets_data if isinstance(targets_data, list) else targets_data.get("targets", targets_data.get("target_list", []))

    # Extract constraints
    weather_constraint = constraints_data.get("weather", {})
    min_visibility = weather_constraint.get("min_visibility_km", 3)
    max_wind = weather_constraint.get("max_wind_speed_ms", 15)
    h_hour = constraints_data.get("h_hour", "2024-03-15T06:00")
    time_horizon_hours = constraints_data.get("time_horizon_hours", 48)

    # Build weather feasibility windows
    feasible_weather_windows = []
    for wr in weather_records:
        vis = wr.get("visibility_km", 10)
        wind = wr.get("wind_speed_ms", 0)
        obs_factor = wr.get("observation_factor", 1.0)
        if vis >= min_visibility and wind <= max_wind and obs_factor >= 0.4:
            feasible_weather_windows.append({
                "time": wr.get("time", ""),
                "area": wr.get("area", ""),
                "visibility_km": vis,
                "observation_factor": obs_factor,
                "movement_factor": wr.get("movement_factor", 1.0),
            })

    windows = []
    for idx, target in enumerate(target_list):
        target_id = target.get("target_id", target.get("id", f"TGT-{idx + 1:03d}"))
        target_name = target.get("target_name", target.get("name", f"目标{idx + 1}"))
        target_type = target.get("target_type", target.get("type", "unknown"))
        priority = target.get("priority", 5)

        # Determine best strike window based on target type
        if target_type in ("air_defense", "missile", "command"):
            # High-priority: strike as early as possible
            optimal_phase = "H-hour或之前"
            window_start = h_hour
            window_duration_hours = 2
        elif target_type in ("artillery", "electronic_warfare"):
            # Strike during preparation phase
            optimal_phase = "火力准备阶段"
            window_start = h_hour
            window_duration_hours = 4
        elif target_type in ("armor", "mechanized_infantry"):
            # Strike when enemy is moving
            optimal_phase = "敌军机动阶段"
            window_start = h_hour
            window_duration_hours = 6
        else:
            optimal_phase = "主攻阶段"
            window_start = h_hour
            window_duration_hours = 8

        # Filter feasible weather for this target's area
        target_area = target.get("area", "")
        if target_area:
            area_weather = [w for w in feasible_weather_windows if target_area in w.get("area", "")]
        else:
            area_weather = feasible_weather_windows

        # Compute window quality score
        avg_obs = sum(w.get("observation_factor", 0.5) for w in area_weather) / max(len(area_weather), 1)
        quality_score = round(min(1.0, avg_obs * (1.0 / max(priority, 1)) * 2), 2)

        window_entry = {
            "target_id": target_id,
            "target_name": target_name,
            "target_type": target_type,
            "priority": priority,
            "optimal_phase": optimal_phase,
            "window_start": window_start,
            "window_duration_hours": window_duration_hours,
            "feasible_weather_slots": len(area_weather),
            "quality_score": quality_score,
            "constraints_applied": {
                "min_visibility_km": min_visibility,
                "max_wind_speed_ms": max_wind,
                "weather_feasible": len(area_weather) > 0,
            },
            "recommendation": f"建议在{optimal_phase}对{target_name}实施打击",
        }
        windows.append(window_entry)

    # Sort by priority then quality score
    windows.sort(key=lambda w: (w["priority"], -w["quality_score"]))

    return {
        "strike_windows": windows,
        "total_targets": len(windows),
        "feasible_weather_windows_count": len(feasible_weather_windows),
        "h_hour": h_hour,
        "time_horizon_hours": time_horizon_hours,
    }


@tool
async def build_strike_sequence(windows: str, dependencies: str) -> dict:
    """构建打击时序和先后约束关系。根据时间窗口和目标间依赖关系生成打击顺序。

    Args:
        windows: 打击时间窗口列表 JSON，结构: [{"target_id": "...", "target_name": "...", "target_type": "...", "priority": 1, "optimal_phase": "...", "window_duration_hours": 2}] 或 {"strike_windows": [...]}。
        dependencies: 依赖关系列表 JSON，结构: [{"before": "target_id_A", "after": "target_id_B", "reason": "..."}] 或 {"dependencies": [...]}。
    """
    windows_data = _parse_json_arg(windows, fallback=[])
    deps_data = _parse_json_arg(dependencies, fallback=[])

    window_list = windows_data if isinstance(windows_data, list) else windows_data.get("strike_windows", windows_data.get("windows", []))
    dep_list = deps_data if isinstance(deps_data, list) else deps_data.get("dependencies", [])

    # Build dependency graph
    # Each dependency: {"before": target_id, "after": target_id, "reason": "..."}
    must_precede = {}  # target_id -> set of targets that must come after
    must_follow = {}   # target_id -> set of targets that must come before
    for dep in dep_list:
        before = dep.get("before", dep.get("prerequisite", ""))
        after = dep.get("after", dep.get("dependent", ""))
        if before and after:
            must_precede.setdefault(before, set()).add(after)
            must_follow.setdefault(after, set()).add(before)

    # Build a lookup for windows
    window_lookup = {}
    for w in window_list:
        tid = w.get("target_id", w.get("id", ""))
        window_lookup[tid] = w

    # Topological sort with priority as tiebreaker
    # Kahn's algorithm
    in_degree = {w.get("target_id", w.get("id", "")): 0 for w in window_list}
    for tid, predecessors in must_follow.items():
        if tid in in_degree:
            in_degree[tid] = len([p for p in predecessors if p in in_degree])

    # Initialize queue with zero in-degree, sorted by priority
    import heapq
    queue = []
    for tid, deg in in_degree.items():
        if deg == 0:
            w = window_lookup.get(tid, {})
            priority = w.get("priority", 99)
            heapq.heappush(queue, (priority, tid))

    sequence = []
    phase_counter = 0
    cumulative_time_hours = 0

    while queue:
        priority, tid = heapq.heappop(queue)
        w = window_lookup.get(tid, {})
        phase_counter += 1

        duration = w.get("window_duration_hours", 2)
        entry = {
            "sequence": phase_counter,
            "target_id": tid,
            "target_name": w.get("target_name", w.get("name", tid)),
            "target_type": w.get("target_type", w.get("type", "")),
            "priority": priority,
            "start_offset_hours": round(cumulative_time_hours, 1),
            "duration_hours": duration,
            "end_offset_hours": round(cumulative_time_hours + duration, 1),
            "phase": w.get("optimal_phase", ""),
            "dependencies_met": list(must_follow.get(tid, set())),
        }
        sequence.append(entry)
        cumulative_time_hours += duration * 0.5  # Overlap strikes for efficiency

        # Reduce in-degree for successors
        for successor in must_precede.get(tid, set()):
            if successor in in_degree:
                in_degree[successor] -= 1
                if in_degree[successor] <= 0:
                    sw = window_lookup.get(successor, {})
                    heapq.heappush(queue, (sw.get("priority", 99), successor))

    # Check for unsequenced targets (cycles or missing)
    sequenced_ids = {s["target_id"] for s in sequence}
    unsequenced = [tid for tid in in_degree if tid not in sequenced_ids]

    return {
        "strike_sequence": sequence,
        "total_phases": len(sequence),
        "total_duration_hours": round(cumulative_time_hours, 1) if sequence else 0,
        "dependencies_count": len(dep_list),
        "unsequenced_targets": unsequenced,
        "warnings": [f"目标 {tid} 存在循环依赖或缺失前置条件" for tid in unsequenced],
    }


@tool
async def calculate_required_ammunition(target: str, desired_pk: Annotated[float, "期望毁伤概率，取值范围 (0, 1)"]) -> dict:
    """计算达到期望毁伤概率所需弹药量。根据目标类型、防护特征和期望毁伤概率计算各弹种所需数量。

    Args:
        target: 目标信息 JSON，结构示例: {"target_id": "TGT-001", "target_type": "command", "target_name": "...", "position": {"lat": 0, "lon": 0}}。target_type 可选: command/air_defense/missile/artillery/armor/mechanized_infantry/motorized_infantry/electronic_warfare/signal/reconnaissance/logistics/engineer/medical。可选字段: ammo_id（指定弹药型号）、pk_single（单发毁伤概率覆盖）。
        desired_pk: 期望毁伤概率，取值范围 (0, 1)，例如 0.8 表示 80% 毁伤概率。
    """
    target_data = _parse_json_arg(target, fallback={"name": target})

    # Load ammo catalog for pk_single values
    try:
        ammo_catalog = load_fixture("ammo_catalog")
        catalog_records = ammo_catalog.get("records", []) if isinstance(ammo_catalog, dict) else ammo_catalog
    except Exception:
        catalog_records = []

    # Build lookup by ammo_id and type
    catalog_by_id = {r.get("ammo_id", ""): r for r in catalog_records}
    catalog_by_type = {}
    for r in catalog_records:
        atype = r.get("type", "")
        if atype not in catalog_by_type or r.get("pk_single", 0) > catalog_by_type[atype].get("pk_single", 0):
            catalog_by_type[atype] = r

    target_type = target_data.get("target_type", target_data.get("type", "unknown"))
    target_id = target_data.get("target_id", target_data.get("id", "unknown"))
    target_name = target_data.get("target_name", target_data.get("name", target_id))

    # Determine pk_single
    # 1. Check if target specifies an ammo_id directly
    specified_ammo_id = target_data.get("ammo_id", "")
    if specified_ammo_id and specified_ammo_id in catalog_by_id:
        ammo_rec = catalog_by_id[specified_ammo_id]
        pk_single = ammo_rec.get("pk_single", 0.3)
        ammo_name = ammo_rec.get("name", specified_ammo_id)
        ammo_id = specified_ammo_id
    else:
        # 2. Look up by target type mapping
        type_info = _TARGET_TYPE_AMMO_MAP.get(target_type, {"default_ammo": "HE", "fallback_pk": 0.25})
        recommended_ammo_type = type_info["default_ammo"]
        fallback_pk = type_info["fallback_pk"]

        if recommended_ammo_type in catalog_by_type:
            ammo_rec = catalog_by_type[recommended_ammo_type]
            pk_single = ammo_rec.get("pk_single", fallback_pk)
            ammo_name = ammo_rec.get("name", recommended_ammo_type)
            ammo_id = ammo_rec.get("ammo_id", "")
        else:
            pk_single = fallback_pk
            ammo_name = recommended_ammo_type
            ammo_id = ""

    # Override pk_single if explicitly provided in target data
    pk_single = target_data.get("pk_single", pk_single)

    # Compute required rounds
    rounds_required = compute_ammo_required(desired_pk, pk_single)

    # Compute achieved pk with the required rounds
    achieved_pk = compute_pk(pk_single, rounds_required)

    return {
        "target_id": target_id,
        "target_name": target_name,
        "target_type": target_type,
        "ammo_id": ammo_id,
        "ammo_name": ammo_name,
        "pk_single": pk_single,
        "desired_pk": desired_pk,
        "achieved_pk": achieved_pk,
        "rounds_required": rounds_required,
        "calculation": {
            "formula": "n = log(1 - Pk_desired) / log(1 - pk_single)",
            "pk_single": pk_single,
            "desired_pk": desired_pk,
            "result_rounds": rounds_required,
        },
    }


@tool
async def calculate_sortie_requirements(targets: str, ammo_plan: str) -> dict:
    """计算所需出动架次和射击诸元。根据目标群分布和弹药计划确定平台出动架次及射击参数。

    Args:
        targets: 目标列表 JSON，结构: [{"target_id": "...", "target_name": "...", "required_rounds": 4}] 或 {"targets": [...]}。
        ammo_plan: 弹药计划 JSON，结构: {"ammo_per_sortie": 4, "platform_type": "artillery"}。
    """
    targets_data = _parse_json_arg(targets, fallback=[])
    ammo_data = _parse_json_arg(ammo_plan, fallback={})

    target_list = targets_data if isinstance(targets_data, list) else targets_data.get("targets", targets_data.get("target_list", []))
    ammo_per_sortie = ammo_data.get("ammo_per_sortie", ammo_data.get("rounds_per_sortie", 4))
    platform_type = ammo_data.get("platform_type", "artillery")

    # Ensure each target has required_rounds
    enriched_targets = []
    for t in target_list:
        entry = dict(t)
        if "required_rounds" not in entry:
            entry["required_rounds"] = entry.get("rounds_required", entry.get("rounds", 4))
        enriched_targets.append(entry)

    # Call engine
    result = compute_sortie_requirements(enriched_targets, ammo_per_sortie)

    # Enrich with per-target breakdown
    target_breakdown = []
    for t in enriched_targets:
        tid = t.get("target_id", t.get("id", "unknown"))
        rounds = t.get("required_rounds", 1)
        import math
        sorties_for_target = math.ceil(rounds / ammo_per_sortie)
        target_breakdown.append({
            "target_id": tid,
            "target_name": t.get("target_name", t.get("name", tid)),
            "required_rounds": rounds,
            "sorties_needed": sorties_for_target,
        })

    result["platform_type"] = platform_type
    result["target_breakdown"] = target_breakdown
    result["ammo_per_sortie"] = ammo_per_sortie

    return result

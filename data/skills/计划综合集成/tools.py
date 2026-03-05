import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.engines.diff import detect_spacetime_conflicts as engine_detect_conflicts
from datetime import datetime
from _common.data.loader import load_fixture
from _common.engines.geo import (
    make_point,
    make_polygon,
    make_linestring,
    make_feature_collection,
    units_to_geojson,
)


@tool
async def detect_spacetime_conflicts(all_plans: str) -> dict:
    """检测所有计划间的时空冲突。分析各力量行动计划在时间和空间维度上的重叠和矛盾。

    Args:
        all_plans: 所有计划列表 JSON，结构: [{\"unit_id\": \"...\", \"start_time\": \"...\", \"end_time\": \"...\", \"area\": \"...\", ...}] 或 {\"plans\": [...]}/{\"all_plans\": [...]}.
    """
    plans_data = json.loads(all_plans) if isinstance(all_plans, str) else all_plans

    plan_list = plans_data if isinstance(plans_data, list) else plans_data.get("plans", plans_data.get("all_plans", []))

    # Call the diff engine's conflict detection
    conflicts = engine_detect_conflicts(plan_list)

    # Summarize by type
    type_counts = {}
    severity_counts = {}
    for c in conflicts:
        ctype = c.get("type", "unknown")
        severity = c.get("severity", "unknown")
        type_counts[ctype] = type_counts.get(ctype, 0) + 1
        severity_counts[severity] = severity_counts.get(severity, 0) + 1

    return {
        "conflicts": conflicts,
        "total_conflicts": len(conflicts),
        "plans_analyzed": len(plan_list),
        "by_type": type_counts,
        "by_severity": severity_counts,
        "has_critical_conflicts": severity_counts.get("high", 0) > 0,
    }


@tool
async def classify_conflicts(conflicts: str) -> dict:
    """对冲突进行分类。将检测到的冲突按类型分类，包括友军误伤风险、航路交叉、时间重叠、火力覆盖冲突等。

    Args:
        conflicts: 冲突列表 JSON (detect_spacetime_conflicts 的输出)，结构: [{\"type\": \"spacetime|time|space\", \"severity\": \"high|medium|low\", \"units_involved\": [...], \"description\": \"...\"}] 或 {\"conflicts\": [...]}.
    """
    conflicts_data = json.loads(conflicts) if isinstance(conflicts, str) else conflicts

    conflict_list = conflicts_data if isinstance(conflicts_data, list) else conflicts_data.get("conflicts", [])

    # Classification rules
    classified = {
        "fratricide_risk": [],      # friendly fire risk
        "airspace_conflict": [],     # route/airspace crossing
        "time_overlap": [],          # time-only conflicts
        "fire_zone_overlap": [],     # overlapping fire zones
        "boundary_violation": [],    # boundary violations
        "logistics_conflict": [],    # logistics route conflicts
        "other": [],
    }

    for conflict in conflict_list:
        ctype = conflict.get("type", "")
        description = conflict.get("description", "").lower()
        units = conflict.get("units_involved", [])
        severity = conflict.get("severity", "medium")

        # Classify based on type and description keywords
        classification = "other"
        sub_type = ""
        risk_level = severity

        if ctype == "spacetime":
            # Spacetime conflicts are the most dangerous - potential fratricide
            if any(kw in description for kw in ["火力", "打击", "射击", "炮兵"]):
                classification = "fire_zone_overlap"
                sub_type = "火力覆盖区域重叠"
                risk_level = "critical"
            else:
                classification = "fratricide_risk"
                sub_type = "友军误伤风险-时空重叠"
                risk_level = "critical"
        elif ctype == "time":
            if any(kw in description for kw in ["航空", "空中", "飞行", "航路"]):
                classification = "airspace_conflict"
                sub_type = "航路时间冲突"
                risk_level = "high"
            elif any(kw in description for kw in ["补给", "后勤", "运输"]):
                classification = "logistics_conflict"
                sub_type = "后勤保障时间冲突"
                risk_level = "medium"
            else:
                classification = "time_overlap"
                sub_type = "行动时间重叠"
                risk_level = "medium"
        elif ctype == "space":
            if any(kw in description for kw in ["界", "边界", "分界"]):
                classification = "boundary_violation"
                sub_type = "越界/分界线冲突"
                risk_level = "high"
            else:
                classification = "boundary_violation"
                sub_type = "空间区域重叠"
                risk_level = "medium"

        classified_entry = {
            **conflict,
            "classification": classification,
            "sub_type": sub_type,
            "risk_level": risk_level,
            "recommended_action": _get_recommendation(classification, risk_level),
        }

        classified[classification].append(classified_entry)

    # Build summary
    summary = {}
    all_classified = []
    for cat, items in classified.items():
        summary[cat] = len(items)
        all_classified.extend(items)

    # Sort by risk level
    risk_order = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    all_classified.sort(key=lambda c: risk_order.get(c.get("risk_level", "low"), 4))

    return {
        "classified_conflicts": all_classified,
        "total_classified": len(all_classified),
        "by_category": summary,
        "critical_count": sum(1 for c in all_classified if c.get("risk_level") == "critical"),
        "high_count": sum(1 for c in all_classified if c.get("risk_level") == "high"),
        "medium_count": sum(1 for c in all_classified if c.get("risk_level") == "medium"),
        "requires_immediate_resolution": [c for c in all_classified if c.get("risk_level") in ("critical", "high")],
    }


def _get_recommendation(classification, risk_level):
    """Get recommended action for a conflict classification."""
    recs = {
        "fratricide_risk": "立即调整行动时间或区域，设置协调措施，明确火力禁射线",
        "airspace_conflict": "协调空域使用时间，划设航路走廊，设置高度分层",
        "time_overlap": "调整行动时序，错开关键行动时间窗口",
        "fire_zone_overlap": "划定火力协调线，明确各单位射击扇区，设置禁射区",
        "boundary_violation": "重新划定行动区域分界线，设置协调点",
        "logistics_conflict": "调整补给路线或时间，设置交通管制点",
        "other": "进一步分析冲突细节并制定协调措施",
    }
    return recs.get(classification, recs["other"])


@tool
async def resolve_time_conflicts(conflicts: str, plans: str) -> dict:
    """通过调整时间窗口消解冲突。对时间维度的冲突提出时间窗口调整方案，确保各行动互不干扰。

    Args:
        conflicts: 冲突列表 JSON，结构: [{\"conflict_id\": \"...\", \"type\": \"...\", \"units_involved\": [...], \"severity\": \"...\"}] 或 {\"conflicts\": [...]}/{\"classified_conflicts\": [...]}.
        plans: 计划列表 JSON，结构: [{\"unit_id\": \"...\", \"priority\": 5, \"start_time\": \"...\", \"end_time\": \"...\"}] 或 {\"plans\": [...]}.
    """
    conflicts_data = json.loads(conflicts) if isinstance(conflicts, str) else conflicts
    plans_data = json.loads(plans) if isinstance(plans, str) else plans

    conflict_list = conflicts_data if isinstance(conflicts_data, list) else conflicts_data.get("conflicts", conflicts_data.get("classified_conflicts", []))
    plan_list = plans_data if isinstance(plans_data, list) else plans_data.get("plans", [])

    # Build plan lookup
    plan_lookup = {}
    for p in plan_list:
        pid = p.get("unit_id", p.get("plan_id", p.get("id", "")))
        plan_lookup[pid] = p

    # Filter time-related conflicts
    time_conflicts = [c for c in conflict_list if c.get("type") in ("time", "spacetime") or c.get("classification") in ("time_overlap", "fratricide_risk", "airspace_conflict")]

    resolutions = []
    adjustment_offset_hours = 0.5  # Base time shift increment

    for idx, conflict in enumerate(time_conflicts):
        conflict_id = conflict.get("conflict_id", f"conflict_{idx + 1}")
        units_involved = conflict.get("units_involved", [])
        time_window = conflict.get("time_window", "")
        severity = conflict.get("severity", conflict.get("risk_level", "medium"))

        if len(units_involved) < 2:
            resolutions.append({
                "conflict_id": conflict_id,
                "status": "skipped",
                "reason": "冲突单位不足2个",
            })
            continue

        # Determine which unit to adjust (lower priority unit moves)
        unit_a_id = units_involved[0]
        unit_b_id = units_involved[1]
        plan_a = plan_lookup.get(unit_a_id, {})
        plan_b = plan_lookup.get(unit_b_id, {})

        priority_a = plan_a.get("priority", 5)
        priority_b = plan_b.get("priority", 5)

        # The lower-priority unit (higher number) gets shifted
        if priority_a <= priority_b:
            keep_unit = unit_a_id
            shift_unit = unit_b_id
            shift_plan = plan_b
        else:
            keep_unit = unit_b_id
            shift_unit = unit_a_id
            shift_plan = plan_a

        # Calculate time shift based on severity
        if severity in ("critical", "high"):
            shift_hours = adjustment_offset_hours * 4
        elif severity == "medium":
            shift_hours = adjustment_offset_hours * 2
        else:
            shift_hours = adjustment_offset_hours

        original_start = shift_plan.get("start_time", "")
        original_end = shift_plan.get("end_time", "")

        # Parse and shift times if possible
        new_start = ""
        new_end = ""
        if original_start:
            try:
                from datetime import datetime, timedelta
                dt_start = datetime.fromisoformat(original_start)
                dt_new_start = dt_start + timedelta(hours=shift_hours)
                new_start = dt_new_start.isoformat()
                if original_end:
                    dt_end = datetime.fromisoformat(original_end)
                    duration = dt_end - dt_start
                    new_end = (dt_new_start + duration).isoformat()
            except (ValueError, TypeError):
                new_start = f"{original_start} + {shift_hours}h"
                new_end = f"{original_end} + {shift_hours}h" if original_end else ""

        resolution = {
            "conflict_id": conflict_id,
            "resolution_type": "time_shift",
            "status": "resolved",
            "description": f"将{shift_unit}的行动时间后移{shift_hours}小时，避免与{keep_unit}时间冲突",
            "kept_unit": keep_unit,
            "shifted_unit": shift_unit,
            "shift_hours": shift_hours,
            "original_time": {
                "start": original_start,
                "end": original_end,
            },
            "adjusted_time": {
                "start": new_start,
                "end": new_end,
            },
            "coordination_measures": [
                f"通知{shift_unit}调整行动时间",
                f"在时间交接点设置协调信号",
                f"确保{keep_unit}在{shift_unit}行动前完成关键任务",
            ],
            "severity": severity,
        }
        resolutions.append(resolution)

    return {
        "resolutions": resolutions,
        "total_time_conflicts": len(time_conflicts),
        "resolved_count": sum(1 for r in resolutions if r.get("status") == "resolved"),
        "skipped_count": sum(1 for r in resolutions if r.get("status") == "skipped"),
        "remaining_conflicts": [r for r in resolutions if r.get("status") != "resolved"],
    }


@tool
async def resolve_space_conflicts(conflicts: str, boundaries: str) -> dict:
    """通过调整空间分界消解冲突。对空间维度的冲突提出分界线、协调空域等调整方案。

    Args:
        conflicts: 冲突列表 JSON，结构同 resolve_time_conflicts 的 conflicts 参数.
        boundaries: 当前边界信息 JSON，结构: [{\"boundary_id\": \"...\", ...}] 或 {\"boundaries\": [...]}.
    """
    conflicts_data = json.loads(conflicts) if isinstance(conflicts, str) else conflicts
    boundaries_data = json.loads(boundaries) if isinstance(boundaries, str) else boundaries

    conflict_list = conflicts_data if isinstance(conflicts_data, list) else conflicts_data.get("conflicts", conflicts_data.get("classified_conflicts", []))
    boundary_list = boundaries_data if isinstance(boundaries_data, list) else boundaries_data.get("boundaries", [])

    # Build boundary lookup
    boundary_lookup = {}
    for b in boundary_list:
        bid = b.get("boundary_id", b.get("id", ""))
        boundary_lookup[bid] = b

    # Filter space-related conflicts
    space_conflicts = [c for c in conflict_list if c.get("type") in ("space", "spacetime") or c.get("classification") in ("boundary_violation", "fire_zone_overlap")]

    resolutions = []

    for idx, conflict in enumerate(space_conflicts):
        conflict_id = conflict.get("conflict_id", f"conflict_{idx + 1}")
        units_involved = conflict.get("units_involved", [])
        location = conflict.get("location", "")
        severity = conflict.get("severity", conflict.get("risk_level", "medium"))
        classification = conflict.get("classification", conflict.get("type", "space"))

        if len(units_involved) < 2:
            resolutions.append({
                "conflict_id": conflict_id,
                "status": "skipped",
                "reason": "冲突单位不足2个",
            })
            continue

        unit_a = units_involved[0]
        unit_b = units_involved[1]

        if classification == "fire_zone_overlap":
            # Resolve fire zone overlap with coordination lines
            resolution = {
                "conflict_id": conflict_id,
                "resolution_type": "fire_coordination",
                "status": "resolved",
                "description": f"在{location}区域设置火力协调线(FSCL)，分隔{unit_a}和{unit_b}的射击区域",
                "units_involved": units_involved,
                "measures": {
                    "fire_coordination_line": {
                        "name": f"FSCL-{idx + 1}",
                        "location": location,
                        "description": f"火力协调线，{unit_a}在线以南/西射击，{unit_b}在线以北/东射击",
                    },
                    "no_fire_area": {
                        "name": f"NFA-{idx + 1}",
                        "location": location,
                        "radius_km": 1.0,
                        "description": "缓冲区禁射区",
                    },
                    "coordination_points": [
                        f"CP-{idx + 1}-A: {unit_a}前沿协调点",
                        f"CP-{idx + 1}-B: {unit_b}前沿协调点",
                    ],
                },
                "severity": severity,
            }
        elif classification == "boundary_violation":
            resolution = {
                "conflict_id": conflict_id,
                "resolution_type": "boundary_adjustment",
                "status": "resolved",
                "description": f"调整{unit_a}和{unit_b}之间的分界线，避免区域重叠",
                "units_involved": units_involved,
                "measures": {
                    "new_boundary": {
                        "name": f"BDY-ADJ-{idx + 1}",
                        "location": location,
                        "description": f"重新划定分界线，以地形特征(道路/河流)为界",
                    },
                    "buffer_zone": {
                        "width_km": 0.5,
                        "description": "分界线两侧0.5km缓冲区，需协调方可进入",
                    },
                    "coordination_points": [
                        f"联络点-{idx + 1}: 分界线上设置联络点",
                    ],
                },
                "severity": severity,
            }
        else:
            # General space conflict
            resolution = {
                "conflict_id": conflict_id,
                "resolution_type": "area_assignment",
                "status": "resolved",
                "description": f"重新划分{unit_a}和{unit_b}的行动区域，消除空间重叠",
                "units_involved": units_involved,
                "measures": {
                    "area_adjustment": {
                        "unit_a_area": f"{unit_a}行动区域向西/南调整",
                        "unit_b_area": f"{unit_b}行动区域向东/北调整",
                    },
                    "coordination_requirement": "需通过师指挥所协调确认新的行动区域",
                },
                "severity": severity,
            }

        resolutions.append(resolution)

    return {
        "resolutions": resolutions,
        "total_space_conflicts": len(space_conflicts),
        "resolved_count": sum(1 for r in resolutions if r.get("status") == "resolved"),
        "skipped_count": sum(1 for r in resolutions if r.get("status") == "skipped"),
        "coordination_measures_summary": {
            "fire_coordination_lines": sum(1 for r in resolutions if r.get("resolution_type") == "fire_coordination"),
            "boundary_adjustments": sum(1 for r in resolutions if r.get("resolution_type") == "boundary_adjustment"),
            "area_reassignments": sum(1 for r in resolutions if r.get("resolution_type") == "area_assignment"),
        },
    }


@tool
async def build_final_sync_matrix(all_plans: str, resolved_conflicts: str) -> dict:
    """构建最终同步矩阵。将所有计划和冲突消解结果整合为统一的协同动作时间表。

    Args:
        all_plans: 所有计划列表 JSON，结构: [{\"unit_id\": \"...\", \"name\": \"...\", \"type\": \"...\", \"start_time\": \"...\", \"end_time\": \"...\", \"area\": \"...\"}] 或 {\"plans\": [...]}/{\"all_plans\": [...]}.
        resolved_conflicts: 消解结果 JSON (resolve_time_conflicts / resolve_space_conflicts 的输出)，结构: [{\"resolution_type\": \"time_shift|fire_coordination|...\", \"status\": \"resolved\", ...}] 或 {\"resolutions\": [...]}.
    """
    plans_data = json.loads(all_plans) if isinstance(all_plans, str) else all_plans
    conflicts_data = json.loads(resolved_conflicts) if isinstance(resolved_conflicts, str) else resolved_conflicts

    plan_list = plans_data if isinstance(plans_data, list) else plans_data.get("plans", plans_data.get("all_plans", []))
    resolutions = conflicts_data if isinstance(conflicts_data, list) else conflicts_data.get("resolutions", [])

    # Build a map of adjustments from conflict resolutions
    time_adjustments = {}
    space_adjustments = {}
    for res in resolutions:
        if res.get("status") != "resolved":
            continue
        res_type = res.get("resolution_type", "")
        if res_type == "time_shift":
            shifted_unit = res.get("shifted_unit", "")
            if shifted_unit:
                time_adjustments[shifted_unit] = {
                    "shift_hours": res.get("shift_hours", 0),
                    "adjusted_start": res.get("adjusted_time", {}).get("start", ""),
                    "adjusted_end": res.get("adjusted_time", {}).get("end", ""),
                    "reason": res.get("description", ""),
                }
        elif res_type in ("fire_coordination", "boundary_adjustment", "area_assignment"):
            for uid in res.get("units_involved", []):
                space_adjustments[uid] = {
                    "measures": res.get("measures", {}),
                    "reason": res.get("description", ""),
                }

    # Define sync matrix phases
    phases = [
        {"phase_id": "P0", "name": "战斗准备阶段", "offset_range": "H-12h ~ H-0h"},
        {"phase_id": "P1", "name": "火力准备阶段", "offset_range": "H+0h ~ H+2h"},
        {"phase_id": "P2", "name": "突击阶段", "offset_range": "H+2h ~ H+6h"},
        {"phase_id": "P3", "name": "纵深作战阶段", "offset_range": "H+6h ~ H+18h"},
        {"phase_id": "P4", "name": "巩固阶段", "offset_range": "H+18h ~ H+24h"},
    ]

    # Assign each plan to a functional category
    functional_categories = {
        "fire_support": ["artillery", "fire_control", "missile"],
        "maneuver": ["combined_arms", "armor", "mechanized_infantry", "motorized_infantry"],
        "air_operations": ["aviation", "air_defense", "uav"],
        "intelligence": ["reconnaissance", "electronic_warfare", "intelligence"],
        "logistics": ["logistics", "medical", "engineer"],
        "command": ["signal", "command", "military_police"],
    }

    def categorize_plan(plan):
        plan_type = plan.get("type", plan.get("unit_type", ""))
        for category, types in functional_categories.items():
            if plan_type in types:
                return category
        return "maneuver"

    # Build matrix rows
    matrix_rows = []
    for plan in plan_list:
        unit_id = plan.get("unit_id", plan.get("plan_id", plan.get("id", "")))
        unit_name = plan.get("name", plan.get("unit_name", unit_id))
        category = categorize_plan(plan)

        # Apply time adjustments if any
        adjustment = time_adjustments.get(unit_id, None)
        space_adj = space_adjustments.get(unit_id, None)

        start_time = plan.get("start_time", "")
        end_time = plan.get("end_time", "")

        if adjustment:
            start_time = adjustment.get("adjusted_start", start_time)
            end_time = adjustment.get("adjusted_end", end_time)

        # Determine which phases this plan spans
        phase_actions = {}
        for phase in phases:
            phase_id = phase["phase_id"]
            action = plan.get(f"action_{phase_id}", plan.get("action", ""))
            if not action:
                # Infer from category and phase
                action = _infer_action(category, phase_id)
            phase_actions[phase_id] = action

        row = {
            "unit_id": unit_id,
            "unit_name": unit_name,
            "category": category,
            "original_start_time": plan.get("start_time", ""),
            "adjusted_start_time": start_time,
            "original_end_time": plan.get("end_time", ""),
            "adjusted_end_time": end_time,
            "time_adjusted": adjustment is not None,
            "space_adjusted": space_adj is not None,
            "time_adjustment_detail": adjustment.get("reason", "") if adjustment else "",
            "space_adjustment_detail": space_adj.get("reason", "") if space_adj else "",
            "phase_actions": phase_actions,
            "area": plan.get("area", ""),
            "notes": plan.get("notes", ""),
        }
        matrix_rows.append(row)

    # Sort by category then unit_id
    category_order = {"fire_support": 0, "maneuver": 1, "air_operations": 2, "intelligence": 3, "command": 4, "logistics": 5}
    matrix_rows.sort(key=lambda r: (category_order.get(r["category"], 99), r["unit_id"]))

    # Build coordination measures summary
    coordination_measures = []
    for res in resolutions:
        if res.get("status") == "resolved":
            measures = res.get("measures", res.get("coordination_measures", []))
            if isinstance(measures, list):
                coordination_measures.extend(measures)
            elif isinstance(measures, dict):
                for key, val in measures.items():
                    coordination_measures.append(f"{key}: {json.dumps(val, ensure_ascii=False) if isinstance(val, dict) else val}")

    return {
        "sync_matrix": {
            "phases": phases,
            "rows": matrix_rows,
            "generated_at": datetime.now().isoformat(),
        },
        "total_plans": len(matrix_rows),
        "categories_summary": {cat: sum(1 for r in matrix_rows if r["category"] == cat) for cat in functional_categories},
        "adjustments_applied": {
            "time_adjustments": len(time_adjustments),
            "space_adjustments": len(space_adjustments),
        },
        "coordination_measures": coordination_measures,
        "resolutions_applied": len([r for r in resolutions if r.get("status") == "resolved"]),
    }


def _infer_action(category, phase_id):
    """Infer default action based on functional category and phase."""
    actions = {
        "fire_support": {
            "P0": "火力准备就位，完成射击诸元准备",
            "P1": "实施火力准备，压制敌防御阵地",
            "P2": "转为火力支援，伴随步兵突击",
            "P3": "纵深火力打击，阻断敌增援",
            "P4": "火力封锁，支援巩固防线",
        },
        "maneuver": {
            "P0": "完成战斗编组，进入出发阵地",
            "P1": "在出发阵地待命，准备突击",
            "P2": "发起突击，突破敌前沿",
            "P3": "向纵深推进，扩大战果",
            "P4": "占领并巩固预定目标",
        },
        "air_operations": {
            "P0": "完成飞行准备，空中预警就位",
            "P1": "实施空中打击，压制敌防空",
            "P2": "提供近距空中支援",
            "P3": "遮断敌纵深目标",
            "P4": "空中巡逻，维持制空权",
        },
        "intelligence": {
            "P0": "完成战场侦察，更新敌情",
            "P1": "实时战场监视，提供目标指示",
            "P2": "实施电子干扰，监视敌动向",
            "P3": "持续侦察，发现敌预备队",
            "P4": "评估战果，搜索残敌",
        },
        "logistics": {
            "P0": "完成物资前送，开设保障站点",
            "P1": "保障站点就位，准备伤员收容",
            "P2": "伤员后送，弹药前送",
            "P3": "持续补给，前移保障基地",
            "P4": "物资清点，恢复保障能力",
        },
        "command": {
            "P0": "开设指挥所，建立通信联络",
            "P1": "指挥火力准备，协调各部",
            "P2": "指挥突击行动，维持态势感知",
            "P3": "调整部署，协调纵深行动",
            "P4": "总结战况，调整下阶段计划",
        },
    }
    return actions.get(category, {}).get(phase_id, "按计划执行")


@tool
async def validate_sync_matrix(matrix: str) -> dict:
    """验证同步矩阵一致性。检查同步矩阵中各行动时间节点的逻辑一致性和可执行性。

    Args:
        matrix: 同步矩阵 JSON (build_final_sync_matrix 的输出)，结构: {\"sync_matrix\": {\"phases\": [...], \"rows\": [{\"unit_id\": \"...\", \"category\": \"...\", \"phase_actions\": {...}, ...}]}}.
    """
    matrix_data = json.loads(matrix) if isinstance(matrix, str) else matrix

    sync_matrix = matrix_data.get("sync_matrix", matrix_data)
    rows = sync_matrix.get("rows", [])
    phases = sync_matrix.get("phases", [])

    issues = []
    warnings = []

    # Validation 1: Check all rows have required fields
    for idx, row in enumerate(rows):
        unit_id = row.get("unit_id", "")
        if not unit_id:
            issues.append({
                "type": "missing_field",
                "severity": "error",
                "row": idx,
                "description": f"第{idx + 1}行缺少unit_id",
            })

        if not row.get("phase_actions"):
            issues.append({
                "type": "missing_actions",
                "severity": "error",
                "row": idx,
                "unit_id": unit_id,
                "description": f"{unit_id} 缺少阶段行动定义",
            })

        # Check for empty phase actions
        phase_actions = row.get("phase_actions", {})
        for phase in phases:
            pid = phase.get("phase_id", "")
            if pid and not phase_actions.get(pid, ""):
                warnings.append({
                    "type": "empty_phase_action",
                    "severity": "warning",
                    "unit_id": unit_id,
                    "phase": pid,
                    "description": f"{unit_id} 在{phase.get('name', pid)}阶段无行动定义",
                })

    # Validation 2: Check time consistency
    for row in rows:
        start = row.get("adjusted_start_time", row.get("original_start_time", ""))
        end = row.get("adjusted_end_time", row.get("original_end_time", ""))
        if start and end:
            try:
                dt_start = datetime.fromisoformat(start)
                dt_end = datetime.fromisoformat(end)
                if dt_end <= dt_start:
                    issues.append({
                        "type": "invalid_time_range",
                        "severity": "error",
                        "unit_id": row.get("unit_id", ""),
                        "description": f"结束时间 {end} 早于或等于开始时间 {start}",
                    })
            except (ValueError, TypeError):
                pass  # Non-ISO format, skip validation

    # Validation 3: Check category coverage
    required_categories = {"fire_support", "maneuver", "logistics"}
    present_categories = {row.get("category", "") for row in rows}
    missing_categories = required_categories - present_categories
    if missing_categories:
        for cat in missing_categories:
            warnings.append({
                "type": "missing_category",
                "severity": "warning",
                "description": f"同步矩阵缺少 {cat} 类别的计划",
            })

    # Validation 4: Check for units with time+space adjustments that may need re-validation
    double_adjusted = [row for row in rows if row.get("time_adjusted") and row.get("space_adjusted")]
    if double_adjusted:
        for row in double_adjusted:
            warnings.append({
                "type": "double_adjustment",
                "severity": "warning",
                "unit_id": row.get("unit_id", ""),
                "description": f"{row.get('unit_id', '')} 同时进行了时间和空间调整，建议重新验证冲突",
            })

    # Overall assessment
    error_count = sum(1 for i in issues if i.get("severity") == "error")
    warning_count = len(warnings)

    if error_count == 0 and warning_count == 0:
        overall_status = "valid"
        assessment = "同步矩阵通过全部一致性检查"
    elif error_count == 0:
        overall_status = "valid_with_warnings"
        assessment = f"同步矩阵基本有效，但有{warning_count}个警告需要关注"
    else:
        overall_status = "invalid"
        assessment = f"同步矩阵存在{error_count}个错误需要修正"

    return {
        "validation_result": {
            "status": overall_status,
            "assessment": assessment,
            "error_count": error_count,
            "warning_count": warning_count,
        },
        "issues": issues,
        "warnings": warnings,
        "matrix_stats": {
            "total_rows": len(rows),
            "total_phases": len(phases),
            "categories_present": list(present_categories),
            "time_adjusted_count": sum(1 for r in rows if r.get("time_adjusted")),
            "space_adjusted_count": sum(1 for r in rows if r.get("space_adjusted")),
        },
        "validated_at": datetime.now().isoformat(),
    }


@tool
async def generate_situation_map(all_plans: str, terrain: str) -> dict:
    """生成全局作战态势图数据。综合所有作战计划、部队部署和地形信息生成态势图数据层。

    Args:
        all_plans: 所有计划列表 JSON，结构: [{\"unit_id\": \"...\", \"position\": {...}, \"routes\": [...], \"fire_zones\": [...]}] 或 {\"plans\": [...]}/{\"all_plans\": [...]}.
        terrain: 地形数据 JSON，可为空 dict 或包含 cells/key_terrain 的对象.
    """
    plans_data = json.loads(all_plans) if isinstance(all_plans, str) else all_plans
    terrain_data = json.loads(terrain) if isinstance(terrain, str) else terrain

    plan_list = plans_data if isinstance(plans_data, list) else plans_data.get("plans", plans_data.get("all_plans", []))

    # Load fixture data for enrichment
    try:
        friendly_orbat = load_fixture("friendly_orbat")
        friendly_units = friendly_orbat.get("records", []) if isinstance(friendly_orbat, dict) else friendly_orbat
    except Exception:
        friendly_units = []

    try:
        enemy_orbat = load_fixture("enemy_orbat")
        enemy_units = enemy_orbat.get("records", []) if isinstance(enemy_orbat, dict) else enemy_orbat
    except Exception:
        enemy_units = []

    try:
        terrain_grid = load_fixture("terrain_grid")
        key_terrain = terrain_grid.get("key_terrain", []) if isinstance(terrain_grid, dict) else []
        terrain_cells = terrain_grid.get("cells", []) if isinstance(terrain_grid, dict) else terrain_grid
    except Exception:
        key_terrain = []
        terrain_cells = []

    # Layer 1: Friendly unit positions
    friendly_features = units_to_geojson(friendly_units, side="friendly")

    # Layer 2: Enemy unit positions
    enemy_features = units_to_geojson(enemy_units, side="enemy")

    # Layer 3: Key terrain features
    terrain_features = []
    for kt in key_terrain:
        pos = kt.get("position", {})
        props = {
            "feature_id": kt.get("feature_id", ""),
            "name": kt.get("name", ""),
            "type": kt.get("type", ""),
            "military_value": kt.get("military_value", ""),
            "control_status": kt.get("control_status", ""),
            "layer": "key_terrain",
        }
        terrain_features.append(make_point(pos.get("lat", 0), pos.get("lon", 0), props))

    # Layer 4: Movement routes from plans
    route_features = []
    for plan in plan_list:
        routes = plan.get("routes", plan.get("waypoints", []))
        if isinstance(routes, list) and len(routes) > 0:
            # Check if it's a list of waypoints or a list of route objects
            if isinstance(routes[0], dict) and "waypoints" in routes[0]:
                for route in routes:
                    coords = [[wp.get("lon", 0), wp.get("lat", 0)] for wp in route.get("waypoints", [])]
                    if len(coords) >= 2:
                        props = {
                            "route_id": route.get("route_id", ""),
                            "name": route.get("name", ""),
                            "unit_id": plan.get("unit_id", ""),
                            "layer": "movement_route",
                        }
                        route_features.append(make_linestring(coords, props))
            elif isinstance(routes[0], dict) and ("lat" in routes[0] or "lon" in routes[0]):
                coords = [[wp.get("lon", 0), wp.get("lat", 0)] for wp in routes]
                if len(coords) >= 2:
                    props = {
                        "unit_id": plan.get("unit_id", plan.get("id", "")),
                        "layer": "movement_route",
                    }
                    route_features.append(make_linestring(coords, props))

    # Layer 5: Fire zones / engagement areas from plans
    fire_features = []
    for plan in plan_list:
        fire_zones = plan.get("fire_zones", plan.get("engagement_areas", []))
        for fz in fire_zones:
            coords = fz.get("coordinates", fz.get("boundary", []))
            if coords and len(coords) >= 3:
                polygon_coords = [[c.get("lon", c[1] if isinstance(c, list) else 0),
                                    c.get("lat", c[0] if isinstance(c, list) else 0)]
                                   if isinstance(c, dict) else c for c in coords]
                props = {
                    "zone_id": fz.get("zone_id", fz.get("id", "")),
                    "name": fz.get("name", ""),
                    "type": fz.get("type", "fire_zone"),
                    "unit_id": plan.get("unit_id", ""),
                    "layer": "fire_zone",
                }
                fire_features.append(make_polygon(polygon_coords, props))

    # Layer 6: Plan-derived unit positions (from plans that have position data)
    plan_unit_features = []
    for plan in plan_list:
        pos = plan.get("position", {})
        if pos and (pos.get("lat") or pos.get("lon")):
            props = {
                "unit_id": plan.get("unit_id", plan.get("id", "")),
                "name": plan.get("name", ""),
                "type": plan.get("type", ""),
                "action": plan.get("action", ""),
                "layer": "plan_positions",
            }
            plan_unit_features.append(make_point(pos.get("lat", 0), pos.get("lon", 0), props))

    # Combine all features into layers
    all_features = (friendly_features + enemy_features + terrain_features +
                    route_features + fire_features + plan_unit_features)

    situation_map = make_feature_collection(all_features, metadata={
        "generated_at": datetime.now().isoformat(),
        "plans_count": len(plan_list),
        "friendly_units": len(friendly_features),
        "enemy_units": len(enemy_features),
        "terrain_features": len(terrain_features),
        "route_features": len(route_features),
        "fire_zone_features": len(fire_features),
    })

    return {
        "situation_map": situation_map,
        "layers": {
            "friendly_units": {"count": len(friendly_features), "type": "Point"},
            "enemy_units": {"count": len(enemy_features), "type": "Point"},
            "key_terrain": {"count": len(terrain_features), "type": "Point"},
            "movement_routes": {"count": len(route_features), "type": "LineString"},
            "fire_zones": {"count": len(fire_features), "type": "Polygon"},
            "plan_positions": {"count": len(plan_unit_features), "type": "Point"},
        },
        "total_features": len(all_features),
    }


@tool
async def render_gis_global_situation(map_data: str) -> dict:
    """GIS渲染全局态势图。将态势图数据通过GIS引擎渲染为可视化的全局作战态势图。

    Args:
        map_data: 态势图 JSON (generate_situation_map 的输出)，结构: {\"situation_map\": {\"type\": \"FeatureCollection\", \"features\": [...], \"metadata\": {...}}}.
    """
    data = json.loads(map_data) if isinstance(map_data, str) else map_data

    situation_map = data.get("situation_map", data)
    features = situation_map.get("features", [])
    existing_metadata = situation_map.get("metadata", {})

    # Enhance with additional GIS layers

    # Layer: Compute bounding box
    lats = []
    lons = []
    for feat in features:
        geom = feat.get("geometry", {})
        geom_type = geom.get("type", "")
        coords = geom.get("coordinates", [])

        if geom_type == "Point" and len(coords) >= 2:
            lons.append(coords[0])
            lats.append(coords[1])
        elif geom_type == "LineString":
            for c in coords:
                if len(c) >= 2:
                    lons.append(c[0])
                    lats.append(c[1])
        elif geom_type == "Polygon":
            for ring in coords:
                for c in ring:
                    if len(c) >= 2:
                        lons.append(c[0])
                        lats.append(c[1])

    if lats and lons:
        bbox = {
            "min_lat": round(min(lats), 4),
            "max_lat": round(max(lats), 4),
            "min_lon": round(min(lons), 4),
            "max_lon": round(max(lons), 4),
            "center_lat": round(sum(lats) / len(lats), 4),
            "center_lon": round(sum(lons) / len(lons), 4),
        }
    else:
        bbox = {"min_lat": 0, "max_lat": 0, "min_lon": 0, "max_lon": 0, "center_lat": 0, "center_lon": 0}

    # Layer: Style/symbology information
    symbology = {
        "friendly_units": {
            "color": "#0000FF",
            "icon": "military-friendly",
            "size": 24,
        },
        "enemy_units": {
            "color": "#FF0000",
            "icon": "military-hostile",
            "size": 24,
        },
        "key_terrain": {
            "color": "#008000",
            "icon": "terrain-feature",
            "size": 16,
        },
        "movement_routes": {
            "color": "#0000FF",
            "line_width": 3,
            "line_style": "dashed",
        },
        "fire_zones": {
            "fill_color": "#FF000033",
            "border_color": "#FF0000",
            "border_width": 2,
        },
        "plan_positions": {
            "color": "#00BFFF",
            "icon": "planning-marker",
            "size": 20,
        },
    }

    # Layer: Grid overlay info
    grid_overlay = {
        "grid_type": "MGRS",
        "grid_zone": "50T",  # Example for this area
        "grid_interval_km": 10,
    }

    # Classify features by layer
    layer_stats = {}
    for feat in features:
        layer = feat.get("properties", {}).get("layer", feat.get("properties", {}).get("side", "unknown"))
        layer_stats[layer] = layer_stats.get(layer, 0) + 1

    # Build enhanced GIS output
    enhanced_map = {
        "type": "FeatureCollection",
        "features": features,
        "metadata": {
            **existing_metadata,
            "rendered_at": datetime.now().isoformat(),
            "renderer": "GIS-Engine-v1",
        },
    }

    return {
        "rendered_map": enhanced_map,
        "viewport": {
            "bbox": bbox,
            "zoom_level": 10,
            "projection": "EPSG:4326",
        },
        "symbology": symbology,
        "grid_overlay": grid_overlay,
        "layer_statistics": layer_stats,
        "total_features": len(features),
        "render_config": {
            "base_map": "military_topographic",
            "coordinate_system": "WGS84",
            "scale": "1:100000",
            "classification": "SECRET",
        },
    }

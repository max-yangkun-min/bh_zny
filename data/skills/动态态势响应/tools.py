import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.engines.diff import detect_changes
from _common.engines.ballistics import compute_pk, compute_ammo_required


@tool
async def detect_enemy_changes(previous_situation: str, current_situation: str) -> dict:
    """检测敌情变化，对比前后态势识别敌方兵力调动、新增目标、意外行动等变化。

    Args:
        previous_situation: 前一时刻敌情 JSON，结构: [{\"unit_id\": \"...\", \"position\": {...}, \"status\": \"...\", \"strength\": 0}] 或 {\"records\": [...]}/{\"enemy_units\": [...]}/{\"units\": [...]}.
        current_situation: 当前敌情 JSON，结构同 previous_situation.
    """
    previous = json.loads(previous_situation) if isinstance(previous_situation, str) else previous_situation
    current = json.loads(current_situation) if isinstance(current_situation, str) else current_situation

    # Extract enemy unit lists from the situation data
    prev_units = previous if isinstance(previous, list) else previous.get("records", previous.get("enemy_units", previous.get("units", [])))
    curr_units = current if isinstance(current, list) else current.get("records", current.get("enemy_units", current.get("units", [])))

    changes = detect_changes(prev_units, curr_units, id_key="unit_id", entity_type="enemy")

    # Categorize changes
    new_units = [c for c in changes if c.get("new_value") == "present" and c.get("old_value") == "absent"]
    removed_units = [c for c in changes if c.get("new_value") == "removed" and c.get("old_value") == "present"]
    position_changes = [c for c in changes if c.get("field") == "position"]
    status_changes = [c for c in changes if c.get("field") == "status"]
    strength_changes = [c for c in changes if c.get("field") == "strength"]
    other_changes = [c for c in changes if c.get("field") not in ("_existence", "position", "status", "strength")]

    # Assess overall threat level change
    high_sig = sum(1 for c in changes if c.get("significance") == "high")
    if high_sig > 5:
        threat_assessment = "critical"
    elif high_sig > 2:
        threat_assessment = "elevated"
    elif high_sig > 0:
        threat_assessment = "moderate"
    else:
        threat_assessment = "stable"

    return {
        "total_changes": len(changes),
        "changes": changes,
        "summary": {
            "new_units": len(new_units),
            "removed_units": len(removed_units),
            "position_changes": len(position_changes),
            "status_changes": len(status_changes),
            "strength_changes": len(strength_changes),
            "other_changes": len(other_changes),
        },
        "new_unit_ids": [c["entity_id"] for c in new_units],
        "removed_unit_ids": [c["entity_id"] for c in removed_units],
        "threat_assessment": threat_assessment,
    }


@tool
async def detect_friendly_changes(planned_status: str, actual_status: str) -> dict:
    """检测我方状态变化，对比计划状态与实际状态，识别伤亡超预期、弹药不足、装备故障等异常。

    Args:
        planned_status: 计划状态 JSON，结构: [{\"unit_id\": \"...\", \"strength\": 0, \"status\": \"...\", \"logistics_readiness\": 0, \"equipment_count\": 0, \"position\": {...}}] 或 {\"records\": [...]}/{\"friendly_units\": [...]}/{\"units\": [...]}.
        actual_status: 实际状态 JSON，结构同 planned_status.
    """
    planned = json.loads(planned_status) if isinstance(planned_status, str) else planned_status
    actual = json.loads(actual_status) if isinstance(actual_status, str) else actual_status

    # Extract friendly unit lists
    planned_units = planned if isinstance(planned, list) else planned.get("records", planned.get("friendly_units", planned.get("units", [])))
    actual_units = actual if isinstance(actual, list) else actual.get("records", actual.get("friendly_units", actual.get("units", [])))

    changes = detect_changes(planned_units, actual_units, id_key="unit_id", entity_type="friendly")

    # Categorize changes into anomaly types
    anomalies = []
    for change in changes:
        field = change.get("field", "")
        entity_id = change.get("entity_id", "")
        old_val = change.get("old_value", "")
        new_val = change.get("new_value", "")

        anomaly_type = "other"
        if field == "strength":
            try:
                old_strength = int(old_val)
                new_strength = int(new_val)
                if new_strength < old_strength:
                    loss_pct = round((old_strength - new_strength) / old_strength * 100, 1)
                    anomaly_type = "casualty_exceed" if loss_pct > 10 else "minor_casualty"
                    change["loss_percentage"] = loss_pct
            except (ValueError, ZeroDivisionError):
                anomaly_type = "strength_change"
        elif field == "status":
            if new_val in ("damaged", "combat_ineffective", "retreating"):
                anomaly_type = "status_degradation"
            elif new_val in ("resupplied", "reinforced"):
                anomaly_type = "status_improvement"
            else:
                anomaly_type = "status_change"
        elif field == "logistics_readiness":
            try:
                old_lr = int(old_val)
                new_lr = int(new_val)
                if new_lr < old_lr - 15:
                    anomaly_type = "logistics_degradation"
            except ValueError:
                anomaly_type = "logistics_change"
        elif field == "position":
            anomaly_type = "position_deviation"
        elif field == "equipment_count":
            anomaly_type = "equipment_loss"
        elif field == "_existence" and new_val == "removed":
            anomaly_type = "unit_lost"
        elif field == "_existence" and new_val == "present":
            anomaly_type = "unit_added"

        anomalies.append({
            **change,
            "anomaly_type": anomaly_type,
        })

    # Determine overall readiness impact
    critical_anomalies = [a for a in anomalies if a["anomaly_type"] in ("casualty_exceed", "unit_lost", "logistics_degradation", "status_degradation")]
    if len(critical_anomalies) > 3:
        readiness_impact = "severe"
    elif len(critical_anomalies) > 0:
        readiness_impact = "degraded"
    elif len(anomalies) > 0:
        readiness_impact = "minor_issues"
    else:
        readiness_impact = "nominal"

    return {
        "total_changes": len(changes),
        "anomalies": anomalies,
        "summary": {
            "casualty_anomalies": sum(1 for a in anomalies if "casualty" in a["anomaly_type"]),
            "equipment_losses": sum(1 for a in anomalies if a["anomaly_type"] == "equipment_loss"),
            "position_deviations": sum(1 for a in anomalies if a["anomaly_type"] == "position_deviation"),
            "status_degradations": sum(1 for a in anomalies if a["anomaly_type"] == "status_degradation"),
            "logistics_issues": sum(1 for a in anomalies if "logistics" in a["anomaly_type"]),
            "units_lost": sum(1 for a in anomalies if a["anomaly_type"] == "unit_lost"),
        },
        "readiness_impact": readiness_impact,
        "critical_anomalies": critical_anomalies,
    }


@tool
async def detect_environment_changes(previous_env: str, current_env: str) -> dict:
    """检测战场环境变化，对比前后环境状态识别天气突变、电磁环境变化等影响作战的因素。

    Args:
        previous_env: 前一时刻环境状态 JSON，结构: {\"weather\": [...], \"terrain\": [...], \"electromagnetic\": [...]}. 各子项为记录列表或单条记录 dict.
        current_env: 当前环境状态 JSON，结构同 previous_env.
    """
    previous = json.loads(previous_env) if isinstance(previous_env, str) else previous_env
    current = json.loads(current_env) if isinstance(current_env, str) else current_env

    all_changes = []

    # Detect weather changes
    prev_weather = previous.get("weather", [])
    curr_weather = current.get("weather", [])
    if prev_weather or curr_weather:
        if isinstance(prev_weather, dict):
            prev_weather = [prev_weather]
        if isinstance(curr_weather, dict):
            curr_weather = [curr_weather]
        # Use a suitable id_key for weather records
        w_id_key = "station_id" if any("station_id" in w for w in prev_weather + curr_weather) else "id"
        weather_changes = detect_changes(prev_weather, curr_weather, id_key=w_id_key, entity_type="weather")
        all_changes.extend(weather_changes)

    # Detect terrain changes
    prev_terrain = previous.get("terrain", [])
    curr_terrain = current.get("terrain", [])
    if prev_terrain or curr_terrain:
        if isinstance(prev_terrain, dict):
            prev_terrain = [prev_terrain]
        if isinstance(curr_terrain, dict):
            curr_terrain = [curr_terrain]
        t_id_key = "grid_id" if any("grid_id" in t for t in prev_terrain + curr_terrain) else "id"
        terrain_changes = detect_changes(prev_terrain, curr_terrain, id_key=t_id_key, entity_type="terrain")
        all_changes.extend(terrain_changes)

    # Detect electromagnetic environment changes
    prev_em = previous.get("electromagnetic", previous.get("em_environment", []))
    curr_em = current.get("electromagnetic", current.get("em_environment", []))
    if prev_em or curr_em:
        if isinstance(prev_em, dict):
            prev_em = [prev_em]
        if isinstance(curr_em, dict):
            curr_em = [curr_em]
        em_id_key = "source_id" if any("source_id" in e for e in prev_em + curr_em) else "id"
        em_changes = detect_changes(prev_em, curr_em, id_key=em_id_key, entity_type="electromagnetic")
        all_changes.extend(em_changes)

    # Assess operational impact
    weather_change_count = sum(1 for c in all_changes if c.get("entity_type") == "weather")
    terrain_change_count = sum(1 for c in all_changes if c.get("entity_type") == "terrain")
    em_change_count = sum(1 for c in all_changes if c.get("entity_type") == "electromagnetic")

    impacts = []
    if weather_change_count > 0:
        impacts.append({
            "domain": "weather",
            "changes": weather_change_count,
            "potential_effects": ["影响空中支援", "影响能见度和机动", "影响通信传播"],
        })
    if terrain_change_count > 0:
        impacts.append({
            "domain": "terrain",
            "changes": terrain_change_count,
            "potential_effects": ["影响机动路线", "影响阵地选择", "影响防御部署"],
        })
    if em_change_count > 0:
        impacts.append({
            "domain": "electromagnetic",
            "changes": em_change_count,
            "potential_effects": ["影响通信系统", "影响雷达探测", "影响电子对抗"],
        })

    high_sig = sum(1 for c in all_changes if c.get("significance") == "high")
    if high_sig > 3:
        overall_impact = "severe"
    elif high_sig > 0:
        overall_impact = "moderate"
    elif len(all_changes) > 0:
        overall_impact = "minor"
    else:
        overall_impact = "none"

    return {
        "total_changes": len(all_changes),
        "changes": all_changes,
        "summary": {
            "weather_changes": weather_change_count,
            "terrain_changes": terrain_change_count,
            "em_changes": em_change_count,
        },
        "operational_impacts": impacts,
        "overall_impact": overall_impact,
    }


@tool
async def update_target_list(current_targets: str, changes: str) -> dict:
    """更新打击目标清单，根据最新情报新增、取消或调整打击目标及其优先级排序。

    Args:
        current_targets: 当前目标清单 JSON，结构: [{\"target_id\": \"...\", \"name\": \"...\", \"priority\": 1, ...}] 或 {\"targets\": [...]}.
        changes: 变更列表 JSON，结构: [{\"action\": \"add|remove|modify\", \"target_id\": \"...\", \"target\": {...}, \"updates\": {\"priority\": 1}}] 或 {\"changes\": [...]}.
    """
    targets = json.loads(current_targets) if isinstance(current_targets, str) else current_targets
    change_list = json.loads(changes) if isinstance(changes, str) else changes

    target_list = list(targets if isinstance(targets, list) else targets.get("targets", []))
    change_items = change_list if isinstance(change_list, list) else change_list.get("changes", [])

    # Build index by target_id
    target_index = {t.get("target_id", t.get("id", "")): i for i, t in enumerate(target_list)}

    added = []
    removed = []
    modified = []

    for change in change_items:
        action = change.get("action", "modify")
        target_id = change.get("target_id", change.get("id", ""))

        if action == "add":
            new_target = change.get("target", change)
            if "target_id" not in new_target and "id" not in new_target:
                new_target["target_id"] = target_id
            target_list.append(new_target)
            target_index[target_id] = len(target_list) - 1
            added.append(target_id)

        elif action == "remove":
            if target_id in target_index:
                idx = target_index[target_id]
                removed_target = target_list.pop(idx)
                removed.append(target_id)
                # Rebuild index after removal
                target_index = {t.get("target_id", t.get("id", "")): i for i, t in enumerate(target_list)}

        elif action == "modify":
            if target_id in target_index:
                idx = target_index[target_id]
                updates = change.get("updates", {})
                for key, val in updates.items():
                    target_list[idx][key] = val
                modified.append(target_id)

    # Re-sort by priority (lower number = higher priority)
    target_list.sort(key=lambda t: t.get("priority", 999))

    return {
        "updated_targets": target_list,
        "total_targets": len(target_list),
        "changes_applied": {
            "added": added,
            "removed": removed,
            "modified": modified,
            "total_changes": len(added) + len(removed) + len(modified),
        },
    }


@tool
async def recalculate_strike_plan(updated_targets: str, available_assets: str) -> dict:
    """重新计算打击计划，基于更新后的目标清单和可用火力资源重新分配打击任务。

    Args:
        updated_targets: 更新后目标清单 JSON，结构: [{\"target_id\": \"...\", \"desired_pk\": 0.8, \"type\": \"...\", ...}] 或 {\"updated_targets\": [...]}/{\"targets\": [...]}.
        available_assets: 可用火力资产 JSON，结构: [{\"asset_id\": \"...\", \"name\": \"...\", \"type\": \"...\", \"available_rounds\": 0, \"pk_single\": 0.3}] 或 {\"assets\": [...]}.
    """
    targets = json.loads(updated_targets) if isinstance(updated_targets, str) else updated_targets
    assets = json.loads(available_assets) if isinstance(available_assets, str) else available_assets

    target_list = targets if isinstance(targets, list) else targets.get("updated_targets", targets.get("targets", []))
    asset_list = assets if isinstance(assets, list) else assets.get("assets", [])

    # Build asset availability tracker
    asset_capacity = {}
    for asset in asset_list:
        aid = asset.get("asset_id", asset.get("id", ""))
        asset_capacity[aid] = {
            "asset_id": aid,
            "name": asset.get("name", ""),
            "type": asset.get("type", ""),
            "available_rounds": asset.get("available_rounds", asset.get("ammo", 0)),
            "pk_single": asset.get("pk_single", 0.3),
            "assigned_targets": [],
            "rounds_allocated": 0,
        }

    assignments = []
    unassigned_targets = []

    for target in target_list:
        tid = target.get("target_id", target.get("id", ""))
        desired_pk = target.get("desired_pk", 0.8)
        target_type = target.get("type", "")

        # Find best matching asset
        best_asset = None
        best_rounds_needed = float("inf")

        for aid, acap in asset_capacity.items():
            pk_single = acap["pk_single"]
            rounds_needed = compute_ammo_required(desired_pk, pk_single)
            remaining = acap["available_rounds"] - acap["rounds_allocated"]

            if remaining >= rounds_needed and rounds_needed < best_rounds_needed:
                best_asset = aid
                best_rounds_needed = rounds_needed

        if best_asset is not None:
            actual_pk = compute_pk(asset_capacity[best_asset]["pk_single"], best_rounds_needed)
            asset_capacity[best_asset]["rounds_allocated"] += best_rounds_needed
            asset_capacity[best_asset]["assigned_targets"].append(tid)

            assignments.append({
                "target_id": tid,
                "target_name": target.get("name", ""),
                "assigned_asset": best_asset,
                "asset_name": asset_capacity[best_asset]["name"],
                "rounds_required": best_rounds_needed,
                "expected_pk": actual_pk,
                "desired_pk": desired_pk,
                "priority": target.get("priority", 999),
            })
        else:
            unassigned_targets.append({
                "target_id": tid,
                "target_name": target.get("name", ""),
                "reason": "insufficient_assets",
                "desired_pk": desired_pk,
            })

    # Compute summary
    total_rounds = sum(a["rounds_required"] for a in assignments)
    avg_pk = round(sum(a["expected_pk"] for a in assignments) / len(assignments), 4) if assignments else 0

    return {
        "assignments": assignments,
        "unassigned_targets": unassigned_targets,
        "asset_utilization": [
            {
                "asset_id": aid,
                "name": acap["name"],
                "rounds_allocated": acap["rounds_allocated"],
                "rounds_remaining": acap["available_rounds"] - acap["rounds_allocated"],
                "targets_assigned": len(acap["assigned_targets"]),
                "utilization_pct": round(acap["rounds_allocated"] / acap["available_rounds"] * 100, 1) if acap["available_rounds"] > 0 else 0,
            }
            for aid, acap in asset_capacity.items()
        ],
        "summary": {
            "targets_assigned": len(assignments),
            "targets_unassigned": len(unassigned_targets),
            "total_rounds_required": total_rounds,
            "average_expected_pk": avg_pk,
        },
    }

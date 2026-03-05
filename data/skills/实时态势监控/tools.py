import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.loader import query_by_area
from _common.engines.geo import make_point, make_feature_collection, units_to_geojson
from datetime import datetime


@tool
async def fetch_battlefield_intel(area: str, sources: str) -> dict:
    """从各情报源获取最新战场情报，包括卫星侦察、无人机侦察、电子侦察、人力情报等多种来源。

    Args:
        area: 目标区域名称，纯字符串 (如 "北部战区", "A区域").
        sources: 情报来源列表 JSON，结构: ["satellite", "uav", "electronic", "humint", "sigint", "enemy_orbat", "friendly_orbat"].
    """
    sources_list = json.loads(sources) if isinstance(sources, str) else sources

    intel_results = {}
    source_fixture_map = {
        "satellite": "enemy_orbat",
        "uav": "enemy_orbat",
        "electronic": "electromagnetic_env",
        "humint": "enemy_orbat",
        "sigint": "comm_networks",
        "enemy_orbat": "enemy_orbat",
        "friendly_orbat": "friendly_orbat",
    }

    for source in sources_list:
        fixture_name = source_fixture_map.get(source, "enemy_orbat")
        records = query_by_area(fixture_name, area)
        intel_results[source] = {
            "source": source,
            "area": area,
            "record_count": len(records),
            "records": records,
        }

    # Also load enemy and friendly orbat filtered by area
    enemy_intel = query_by_area("enemy_orbat", area)
    friendly_intel = query_by_area("friendly_orbat", area)

    return {
        "area": area,
        "sources_queried": sources_list,
        "intel_by_source": intel_results,
        "enemy_units": enemy_intel,
        "friendly_units": friendly_intel,
        "total_enemy_units": len(enemy_intel),
        "total_friendly_units": len(friendly_intel),
    }


@tool
async def update_situation_map(current_map: str, new_intel: str) -> dict:
    """融合新情报更新实时态势图，将最新情报与现有态势图叠加融合，生成更新后的态势图。

    Args:
        current_map: 当前态势图 GeoJSON，结构: {"features": [{"properties": {"unit_id": "..."}, "geometry": {...}}]}.
        new_intel: 新情报数据 JSON，结构: {"enemy_units": [{"unit_id": "...", "position": {"lat": N, "lon": N}, "name": "...", "type": "...", "strength": N, "status": "..."}], "friendly_units": [...]} 或 单位列表 [{"unit_id": "...", ...}].
    """
    current = json.loads(current_map) if isinstance(current_map, str) else current_map
    intel = json.loads(new_intel) if isinstance(new_intel, str) else new_intel

    # Build index of existing features by unit_id for quick lookup
    features = list(current.get("features", []))
    feature_index = {}
    for i, feat in enumerate(features):
        uid = feat.get("properties", {}).get("unit_id", "")
        if uid:
            feature_index[uid] = i

    # Merge new intel units into the map
    new_units = intel.get("enemy_units", []) + intel.get("friendly_units", [])
    if not new_units and isinstance(intel, list):
        new_units = intel

    updates_applied = 0
    new_features_added = 0

    for unit in new_units:
        uid = unit.get("unit_id", "")
        pos = unit.get("position", {})
        lat = pos.get("lat", 0)
        lon = pos.get("lon", 0)
        props = {
            "unit_id": uid,
            "name": unit.get("name", ""),
            "type": unit.get("type", ""),
            "side": "enemy" if uid.startswith("E-") else "friendly",
            "strength": unit.get("strength", 0),
            "status": unit.get("status", ""),
        }
        new_feat = make_point(lat, lon, props)

        if uid in feature_index:
            # Update existing feature position and properties
            idx = feature_index[uid]
            features[idx] = new_feat
            updates_applied += 1
        else:
            features.append(new_feat)
            feature_index[uid] = len(features) - 1
            new_features_added += 1

    updated_map = make_feature_collection(features, {
        "updated": True,
        "updates_applied": updates_applied,
        "new_features_added": new_features_added,
        "total_features": len(features),
    })
    return updated_map


@tool
async def render_gis_realtime(situation: str) -> dict:
    """GIS渲染实时态势，将态势数据转化为地理信息系统可视化展示。

    Args:
        situation: 态势数据 JSON，结构: {"enemy_units": [...], "friendly_units": [...], "units": [...]} 或已构建的 GeoJSON FeatureCollection {"type": "FeatureCollection", "features": [...]}.
    """
    data = json.loads(situation) if isinstance(situation, str) else situation

    features = []

    # Handle pre-built GeoJSON FeatureCollections
    if data.get("type") == "FeatureCollection":
        return data

    # Convert enemy units to GeoJSON features
    enemy_units = data.get("enemy_units", [])
    if enemy_units:
        features.extend(units_to_geojson(enemy_units, side="enemy"))

    # Convert friendly units to GeoJSON features
    friendly_units = data.get("friendly_units", [])
    if friendly_units:
        features.extend(units_to_geojson(friendly_units, side="friendly"))

    # Handle generic units list
    units = data.get("units", [])
    if units:
        for u in units:
            uid = u.get("unit_id", "")
            side = "enemy" if uid.startswith("E-") else "friendly"
            features.extend(units_to_geojson([u], side=side))

    fc = make_feature_collection(features, {
        "rendered": True,
        "total_features": len(features),
        "enemy_count": len(enemy_units),
        "friendly_count": len(friendly_units),
    })
    return fc


@tool
async def compare_plan_vs_actual(plan: str, actual_status: str) -> dict:
    """对比计划节点与实际进度，逐项检查各阶段任务的计划时间、完成状态与实际执行情况。

    Args:
        plan: 作战计划 JSON，结构: {"phases": [{"phase_id": "...", "name": "...", "start_time": "ISO8601", "end_time": "ISO8601", "position": {"lat": N, "lon": N}, "expected_progress": 100}]}.
        actual_status: 实际执行状态 JSON，结构: {"phases": [{"phase_id": "...", "start_time": "ISO8601", "end_time": "ISO8601", "position": {"lat": N, "lon": N}, "progress": 50, "status": "..."}]}.
    """
    plan_data = json.loads(plan) if isinstance(plan, str) else plan
    actual_data = json.loads(actual_status) if isinstance(actual_status, str) else actual_status

    phases = plan_data.get("phases", [])
    actual_phases = actual_data.get("phases", [])

    # Build lookup for actual phases by phase_id or name
    actual_map = {}
    for ap in actual_phases:
        key = ap.get("phase_id", ap.get("name", ""))
        actual_map[key] = ap

    comparisons = []
    for phase in phases:
        phase_id = phase.get("phase_id", phase.get("name", ""))
        actual_phase = actual_map.get(phase_id, {})

        planned_start = phase.get("start_time", "")
        planned_end = phase.get("end_time", "")
        actual_start = actual_phase.get("start_time", "")
        actual_end = actual_phase.get("end_time", "")

        planned_position = phase.get("position", {})
        actual_position = actual_phase.get("position", {})

        planned_progress = phase.get("expected_progress", 100)
        actual_progress = actual_phase.get("progress", 0)

        progress_deviation = actual_progress - planned_progress

        # Calculate time deviation in a simplified manner
        time_deviation = "on_time"
        if planned_start and actual_start and actual_start > planned_start:
            time_deviation = "delayed"
        elif planned_start and actual_start and actual_start < planned_start:
            time_deviation = "ahead"

        # Position deviation
        position_deviation = None
        if planned_position and actual_position:
            lat_diff = abs(actual_position.get("lat", 0) - planned_position.get("lat", 0))
            lon_diff = abs(actual_position.get("lon", 0) - planned_position.get("lon", 0))
            position_deviation = {
                "lat_diff": round(lat_diff, 4),
                "lon_diff": round(lon_diff, 4),
                "total_offset_deg": round((lat_diff**2 + lon_diff**2)**0.5, 4),
            }

        comparisons.append({
            "phase_id": phase_id,
            "name": phase.get("name", ""),
            "planned_start": planned_start,
            "actual_start": actual_start,
            "planned_end": planned_end,
            "actual_end": actual_end,
            "time_deviation": time_deviation,
            "planned_progress": planned_progress,
            "actual_progress": actual_progress,
            "progress_deviation": progress_deviation,
            "position_deviation": position_deviation,
            "status": actual_phase.get("status", "unknown"),
        })

    return {
        "total_phases": len(phases),
        "comparisons": comparisons,
        "phases_on_track": sum(1 for c in comparisons if c["time_deviation"] == "on_time" and c["progress_deviation"] >= 0),
        "phases_delayed": sum(1 for c in comparisons if c["time_deviation"] == "delayed"),
        "phases_ahead": sum(1 for c in comparisons if c["time_deviation"] == "ahead"),
    }


@tool
async def calculate_deviation(comparison: str) -> dict:
    """计算偏差并生成偏差报告，量化分析计划与实际之间的时间偏差、进度偏差和效果偏差。

    Args:
        comparison: 对比结果 JSON (compare_plan_vs_actual 的输出)，结构: {"comparisons": [{"phase_id": "...", "name": "...", "progress_deviation": N, "planned_progress": 100, "time_deviation": "on_time|delayed|ahead", "position_deviation": {"total_offset_deg": N}}]}.
    """
    data = json.loads(comparison) if isinstance(comparison, str) else comparison

    comparisons = data.get("comparisons", [])

    deviations = []
    total_progress_deviation = 0
    critical_count = 0

    for comp in comparisons:
        progress_dev = comp.get("progress_deviation", 0)
        total_progress_deviation += abs(progress_dev)

        # Calculate deviation percentage
        planned_progress = comp.get("planned_progress", 100)
        if planned_progress > 0:
            deviation_pct = round((progress_dev / planned_progress) * 100, 1)
        else:
            deviation_pct = 0.0

        # Determine severity
        abs_dev_pct = abs(deviation_pct)
        if abs_dev_pct > 30:
            severity = "critical"
            critical_count += 1
        elif abs_dev_pct > 15:
            severity = "major"
        elif abs_dev_pct > 5:
            severity = "minor"
        else:
            severity = "normal"

        position_dev = comp.get("position_deviation", None)
        position_severity = "normal"
        if position_dev:
            offset = position_dev.get("total_offset_deg", 0)
            if offset > 0.1:
                position_severity = "critical"
            elif offset > 0.05:
                position_severity = "major"
            elif offset > 0.01:
                position_severity = "minor"

        deviations.append({
            "phase_id": comp.get("phase_id", ""),
            "name": comp.get("name", ""),
            "progress_deviation_pct": deviation_pct,
            "time_deviation": comp.get("time_deviation", "unknown"),
            "severity": severity,
            "position_severity": position_severity,
            "position_offset_deg": position_dev.get("total_offset_deg", 0) if position_dev else 0,
        })

    avg_deviation = round(total_progress_deviation / len(comparisons), 1) if comparisons else 0

    # Overall status
    if critical_count > 0:
        overall_status = "critical"
    elif any(d["severity"] == "major" for d in deviations):
        overall_status = "needs_attention"
    else:
        overall_status = "on_track"

    return {
        "deviations": deviations,
        "summary": {
            "total_phases": len(comparisons),
            "critical_deviations": critical_count,
            "major_deviations": sum(1 for d in deviations if d["severity"] == "major"),
            "minor_deviations": sum(1 for d in deviations if d["severity"] == "minor"),
            "normal_phases": sum(1 for d in deviations if d["severity"] == "normal"),
            "avg_deviation_pct": avg_deviation,
            "overall_status": overall_status,
        },
    }


@tool
async def define_trigger_conditions(plan: str, risks: str) -> dict:
    """定义决策触发条件和阈值，基于作战计划和风险评估设定需要监测的关键指标及其触发阈值。

    Args:
        plan: 作战计划 JSON，结构: {"phases": [{"phase_id": "...", "name": "...", "max_delay_minutes": 30}]}.
        risks: 风险评估 JSON，结构: [{"type": "enemy_reinforcement|supply_route_cut|casualty_exceed|ammo_shortage|comm_disruption|weather_change", "description": "...", "threshold": N, "severity": "critical|high|medium|low"}] 或 {"risks": [...]}.
    """
    plan_data = json.loads(plan) if isinstance(plan, str) else plan
    risks_data = json.loads(risks) if isinstance(risks, str) else risks

    risk_items = risks_data if isinstance(risks_data, list) else risks_data.get("risks", [])

    triggers = []
    trigger_id = 0

    # Generate triggers from plan phases
    for phase in plan_data.get("phases", []):
        trigger_id += 1
        triggers.append({
            "trigger_id": f"TRG-{trigger_id:03d}",
            "type": "phase_delay",
            "description": f"阶段'{phase.get('name', '')}' 延误超过阈值",
            "condition": "phase_delay_minutes > threshold",
            "threshold": phase.get("max_delay_minutes", 30),
            "phase_id": phase.get("phase_id", phase.get("name", "")),
            "urgency": "high",
            "source": "plan",
        })

    # Generate triggers from risks
    risk_trigger_templates = {
        "enemy_reinforcement": {
            "description": "敌方增援部队被探测到",
            "condition": "new_enemy_units_detected > 0",
            "threshold": 1,
            "urgency": "critical",
        },
        "supply_route_cut": {
            "description": "补给路线被切断",
            "condition": "supply_route_status == blocked",
            "threshold": 1,
            "urgency": "critical",
        },
        "casualty_exceed": {
            "description": "伤亡超过预期阈值",
            "condition": "casualty_rate > threshold",
            "threshold": 15,
            "urgency": "high",
        },
        "ammo_shortage": {
            "description": "弹药储备低于安全水平",
            "condition": "ammo_level_pct < threshold",
            "threshold": 20,
            "urgency": "high",
        },
        "comm_disruption": {
            "description": "通信系统中断",
            "condition": "comm_status == disrupted",
            "threshold": 1,
            "urgency": "critical",
        },
        "weather_change": {
            "description": "天气条件突变影响作战",
            "condition": "weather_severity > threshold",
            "threshold": 3,
            "urgency": "medium",
        },
    }

    for risk in risk_items:
        risk_type = risk.get("type", risk.get("risk_type", "unknown"))
        template = risk_trigger_templates.get(risk_type, {
            "description": f"风险触发: {risk.get('description', risk_type)}",
            "condition": f"{risk_type}_indicator > threshold",
            "threshold": risk.get("threshold", 1),
            "urgency": risk.get("severity", "medium"),
        })

        trigger_id += 1
        triggers.append({
            "trigger_id": f"TRG-{trigger_id:03d}",
            "type": risk_type,
            "description": template["description"],
            "condition": template["condition"],
            "threshold": template["threshold"],
            "urgency": template["urgency"],
            "source": "risk_assessment",
        })

    return {
        "total_triggers": len(triggers),
        "triggers": triggers,
        "critical_count": sum(1 for t in triggers if t["urgency"] == "critical"),
        "high_count": sum(1 for t in triggers if t["urgency"] == "high"),
        "medium_count": sum(1 for t in triggers if t["urgency"] == "medium"),
    }


@tool
async def monitor_indicators(triggers: str, current_situation: str) -> dict:
    """监测当前态势是否触发预设条件，将实时态势数据与预设触发条件逐一比对。

    Args:
        triggers: 触发条件 JSON (define_trigger_conditions 的输出)，结构: [{"trigger_id": "TRG-001", "type": "phase_delay|enemy_reinforcement|...", "threshold": N, "phase_id": "...", "urgency": "critical|high|medium|low"}] 或 {"triggers": [...]}.
        current_situation: 当前态势 JSON，结构: {"phase_statuses": {"phase_id": {"delay_minutes": N}}, "new_enemy_units_detected": N, "supply_route_status": "open|blocked|cut|disrupted", "casualty_rate": N, "ammo_level_pct": N, "comm_status": "operational|disrupted|down|jammed", "weather_severity": N}.
    """
    triggers_data = json.loads(triggers) if isinstance(triggers, str) else triggers
    situation = json.loads(current_situation) if isinstance(current_situation, str) else current_situation

    trigger_list = triggers_data if isinstance(triggers_data, list) else triggers_data.get("triggers", [])

    results = []
    triggered_conditions = []

    for trigger in trigger_list:
        ttype = trigger.get("type", "")
        threshold = trigger.get("threshold", 0)
        is_triggered = False
        current_value = None
        details = ""

        # Evaluate each trigger type against the current situation
        if ttype == "phase_delay":
            phase_id = trigger.get("phase_id", "")
            phase_status = situation.get("phase_statuses", {}).get(phase_id, {})
            delay = phase_status.get("delay_minutes", 0)
            current_value = delay
            is_triggered = delay > threshold
            details = f"当前延误 {delay} 分钟, 阈值 {threshold} 分钟"

        elif ttype == "enemy_reinforcement":
            new_units = situation.get("new_enemy_units_detected", 0)
            current_value = new_units
            is_triggered = new_units >= threshold
            details = f"探测到 {new_units} 个新敌方单位"

        elif ttype == "supply_route_cut":
            route_status = situation.get("supply_route_status", "open")
            current_value = route_status
            is_triggered = route_status in ("blocked", "cut", "disrupted")
            details = f"补给路线状态: {route_status}"

        elif ttype == "casualty_exceed":
            casualty_rate = situation.get("casualty_rate", 0)
            current_value = casualty_rate
            is_triggered = casualty_rate > threshold
            details = f"伤亡率 {casualty_rate}%, 阈值 {threshold}%"

        elif ttype == "ammo_shortage":
            ammo_level = situation.get("ammo_level_pct", 100)
            current_value = ammo_level
            is_triggered = ammo_level < threshold
            details = f"弹药水平 {ammo_level}%, 阈值 {threshold}%"

        elif ttype == "comm_disruption":
            comm_status = situation.get("comm_status", "operational")
            current_value = comm_status
            is_triggered = comm_status in ("disrupted", "down", "jammed")
            details = f"通信状态: {comm_status}"

        elif ttype == "weather_change":
            weather_severity = situation.get("weather_severity", 0)
            current_value = weather_severity
            is_triggered = weather_severity > threshold
            details = f"天气严重度 {weather_severity}, 阈值 {threshold}"

        else:
            # Generic check: look for matching key in situation
            indicator_key = f"{ttype}_indicator"
            value = situation.get(indicator_key, situation.get(ttype, 0))
            current_value = value
            if isinstance(value, (int, float)):
                is_triggered = value > threshold
            elif isinstance(value, str):
                is_triggered = value in ("triggered", "active", "critical", "true")
            details = f"指标 {indicator_key} = {value}, 阈值 {threshold}"

        result = {
            "trigger_id": trigger.get("trigger_id", ""),
            "type": ttype,
            "description": trigger.get("description", ""),
            "threshold": threshold,
            "current_value": current_value,
            "is_triggered": is_triggered,
            "details": details,
            "urgency": trigger.get("urgency", "medium"),
        }
        results.append(result)
        if is_triggered:
            triggered_conditions.append(result)

    return {
        "total_triggers_checked": len(trigger_list),
        "triggered_count": len(triggered_conditions),
        "results": results,
        "triggered_conditions": triggered_conditions,
        "alert_required": len(triggered_conditions) > 0,
    }


@tool
async def raise_alert(triggered_condition: str) -> dict:
    """发出告警通知，当监测到触发条件满足时，向指挥员和相关单位发送告警信息。

    Args:
        triggered_condition: 已触发的条件 JSON (monitor_indicators 输出的 triggered_conditions 元素)，结构: {"trigger_id": "TRG-001", "type": "enemy_reinforcement|...", "description": "...", "urgency": "critical|high|medium|low", "current_value": ..., "threshold": N, "details": "..."}.
    """
    condition = json.loads(triggered_condition) if isinstance(triggered_condition, str) else triggered_condition

    urgency = condition.get("urgency", "medium")

    # Determine recommended response based on trigger type and urgency
    urgency_responses = {
        "critical": {
            "response_time": "立即",
            "notify_level": "指挥员及所有相关单位",
            "action_required": True,
        },
        "high": {
            "response_time": "15分钟内",
            "notify_level": "指挥员及主要作战单位",
            "action_required": True,
        },
        "medium": {
            "response_time": "30分钟内",
            "notify_level": "参谋部门",
            "action_required": False,
        },
        "low": {
            "response_time": "1小时内",
            "notify_level": "记录备查",
            "action_required": False,
        },
    }

    response_info = urgency_responses.get(urgency, urgency_responses["medium"])

    trigger_type = condition.get("type", "unknown")
    recommended_actions = {
        "enemy_reinforcement": ["启动预备方案", "加强侦察监视", "请求上级火力支援"],
        "supply_route_cut": ["启用备用补给路线", "组织抢修或开辟新通道", "调整作战节奏减少消耗"],
        "casualty_exceed": ["请求医疗增援", "调整兵力部署", "评估是否需要调整作战方案"],
        "ammo_shortage": ["紧急补给请求", "调整火力使用优先级", "限制非关键火力消耗"],
        "comm_disruption": ["启用备份通信方式", "派出通信联络组", "使用人工传递关键命令"],
        "weather_change": ["评估对空中支援的影响", "调整机动计划", "加强防护措施"],
        "phase_delay": ["分析延误原因", "调整后续阶段时间节点", "考虑加速措施"],
    }

    actions = recommended_actions.get(trigger_type, ["分析情况", "上报指挥员", "准备应对措施"])

    alert = {
        "alert_id": f"ALT-{datetime.now().strftime('%Y%m%d%H%M%S')}",
        "timestamp": datetime.now().isoformat(),
        "trigger_id": condition.get("trigger_id", ""),
        "type": trigger_type,
        "description": condition.get("description", ""),
        "urgency": urgency,
        "current_value": condition.get("current_value"),
        "threshold": condition.get("threshold"),
        "details": condition.get("details", ""),
        "response_time": response_info["response_time"],
        "notify_level": response_info["notify_level"],
        "action_required": response_info["action_required"],
        "recommended_actions": actions,
    }

    return alert

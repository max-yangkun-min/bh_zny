"""Change detection and conflict detection engine."""
from typing import Dict, List, Any
from datetime import datetime


def detect_changes(previous: List[Dict], current: List[Dict], id_key: str = "unit_id", entity_type: str = "unit") -> List[Dict]:
    """Detect changes between two snapshots of records."""
    prev_map = {r[id_key]: r for r in previous if id_key in r}
    curr_map = {r[id_key]: r for r in current if id_key in r}

    changes = []
    now = datetime.now().isoformat()

    # Modified or removed
    for uid, prev_rec in prev_map.items():
        if uid not in curr_map:
            changes.append({
                "change_id": f"chg_{uid}_removed",
                "entity_type": entity_type,
                "entity_id": uid,
                "field": "_existence",
                "old_value": "present",
                "new_value": "removed",
                "detected_at": now,
                "significance": "high",
            })
        else:
            curr_rec = curr_map[uid]
            for key in prev_rec:
                if key == id_key:
                    continue
                old_val = str(prev_rec.get(key, ""))
                new_val = str(curr_rec.get(key, ""))
                if old_val != new_val:
                    changes.append({
                        "change_id": f"chg_{uid}_{key}",
                        "entity_type": entity_type,
                        "entity_id": uid,
                        "field": key,
                        "old_value": old_val,
                        "new_value": new_val,
                        "detected_at": now,
                        "significance": "high" if key in ("position", "strength", "status") else "medium",
                    })

    # New entries
    for uid in curr_map:
        if uid not in prev_map:
            changes.append({
                "change_id": f"chg_{uid}_new",
                "entity_type": entity_type,
                "entity_id": uid,
                "field": "_existence",
                "old_value": "absent",
                "new_value": "present",
                "detected_at": now,
                "significance": "high",
            })

    return changes


def detect_spacetime_conflicts(plans: List[Dict]) -> List[Dict]:
    """Detect spatial and temporal conflicts between plans/units."""
    conflicts = []
    conflict_id = 0

    for i in range(len(plans)):
        for j in range(i + 1, len(plans)):
            p1, p2 = plans[i], plans[j]

            # Time overlap check
            t1_start = p1.get("start_time", "")
            t1_end = p1.get("end_time", "")
            t2_start = p2.get("start_time", "")
            t2_end = p2.get("end_time", "")

            time_overlap = (t1_start <= t2_end and t2_start <= t1_end) if all([t1_start, t1_end, t2_start, t2_end]) else False

            # Space overlap check
            a1 = p1.get("area", "")
            a2 = p2.get("area", "")
            space_overlap = (a1 == a2 and a1 != "") if a1 and a2 else False

            if time_overlap and space_overlap:
                conflict_id += 1
                conflicts.append({
                    "conflict_id": f"conflict_{conflict_id}",
                    "type": "spacetime",
                    "units_involved": [p1.get("unit_id", str(i)), p2.get("unit_id", str(j))],
                    "location": a1,
                    "time_window": f"{max(t1_start, t2_start)} - {min(t1_end, t2_end)}",
                    "severity": "high",
                    "description": f"时空冲突: {p1.get('name', '')} 与 {p2.get('name', '')} 在同一区域同一时间行动",
                })
            elif time_overlap:
                conflict_id += 1
                conflicts.append({
                    "conflict_id": f"conflict_{conflict_id}",
                    "type": "time",
                    "units_involved": [p1.get("unit_id", str(i)), p2.get("unit_id", str(j))],
                    "location": "",
                    "time_window": f"{max(t1_start, t2_start)} - {min(t1_end, t2_end)}",
                    "severity": "medium",
                    "description": f"时间冲突: {p1.get('name', '')} 与 {p2.get('name', '')} 时间重叠",
                })
            elif space_overlap:
                conflict_id += 1
                conflicts.append({
                    "conflict_id": f"conflict_{conflict_id}",
                    "type": "space",
                    "units_involved": [p1.get("unit_id", str(i)), p2.get("unit_id", str(j))],
                    "location": a1,
                    "time_window": "",
                    "severity": "medium",
                    "description": f"空间冲突: {p1.get('name', '')} 与 {p2.get('name', '')} 区域重叠",
                })

    return conflicts

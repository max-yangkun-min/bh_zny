import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langchain.tools import tool
from _common.data.state import record_dispatch, record_receipt, get_dispatch
from _common.data.state import record_feedback, get_feedbacks


@tool
async def dispatch_order(order: str, recipients: str, comm_channel: str) -> dict:
    """通过指定通信渠道下达指令，将作战指令通过有线、无线或数据链等通信方式发送至接收单位。

    Args:
        order: 指令 JSON，结构: {\"order_id\": \"...\", \"type\": \"...\", \"title\": \"...\", ...}.
        recipients: 接收单位 JSON，结构: [\"unit_001\", \"unit_002\"] 或 [{\"unit_id\": \"...\"}].
        comm_channel: 通信渠道，如 \"wired\", \"wireless\", \"datalink\".
    """
    order_data = json.loads(order) if isinstance(order, str) else order
    recipients_list = json.loads(recipients) if isinstance(recipients, str) else recipients

    order_id = order_data.get("order_id", order_data.get("id", ""))
    recipient_ids = []
    if isinstance(recipients_list, list):
        for r in recipients_list:
            if isinstance(r, str):
                recipient_ids.append(r)
            elif isinstance(r, dict):
                recipient_ids.append(r.get("unit_id", r.get("id", "")))
    else:
        recipient_ids = [recipients_list]

    dispatch_result = record_dispatch(order_id, comm_channel, recipient_ids)

    return {
        "order_id": order_id,
        "order_type": order_data.get("type", ""),
        "order_title": order_data.get("title", order_data.get("name", "")),
        "comm_channel": comm_channel,
        "dispatch_result": dispatch_result,
        "recipients_count": len(recipient_ids),
        "recipient_ids": recipient_ids,
        "status": "dispatched",
    }


@tool
async def confirm_receipt(order_id: str, recipients: str) -> dict:
    """确认各单位接收指令，跟踪指令传达状态并记录各单位的接收确认回执。

    Args:
        order_id: 指令 ID.
        recipients: 接收单位 JSON，结构: [\"unit_001\", \"unit_002\"] 或 [{\"unit_id\": \"...\"}].
    """
    recipients_list = json.loads(recipients) if isinstance(recipients, str) else recipients

    recipient_ids = []
    if isinstance(recipients_list, list):
        for r in recipients_list:
            if isinstance(r, str):
                recipient_ids.append(r)
            elif isinstance(r, dict):
                recipient_ids.append(r.get("unit_id", r.get("id", "")))
    else:
        recipient_ids = [recipients_list]

    receipt_results = []
    for uid in recipient_ids:
        result = record_receipt(order_id, uid)
        receipt_results.append(result)

    confirmed_count = sum(1 for r in receipt_results if r.get("acknowledged", False))
    dispatch_info = get_dispatch(order_id)

    return {
        "order_id": order_id,
        "total_recipients": len(recipient_ids),
        "confirmed_count": confirmed_count,
        "pending_count": len(recipient_ids) - confirmed_count,
        "receipts": receipt_results,
        "all_confirmed": confirmed_count == len(recipient_ids),
        "dispatch_info": dispatch_info,
    }


@tool
async def collect_unit_feedback(order_id: str, units: str) -> dict:
    """收集各单位执行反馈，从各受令单位获取指令执行进度、遇到的问题和完成情况。

    Args:
        order_id: 指令 ID.
        units: 反馈单位列表 JSON，结构: [\"unit_001\"] 或 [{\"unit_id\": \"...\", \"status\": \"in_progress\", \"progress\": 50, \"issues\": [...]}].
    """
    units_list = json.loads(units) if isinstance(units, str) else units

    unit_items = []
    if isinstance(units_list, list):
        for u in units_list:
            if isinstance(u, str):
                unit_items.append({"unit_id": u})
            elif isinstance(u, dict):
                unit_items.append(u)
    else:
        unit_items = [units_list]

    feedback_results = []
    for unit in unit_items:
        uid = unit.get("unit_id", unit.get("id", ""))
        # Use provided feedback data or generate mock progress data
        status = unit.get("status", "in_progress")
        progress = unit.get("progress", unit.get("progress_pct", 50.0))
        issues = unit.get("issues", [])

        result = record_feedback(order_id, uid, status, progress, issues)
        feedback_results.append(result)

    return {
        "order_id": order_id,
        "units_reported": len(feedback_results),
        "feedbacks": feedback_results,
        "avg_progress": round(
            sum(f.get("progress_pct", 0) for f in feedback_results) / len(feedback_results), 1
        ) if feedback_results else 0,
    }


@tool
async def assess_execution_status(feedbacks: str) -> dict:
    """评估指令整体执行状态，综合各单位反馈判断指令执行进度和效果。

    Args:
        feedbacks: 反馈数据 JSON (collect_unit_feedback 的输出)，结构: [{\"unit_id\": \"...\", \"status\": \"in_progress|completed|failed|delayed|blocked\", \"progress_pct\": 50, \"issues\": [...]}] 或 {\"feedbacks\": [...]}.
    """
    data = json.loads(feedbacks) if isinstance(feedbacks, str) else feedbacks

    feedback_list = data if isinstance(data, list) else data.get("feedbacks", [])

    total_units = len(feedback_list)
    if total_units == 0:
        return {
            "overall_status": "no_data",
            "total_units": 0,
            "details": [],
            "summary": {},
        }

    # Aggregate metrics
    total_progress = 0
    completed = 0
    in_progress = 0
    delayed = 0
    failed = 0
    all_issues = []

    unit_details = []
    for fb in feedback_list:
        progress = fb.get("progress_pct", 0)
        status = fb.get("status", "unknown")
        issues = fb.get("issues", [])
        uid = fb.get("unit_id", "")

        total_progress += progress

        if status == "completed" or progress >= 100:
            completed += 1
        elif status == "failed":
            failed += 1
        elif status in ("delayed", "blocked"):
            delayed += 1
        else:
            in_progress += 1

        for issue in issues:
            all_issues.append({"unit_id": uid, "issue": issue})

        unit_details.append({
            "unit_id": uid,
            "status": status,
            "progress_pct": progress,
            "issues_count": len(issues),
        })

    avg_progress = round(total_progress / total_units, 1)

    # Determine overall status
    if failed > total_units * 0.3:
        overall_status = "critical_failure"
    elif delayed > total_units * 0.3:
        overall_status = "significantly_delayed"
    elif completed == total_units:
        overall_status = "completed"
    elif avg_progress >= 80:
        overall_status = "near_completion"
    elif avg_progress >= 50:
        overall_status = "progressing"
    elif avg_progress >= 20:
        overall_status = "early_stage"
    else:
        overall_status = "initial"

    return {
        "overall_status": overall_status,
        "total_units": total_units,
        "avg_progress_pct": avg_progress,
        "summary": {
            "completed": completed,
            "in_progress": in_progress,
            "delayed": delayed,
            "failed": failed,
        },
        "issues": all_issues,
        "issues_count": len(all_issues),
        "unit_details": unit_details,
    }

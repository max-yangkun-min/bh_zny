"""Stateful tracking for dispatch, receipts, and feedback."""
import uuid
from datetime import datetime
from typing import Dict, List, Any

# In-memory state stores
dispatch_log: Dict[str, Dict] = {}
receipts: Dict[str, List[Dict]] = {}
feedbacks: Dict[str, List[Dict]] = {}


def record_dispatch(order_id: str, channel: str, recipient_ids: List[str]) -> Dict:
    """Record an order dispatch event."""
    entry = {
        "order_id": order_id,
        "channel": channel,
        "dispatched_at": datetime.now().isoformat(),
        "recipients_reached": recipient_ids,
        "recipients_failed": [],
        "status": "dispatched",
    }
    dispatch_log[order_id] = entry
    return entry


def record_receipt(order_id: str, unit_id: str) -> Dict:
    """Record that a unit received an order."""
    entry = {
        "order_id": order_id,
        "unit_id": unit_id,
        "received_at": datetime.now().isoformat(),
        "acknowledged": True,
        "notes": "",
    }
    receipts.setdefault(order_id, []).append(entry)
    return entry


def record_feedback(order_id: str, unit_id: str, status: str, progress: float, issues: List[str]) -> Dict:
    """Record execution feedback from a unit."""
    entry = {
        "order_id": order_id,
        "unit_id": unit_id,
        "status": status,
        "progress_pct": progress,
        "issues": issues,
        "timestamp": datetime.now().isoformat(),
    }
    feedbacks.setdefault(order_id, []).append(entry)
    return entry


def get_receipts(order_id: str) -> List[Dict]:
    return receipts.get(order_id, [])


def get_feedbacks(order_id: str) -> List[Dict]:
    return feedbacks.get(order_id, [])


def get_dispatch(order_id: str) -> Dict:
    return dispatch_log.get(order_id, {})

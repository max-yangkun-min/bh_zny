from typing import TypedDict, List, Optional


class Order(TypedDict):
    order_id: str
    type: str
    issuer: str
    recipients: list
    content: str
    priority: str
    issued_at: str
    deadline: str


class DispatchResult(TypedDict):
    order_id: str
    channel: str
    dispatched_at: str
    recipients_reached: list
    recipients_failed: list
    status: str


class Receipt(TypedDict):
    order_id: str
    unit_id: str
    received_at: str
    acknowledged: bool
    notes: str


class UnitFeedback(TypedDict):
    order_id: str
    unit_id: str
    status: str
    progress_pct: float
    issues: list
    timestamp: str


class ExecutionStatus(TypedDict):
    order_id: str
    overall_progress_pct: float
    units_on_track: int
    units_delayed: int
    units_blocked: int
    critical_issues: list

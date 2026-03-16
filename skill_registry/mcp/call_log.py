from __future__ import annotations

import json
import threading
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any


def _summarize(value: Any, limit: int = 200) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        text = str(value)
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


@dataclass(slots=True)
class CallLogEntry:
    skill_id: str
    tool_name: str
    arguments_summary: str
    result_summary: str
    timestamp: str
    duration_ms: float
    success: bool

    @classmethod
    def create(
        cls,
        *,
        skill_id: str,
        tool_name: str,
        arguments: Any,
        result: Any,
        duration_ms: float,
        success: bool,
    ) -> "CallLogEntry":
        return cls(
            skill_id=skill_id,
            tool_name=tool_name,
            arguments_summary=_summarize(arguments),
            result_summary=_summarize(result),
            timestamp=datetime.now(timezone.utc).isoformat(),
            duration_ms=round(duration_ms, 3),
            success=success,
        )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class CallLog:
    """Thread-safe in-memory ring buffer for MCP call logs."""

    def __init__(self, max_entries: int = 100) -> None:
        self._entries: deque[CallLogEntry] = deque(maxlen=max_entries)
        self._lock = threading.Lock()

    def add(self, entry: CallLogEntry) -> None:
        with self._lock:
            self._entries.append(entry)

    def list(self, skill_id: str | None = None, limit: int = 50) -> list[CallLogEntry]:
        with self._lock:
            entries = list(self._entries)

        if skill_id:
            entries = [entry for entry in entries if entry.skill_id == skill_id]

        if limit > 0:
            entries = entries[-limit:]
        entries.reverse()
        return entries

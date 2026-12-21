"""Common event readiness policy for the website, Telegram and calendar."""

import hashlib
from datetime import datetime
from typing import Literal, TypedDict

from backend.app.catalog import Entry, parse_time, verification


class EventDecision(TypedDict):
    eventId: str
    eventVersion: str
    source: Literal["public", "internal", "demo"]
    status: Literal["ready", "pending", "disputed", "stale", "cancelled", "ended", "demo"]
    reason: str
    calendar: Literal["sync", "hold", "remove", "skip"]
    reminder: Literal["scheduled", "date_review", "none"]


def decide_event(entry: Entry, at: datetime) -> EventDecision:
    result: EventDecision = {
        "eventId": entry.id,
        "eventVersion": hashlib.sha256(entry.model_dump_json().encode()).hexdigest(),
        "source": "demo" if entry.isDemo else "internal" if entry.isInternal else "public",
        "status": "pending",
        "reason": "Сведения о мероприятии требуют проверки",
        "calendar": "hold",
        "reminder": "none",
    }
    status, reason = verification(entry, at)
    dated = bool(entry.start and entry.end)
    if entry.isDemo:
        result.update(status="demo", reason="Демонстрационное мероприятие", calendar="skip")
    elif status == "cancelled":
        result.update(status="cancelled", reason=reason, calendar="remove")
    elif dated and parse_time(entry.end) <= at:
        result.update(status="ended", reason="Мероприятие завершилось", calendar="hold")
    elif dated and (status == "verified" or (entry.isInternal and entry.status == "active")):
        result.update(
            status="ready", reason="Внутренний документ" if entry.isInternal else reason,
            calendar="sync", reminder="scheduled",
        )
    else:
        result.update(status=status, reason=reason)
        if dated:
            result["reminder"] = "date_review"
        if status == "disputed":
            result["reason"] = "Дата или другие сведения требуют уточнения. " + reason
    return result

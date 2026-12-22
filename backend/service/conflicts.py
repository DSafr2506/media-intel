"""Private schedule checks. A bookmark never reserves time."""

import json
from datetime import timedelta, timezone
from hashlib import sha256
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from backend.app.catalog import Entry, MSK, parse_time
from .contracts import CalendarConflict
from .identity import now, stamp


def digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def interval(event):
    zone = ZoneInfo(event.eventZone) if event.eventZone else MSK
    start = parse_time(event.start).astimezone(timezone.utc)
    end = parse_time(event.end).astimezone(timezone.utc) if event.end else None
    last = end - timedelta(microseconds=1) if end else start
    return start, end, start.astimezone(zone).date(), last.astimezone(zone).date()


def travel(a, b, gap):
    if any(
        e.city in ("online", "unknown") or e.attendanceMode in ("online", "hybrid")
        for e in (a, b)
    ):
        return None

    def city(e):
        return (e.cityLabel if e.city == "other" else e.city).strip().lower()

    if not city(a) or not city(b):
        return None
    if city(a) != city(b):
        return "Разные города в один день. Проверьте время в пути."
    if gap < timedelta(minutes=60):
        x, y = (a.address, b.address) if a.address and b.address else (a.venue, b.venue)
        if x and y and x.strip().lower() != y.strip().lower():
            return "Между разными площадками меньше часа. Проверьте время в пути."
    return None


def compare(a, b, user_id, previous=None):
    if a.id == b.id or any(
        not e.start or e.status == "cancelled" or e.isDemo for e in (a, b)
    ):
        return None
    a, b = sorted((a, b), key=lambda e: e.id)
    s, t, first, last = interval(a)
    u, v, other_first, other_last = interval(b)
    same_day = first <= other_last and other_first <= last
    start = end = minutes = None
    if a.allDay or b.allDay or not t or not v:
        if not same_day:
            return None
        kind, reason = "same_day", "Совпадают даты. Точное время участия неизвестно."
    elif max(s, u) < min(t, v):
        start, end = max(s, u), min(t, v)
        minutes = (end - start).total_seconds() / 60
        if s == u and t == v:
            kind, reason = "full_overlap", "Время полностью совпадает"
        elif (s <= u and v <= t) or (u <= s and t <= v):
            kind, reason = "nested", "Одно событие целиком проходит во время другого"
        else:
            kind, reason = "partial_overlap", "Время частично совпадает"
    else:
        reason = travel(a, b, max(s, u) - min(t, v)) if same_day else None
        if not reason:
            return None
        kind = "travel"

    key = digest([user_id, a.id, b.id])
    fingerprint = digest(
        [
            [
                e.start,
                e.end,
                e.allDay,
                e.eventZone,
                e.city,
                e.cityLabel,
                e.address,
                e.venue,
                e.attendanceMode,
            ]
            for e in (a, b)
        ]
    )
    accepted = bool(
        previous
        and previous["status"] == "accepted"
        and json.loads(previous["payload"])["schedule"] == fingerprint
    )
    revision = previous["schedule_revision"] if previous else 0
    conflict = CalendarConflict(
        conflict_id=key,
        event_a=a.id,
        event_b=b.id,
        scope="personal",
        type=kind,
        severity="high" if start else "medium",
        certainty="exact" if start else "potential",
        reason=reason,
        overlap_start=start,
        overlap_end=end,
        duration_minutes=minutes,
        status="accepted" if accepted else "open",
        detected_at=previous["detected_at"] if accepted else now(),
        schedule_revision=revision if accepted else revision + 1,
    )
    return {**conflict.model_dump(mode="json", by_alias=True), "schedule": fingerprint}


def nearby(events):
    # Check only nearby slots, allowing for local days on opposite sides of UTC.
    slots = sorted(((interval(e), e) for e in events), key=lambda slot: slot[0][0])
    for i, ((start, end, _, _), event) in enumerate(slots):
        cutoff = (end or start) + timedelta(days=3)
        for j in range(i + 1, len(slots)):
            times, other = slots[j]
            if times[0] > cutoff:
                break
            yield event, other


def personal(conn, uid, candidate=None):
    events = []
    revisions = {}
    for row in conn.execute(
        "SELECT e.payload,p.revision FROM plans p JOIN entries e ON e.id=p.event_id "
        "WHERE p.user_id=? AND p.decision='going' AND e.id NOT IN (SELECT event_id FROM registry_aliases)",
        (uid,),
    ):
        event = Entry.model_validate_json(row["payload"])
        if (
            not event.start
            or event.isDemo
            or event.status == "cancelled"
            or (candidate and candidate.id == event.id)
        ):
            continue
        events.append(event)
        revisions[event.id] = row["revision"]
    if not events or (not candidate and len(events) < 2):
        return []
    previous = {
        (r["event_a"], r["event_b"]): r
        for r in conn.execute(
            "SELECT * FROM calendar_conflicts WHERE user_id=?",
            (uid,),
        )
    }
    pairs = ((candidate, b) for b in events) if candidate else nearby(events)
    result = []
    for a, b in pairs:
        item = compare(a, b, uid, previous.get(tuple(sorted((a.id, b.id)))))
        if item:
            if candidate:
                item.update(otherTitle=b.title, otherRevision=revisions[b.id])
            else:
                item.pop("schedule")
            result.append(item)
    return sorted(result, key=lambda c: c["conflictId"])


def retire(conn, uid, event_id):
    conn.execute(
        "UPDATE calendar_conflicts SET status='resolved' WHERE user_id=? AND (event_a=? OR event_b=?)",
        (uid, event_id, event_id),
    )


def schedule_key(event):
    return digest(
        [event.id, event.start, event.end, event.eventZone, event.allDay, event.status]
    )


def check_plan(conn, uid, event, value, version, availability=None):
    if value.decision != "going":
        retire(conn, uid, event.id)
        return
    conflicts = [c for c in personal(conn, uid, event) if c["status"] == "open"]
    if availability and availability.get("schedule"):
        if availability["schedule"] != schedule_key(event):
            raise HTTPException(
                409,
                "Расписание изменилось во время проверки Google. Обновите карточку.",
            )
        conflicts.extend(c for c in availability["conflicts"] if c["status"] == "open")
    if not conflicts:
        return
    token = digest(
        [
            [c["conflictId"], c["schedule"], c["otherTitle"], c["otherRevision"]]
            for c in conflicts
        ]
    )
    if (
        not value.resolution
        or value.conflictToken != token
        or (
            value.resolution == "replace"
            and any(c["type"] == "external_busy" for c in conflicts)
        )
    ):
        raise HTTPException(
            409, {"code": "schedule_conflict", "token": token, "conflicts": conflicts}
        )
    for c in conflicts:
        if value.resolution == "replace":
            other = c["eventB"] if event.id == c["eventA"] else c["eventA"]
            conn.execute(
                "UPDATE plans SET decision='none',revision=revision+1,calendar_revision=?,updated_at=? "
                "WHERE user_id=? AND event_id=? AND decision='going'",
                (version, stamp(), uid, other),
            )
            retire(conn, uid, other)
            continue
        key = c["conflictId"]
        conn.execute(
            "INSERT INTO calendar_conflicts(id,user_id,event_a,event_b,pair_key,schedule_revision,status,payload,detected_at) "
            "VALUES(?,?,?,?,?,1,'accepted',?,?) ON CONFLICT(user_id,pair_key) DO UPDATE SET "
            "status='accepted',schedule_revision=calendar_conflicts.schedule_revision+1,"
            "payload=excluded.payload,detected_at=excluded.detected_at",
            (
                key,
                uid,
                c["eventA"],
                c["eventB"],
                key,
                json.dumps({"schedule": c["schedule"]}),
                stamp(),
            ),
        )
        conn.execute(
            "INSERT INTO conflict_decisions(id,user_id,conflict_id,schedule_revision,action,created_at) "
            "SELECT ?,user_id,id,schedule_revision,'accept',? FROM calendar_conflicts WHERE id=? AND user_id=?",
            (uuid4().hex, stamp(), key, uid),
        )

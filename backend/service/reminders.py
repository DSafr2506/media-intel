"""One private in-app reminder per upcoming event, recalculated from the plan."""

import asyncio
import json
import logging
from datetime import timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel

from .event_decision import decide_event
from .verification import apply_decision, decisions_for
from backend.app.catalog import Entry, MSK, parse_time
from .conflicts import digest, personal, schedule_key
from .contracts import ConflictReminders
from .google_busy import availability
from .identity import now

DEFAULT = [1440, 60]
LOCK = 20261228


class ReminderAction(BaseModel):
    action: Literal["dismiss", "snooze"]


def preferences(conn, uid):
    row = conn.execute(
        "SELECT channels,minutes_before FROM notification_preferences WHERE user_id=?",
        (uid,),
    ).fetchone()
    if not row:
        return DEFAULT
    return (
        json.loads(row["minutes_before"])
        if "in_app" in json.loads(row["channels"])
        else []
    )


def telegram_enabled(conn, uid):
    row = conn.execute(
        "SELECT channels FROM notification_preferences WHERE user_id=?", (uid,)
    ).fetchone()
    return bool(row and "telegram" in json.loads(row[0]))


def configure(db, uid, value: ConflictReminders):
    if "telegram" in value.channels and "in_app" not in value.channels:
        raise HTTPException(422, "Telegram дополняет напоминания в сервисе")
    minutes = sorted(value.minutes_before, reverse=True) if value.channels else []
    with db.connect() as conn:
        db.lock(conn, LOCK)
        if (
            "telegram" in value.channels
            and not conn.execute(
                "SELECT 1 FROM telegram_links WHERE user_id=?", (uid,)
            ).fetchone()
        ):
            raise HTTPException(409, "Сначала подключите Telegram")
        conn.execute(
            "INSERT INTO notification_preferences(user_id,channels,minutes_before) VALUES(?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET channels=excluded.channels,minutes_before=excluded.minutes_before,"
            "revision=notification_preferences.revision+1",
            (
                uid,
                json.dumps(sorted(value.channels) if minutes else []),
                json.dumps(minutes),
            ),
        )
    return {"minutesBefore": minutes}


def window(event, minutes, at):
    if decide_event(event, at)["reminder"] == "none":
        return None
    start = parse_time(event.start).astimezone(timezone.utc)
    if start <= at:
        return None
    for lead in sorted(minutes):
        if event.allDay:
            if lead % 1440:
                continue
            local = start.astimezone(
                ZoneInfo(event.eventZone) if event.eventZone else MSK
            )
            due = (local - timedelta(days=lead // 1440)).replace(
                hour=9, minute=0, second=0, microsecond=0
            )
        else:
            due = start - timedelta(minutes=lead)
        if due <= at:
            return lead
    return None


def due_events(conn, uid, minutes, at, decisions=None):
    if not minutes:
        return {}
    decisions = decisions or {}
    events = {}

    def record(payload):
        event = Entry.model_validate_json(payload)
        event = apply_decision(event, decisions.get(event.id))
        lead = window(event, minutes, at)
        if lead:
            events[event.id] = (event, lead)

    for row in conn.execute(
        "SELECT e.payload FROM plans p JOIN entries e ON p.event_id=e.id JOIN users u ON u.id=p.user_id "
        "WHERE u.active=1 AND p.user_id=? AND p.decision='going' AND e.id NOT IN (SELECT event_id FROM registry_aliases)",
        (uid,),
    ):
        record(row[0])
    records = conn.execute("SELECT value FROM settings WHERE key='team-attendance'").fetchone()
    for eid, value in json.loads(records[0] if records else "{}").items():
        if eid in events or value["status"] != "attending" or uid not in value["participantIds"]:
            continue
        row = conn.execute(
            "SELECT e.payload FROM entries e JOIN users u ON u.id=? "
            "WHERE e.id=? AND u.active=1 AND e.id NOT IN (SELECT event_id FROM registry_aliases)",
            (uid, eid),
        ).fetchone()
        if row:
            record(row[0])
    return events


def notices(uid, events, conflicts, external, at):
    result = []
    for key, (event, lead) in events.items():
        decision = decide_event(event, at)
        review = decision["reminder"] == "date_review"
        others = []
        signatures = []
        for c in conflicts:
            if review or c["status"] != "open" or key not in (c["eventA"], c["eventB"]):
                continue
            if c.get("overlapEnd") and parse_time(c["overlapEnd"]) <= at:
                continue
            other = c["eventB"] if key == c["eventA"] else c["eventA"]
            others.append(other)
            signatures.append(
                [c["conflictId"], c["overlapStart"], c["overlapEnd"], c["type"]]
            )
        google = [] if review else external.get(schedule_key(event), [])
        identity = [uid, schedule_key(event), lead, signatures, google]
        if review:
            identity.extend(("date_review", decision["reason"]))
        result.append(
            {
                "id": digest(identity),
                "eventDecision": decision,
                "eventId": key,
                "otherIds": sorted(others),
                "google": bool(google),
                "minutesBefore": lead,
                "start": parse_time(event.start).astimezone(timezone.utc).isoformat(),
            }
        )
    return sorted(result, key=lambda r: (r["start"], r["eventId"]))


def inbox(db, uid, *, at=None, conflicts=None, checked=None, year=None):
    at = at or now()
    with db.connect() as conn:
        db.lock(conn, LOCK)
        minutes = preferences(conn, uid)
        events = due_events(conn, uid, minutes, at, decisions_for(db, year) if year is not None else None)
        key = "plan-inbox:" + uid
        old = db.get_setting(key, {})
        external = old.get("external", {})
        if checked is not None and checked.get("status") != "unavailable":
            external = {}
            for c in checked["conflicts"]:
                if c["status"] == "open" and c["eventA"] in events:
                    external.setdefault(c["schedule"], []).append(c["conflictId"])
        elif not events or old.get("expires", "") <= at.isoformat():
            external = {}
        if external:
            accepted = {
                r["id"]: json.loads(r["payload"])["schedule"]
                for r in conn.execute(
                    "SELECT id,payload FROM calendar_conflicts WHERE user_id=? AND event_b IS NULL AND status='accepted'",
                    (uid,),
                )
            }
            external = {
                sig: [cid for cid in ids if accepted.get(cid) != sig]
                for sig, ids in external.items()
            }
            external = {sig: ids for sig, ids in external.items() if ids}
        if conflicts is None:
            conflicts = personal(conn, uid) if events else []
        items = notices(uid, events, conflicts, external, at)
        # A temporary Google outage must not undo dismissals for the same slot.
        actions = (
            {k: v for k, v in old.get("actions", {}).items() if v > at.isoformat()}
            if items
            else {}
        )
        repeats = {
            i["id"]: old["repeats"][i["id"]]
            for i in items
            if i["id"] in old.get("repeats", {})
        }
        data = {
            "items": items,
            "actions": actions,
            "external": external,
            "repeats": repeats,
        }
        if external:
            data["expires"] = (
                (at + timedelta(seconds=150)).isoformat()
                if checked is not None and checked.get("status") == "checked"
                else old["expires"]
            )
        if (items or old) and data != old:
            db.setting(key, data)
        return {
            "telegram": telegram_enabled(conn, uid),
            "minutesBefore": minutes,
            "items": [i for i in items if actions.get(i["id"], "") <= at.isoformat()],
        }


def respond(db, uid, reminder_id, action, at=None):
    at = at or now()
    with db.connect() as conn:
        db.lock(conn, LOCK)
        key = "plan-inbox:" + uid
        value = db.get_setting(key, {})
        item = next((x for x in value.get("items", []) if x["id"] == reminder_id), None)
        if not item or parse_time(item["start"]) <= at:
            raise HTTPException(404, "Напоминание уже неактуально")
        until = at + timedelta(minutes=10)
        if action == "snooze" and until >= parse_time(item["start"]):
            raise HTTPException(409, "До начала осталось меньше десяти минут")
        if action == "snooze":
            value.setdefault("repeats", {})[reminder_id] = until.isoformat()
        value["actions"][reminder_id] = (
            until.isoformat() if action == "snooze" else item["start"]
        )
        db.setting(key, value)
    return {"ok": True}


def tick(db, google, uid, at=None):
    at = at or now()
    # Read Google outside the transaction and only for users with reminders due.
    year = getattr(getattr(google, "config", None), "catalog_year", None)
    with db.connect() as conn:
        decisions = decisions_for(db, year) if year is not None else {}
        events = due_events(conn, uid, preferences(conn, uid), at, decisions)
    timed = {eid for eid, (event, _) in events.items() if decide_event(event, at)["reminder"] == "scheduled"}
    checked = availability(google, uid, event_ids=timed) if timed else None
    return inbox(db, uid, at=at, checked=checked, year=year)


async def run(db, google):
    async def update(uid):
        try:
            await asyncio.to_thread(tick, db, google, uid)
        except Exception:
            logging.getLogger("media_intel").exception("Reminder check failed")

    while True:
        try:
            with db.connect() as conn:
                users = [
                    r[0] for r in conn.execute("SELECT id FROM users WHERE active=1")
                ]
            await asyncio.gather(*(update(uid) for uid in users))
        except Exception:
            logging.getLogger("media_intel").exception("Unable to schedule reminders")
        await asyncio.sleep(90)

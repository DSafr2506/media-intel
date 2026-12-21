"""Read-only availability in the primary calendar. Never fetch meeting content."""

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from fastapi import HTTPException

from backend.app.catalog import Entry, parse_time
from .conflicts import digest, interval, schedule_key
from .contracts import CalendarConflict
from .google_calendar import API
from .identity import digest as owner_marker, now, stamp

FIELDS = (
    "nextPageToken,timeZone,items(id,start,end,status,transparency,"
    "attendees(self,responseStatus),extendedProperties/private)"
)


def moment(point, zone):
    if "dateTime" in point:
        return parse_time(point["dateTime"]).astimezone(timezone.utc)
    return (
        datetime.fromisoformat(point["date"])
        .replace(tzinfo=ZoneInfo(zone))
        .astimezone(timezone.utc)
    )


def windows(events):
    # Combine adjacent requests, without reading the gaps between unrelated events.
    ranges = sorted(interval(e)[:2] for e in events)
    start, end = ranges[0]
    for left, right in ranges[1:]:
        if left > end:
            yield start, end
            start, end = left, right
        else:
            end = max(end, right)
    yield start, end


def read_busy(google, uid, account, events):
    owned = {x["id"] for x in account.get("events", {}).values()}
    deadline = now() + timedelta(seconds=10)
    with google.client() as client:
        response = client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": google.config.google_client_id,
                "client_secret": google.config.google_client_secret.get_secret_value(),
                "refresh_token": account["refresh"],
                "grant_type": "refresh_token",
            },
            timeout=4,
        )
        response.raise_for_status()
        headers = {"Authorization": "Bearer " + response.json()["access_token"]}
        for start, end in windows(events):
            params = {
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "singleEvents": "true",
                "showDeleted": "false",
                "maxResults": 2500,
                "fields": FIELDS,
            }
            while True:
                if now() >= deadline:
                    raise TimeoutError
                response = client.get(
                    API + "/calendars/primary/events",
                    headers=headers,
                    params=params,
                    timeout=4,
                )
                response.raise_for_status()
                page = response.json()
                for item in page.get("items", []):
                    if (
                        item.get("status") == "cancelled"
                        or item.get("transparency") == "transparent"
                        or item.get("id") in owned
                        or item.get("extendedProperties", {})
                        .get("private", {})
                        .get("mediaIntelOwner")
                        == owner_marker(uid)
                        or any(
                            a.get("self") and a.get("responseStatus") == "declined"
                            for a in item.get("attendees", [])
                        )
                    ):
                        continue
                    zone = page.get("timeZone", "UTC")
                    yield moment(item["start"], zone), moment(item["end"], zone)
                if not page.get("nextPageToken"):
                    break
                params["pageToken"] = page["nextPageToken"]


def conflicts(google, uid, account, events):
    busy = sorted(set(read_busy(google, uid, account, events)))
    result = []
    with google.db.connect() as conn:
        current = google.read(uid)
        if not current or current.get("refresh") != account["refresh"]:
            raise ValueError("Google account changed")
        previous = {
            r["id"]: r
            for r in conn.execute(
                "SELECT id,status,schedule_revision,payload,detected_at FROM calendar_conflicts WHERE user_id=? AND event_b IS NULL",
                (uid,),
            )
        }
    for event in events:
        start, end = interval(event)[:2]
        for left, right in busy:
            lo, hi = max(start, left), min(end, right)
            if lo >= hi:
                continue
            key = digest(
                [uid, event.id, account["refresh"], left.isoformat(), right.isoformat()]
            )
            signature = schedule_key(event)
            old = previous.get(key)
            accepted = bool(
                old
                and old["status"] == "accepted"
                and json.loads(old["payload"])["schedule"] == signature
            )
            exact = not event.allDay
            conflict = CalendarConflict(
                conflict_id=key,
                scope="personal",
                event_a=event.id,
                type="external_busy",
                severity="high" if exact else "medium",
                certainty="exact" if exact else "potential",
                overlap_start=lo if exact else None,
                overlap_end=hi if exact else None,
                duration_minutes=(hi - lo).total_seconds() / 60 if exact else None,
                status="accepted" if accepted else "open",
                reason="Время занято в Google Calendar"
                if exact
                else "В этот день есть занятость в Google Calendar. Время участия уточняется.",
                detected_at=old["detected_at"] if accepted else now(),
                schedule_revision=(old["schedule_revision"] if old else 0)
                + (0 if accepted else 1),
            )
            result.append(
                {
                    **conflict.model_dump(mode="json", by_alias=True),
                    "schedule": signature,
                    "otherTitle": "Личный календарь Google",
                    "otherRevision": 0,
                }
            )
    return result


def availability(google, uid, event_id=None, *, event_ids=None):
    account = google.read(uid) if google.enabled else None
    if not account or account.get("target") != "primary":
        return {"status": "inactive", "conflicts": []}
    with google.db.connect() as conn:
        if event_id is not None:
            rows = conn.execute("SELECT payload FROM entries WHERE id=?", (event_id,))
        else:
            rows = conn.execute(
                "SELECT e.payload FROM plans p JOIN entries e ON e.id=p.event_id "
                "WHERE p.user_id=? AND p.decision='going' AND e.id NOT IN (SELECT event_id FROM registry_aliases)",
                (uid,),
            )
        events = [Entry.model_validate_json(row[0]) for row in rows]
    if event_id and not events:
        raise HTTPException(404, "Мероприятие не найдено")
    check = {"schedule": schedule_key(events[0])} if event_id else {}
    events = [
        e
        for e in events
        if (event_ids is None or e.id in event_ids)
        and e.start
        and e.end
        and not e.isDemo
        and e.status != "cancelled"
        and parse_time(e.end) > now()
    ]
    if not events:
        return {**check, "status": "empty", "conflicts": []}
    try:
        if account.get("needsReconnect"):
            raise ValueError("Reconnect")
        items = conflicts(google, uid, account, events)
    except (
        httpx.HTTPError,
        TimeoutError,
        KeyError,
        ValueError,
        TypeError,
        ZoneInfoNotFoundError,
    ):
        return {**check, "status": "unavailable", "conflicts": []}
    return {**check, "status": "checked", "checkedAt": stamp(), "conflicts": items}

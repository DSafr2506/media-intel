import json
from typing import Literal
from pydantic import BaseModel, Field
from fastapi import HTTPException
from backend.app.catalog import Entry, public_entry
from .event_decision import decide_event
from .team_attendance import KEY as TEAM_ATTENDANCE
from . import team_talks
from .conflicts import check_plan, personal
from .identity import stamp, now
from .catalog_window import catalog_event
from .verification import apply_decision, decisions_for


class PlanInput(BaseModel):
    decision: Literal["saved", "going", "none"] = "saved"
    note: str = Field(default="", max_length=4000)
    visibility: Literal["private", "team"] = "private"
    resolution: Literal["keep", "replace"] | None = None
    conflictToken: str | None = Field(default=None, max_length=64)
    revision: int = Field(default=0, ge=0)


class Planning:
    def __init__(self, storage, identity):
        self.db, self.identity = storage, identity

    def entries(self, include_undated=False):
        at = now()
        year = self.identity.config.catalog_year
        with self.db.connect() as conn:
            decisions = decisions_for(self.db, year)
            aliases = {
                r[0] for r in conn.execute("SELECT event_id FROM registry_aliases")
            }
            registry = (
                {
                    r[0]
                    for r in conn.execute(
                        "SELECT event_id FROM conference_editions WHERE year=?", (year,)
                    )
                }
                if include_undated
                else set()
            )
            entries = []
            for row in self.db.rows("entries"):
                if row.get("isDemo") or row["id"] in aliases:
                    continue
                entry = apply_decision(
                    Entry.model_validate(row), decisions.get(row["id"])
                )
                if catalog_event(entry, at, year) or (
                    entry.id in registry
                    and entry.status in ("pending", "disputed")
                    and not entry.start
                ):
                    entries.append(entry)
            return entries

    def put(self, user_id, event_id, value, availability=None):
        with self.db.connect() as conn:
            # Serialize competing edits before reading either schedule.
            calendar_revision = self.db.next_version(conn)
            record = conn.execute(
                "SELECT payload FROM entries WHERE id=? AND id NOT IN (SELECT event_id FROM registry_aliases)",
                (event_id,),
            ).fetchone()
            if not record or json.loads(record["payload"]).get("isDemo"):
                raise HTTPException(404, "Мероприятие не найдено")
            check_plan(
                conn,
                user_id,
                Entry.model_validate_json(record["payload"]),
                value,
                calendar_revision,
                availability,
            )
            if value.revision == 0:
                result = conn.execute(
                    "INSERT INTO plans(user_id,event_id,decision,note,visibility,revision,calendar_revision,updated_at) "
                    "VALUES(?,?,?,?,?,1,?,?) ON CONFLICT(user_id,event_id) DO NOTHING",
                    (
                        user_id,
                        event_id,
                        value.decision,
                        value.note,
                        value.visibility,
                        calendar_revision,
                        stamp(),
                    ),
                )
            else:
                result = conn.execute(
                    "UPDATE plans SET decision=?,note=?,visibility=?,revision=revision+1,calendar_revision=?,updated_at=? "
                    "WHERE user_id=? AND event_id=? AND revision=?",
                    (
                        value.decision,
                        value.note,
                        value.visibility,
                        calendar_revision,
                        stamp(),
                        user_id,
                        event_id,
                        value.revision,
                    ),
                )
            if result.rowcount != 1:
                raise HTTPException(
                    409,
                    "План изменён на другом устройстве. Обновите данные и повторите.",
                )
            self.identity.audit(user_id, "plan.update", event_id)
        return self.state(user_id)

    def state(self, user_id):
        with self.db.connect() as conn:
            conflicts = personal(conn, user_id)
            own = [
                dict(row)
                for row in conn.execute(
                    "SELECT event_id,decision,note,visibility,revision,updated_at FROM plans WHERE user_id=?",
                    (user_id,),
                )
            ]
            shared = [
                dict(row)
                for row in conn.execute(
                    "SELECT p.event_id,p.note,u.name FROM plans p JOIN users u ON u.id=p.user_id "
                    "WHERE p.visibility='team' AND p.note<>'' AND p.user_id<>? AND u.active=1",
                    (user_id,),
                )
            ]
            telegram = conn.execute(
                "SELECT chat_id FROM telegram_links WHERE user_id=?", (user_id,)
            ).fetchone()
            devices = [
                dict(row)
                for row in conn.execute(
                    "SELECT name,created_at,last_seen FROM devices WHERE user_id=?",
                    (user_id,),
                )
            ]
        subscription = next(
            (
                s
                for s in self.db.rows("subscribers")
                if telegram and s["chatId"] == telegram["chat_id"]
            ),
            None,
        )
        result = self.db.get_setting("device-result:" + user_id)
        return {
            "calendarStatus": result,
            "plans": own,
            "conflicts": conflicts,
            "teamNotes": shared,
            "telegram": subscription,
            "devices": devices,
        }

    def calendar_entries(self, user_id, *, held=None):
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT e.payload,e.revision catalog_version,p.decision,p.revision,p.calendar_revision,p.updated_at FROM plans p "
                "JOIN entries e ON e.id=p.event_id WHERE p.user_id=?",
                (user_id,),
            ).fetchall()
        records = self.db.get_setting(TEAM_ATTENDANCE, {})
        rows_by_event = {json.loads(row["payload"])["id"]: dict(row) for row in rows}
        # Team assignments belong in the assignee's Google plan only.
        if held is not None:
            with self.db.connect() as conn:
                assigned_rows = conn.execute(
                    "SELECT id,payload,revision FROM entries "
                    "WHERE id NOT IN (SELECT event_id FROM registry_aliases)"
                ).fetchall()
            allowed = {row["id"]: row for row in assigned_rows}
            for event_id, record in records.items():
                if record["status"] != "attending" or user_id not in record["participantIds"]:
                    continue
                event = allowed.get(event_id)
                if event is None:
                    continue
                row = rows_by_event.setdefault(event_id, {
                    "payload": event["payload"], "decision": "going",
                    "revision": 0, "catalog_version": event["revision"], "calendar_revision": 0,
                    "updated_at": record["updatedAt"],
                })
                row["decision"] = "going"
        decisions = decisions_for(self.db, self.identity.config.catalog_year)
        at = now()
        entries = []
        for row in rows_by_event.values():
            entry = Entry.model_validate_json(row["payload"])
            entry = apply_decision(entry, decisions.get(entry.id))
            readiness = decide_event(entry, at)
            if row["decision"] == "saved" or readiness["calendar"] == "skip":
                continue
            if row["decision"] == "going" and readiness["calendar"] == "hold":
                if held is not None:
                    held.add(entry.id)
                    continue
                if readiness["status"] != "stale":
                    continue
            if not entry.start or not entry.end:
                continue
            value = public_entry(entry)
            if entry.isInternal:
                value["sourceUrl"] = ""
                value["registrationUrl"] = ""
            value["teamStatus"] = records.get(entry.id, {}).get("status", "none")
            value["cancelled"] = (
                row["decision"] == "none" or readiness["calendar"] == "remove"
            )
            value["planRevision"] = row["revision"]
            value["calendarSequence"] = max(
                row["catalog_version"], row["calendar_revision"]
            )
            value["planUpdatedAt"] = row["updated_at"]
            entries.append(value)
        return entries

    def google_plan_entries(self, user_id, held):
        entries = self.calendar_entries(user_id, held=held)
        records = self.db.get_setting(team_talks.KEY, {})
        assigned = {}
        for eid, record in records.items():
            talks = [talk for talk in record.get("talks", []) if
                     talk["employeeId"] == user_id and team_talks.trackable(talk)]
            if talks:
                assigned[eid] = talks
        if not assigned:
            return entries
        at = now()
        with self.db.connect() as conn:
            aliases = {row[0] for row in conn.execute("SELECT event_id FROM registry_aliases")}
            decisions = decisions_for(self.db, self.identity.config.catalog_year)
            for item in self.db.rows("entries"):
                eid = item["id"]
                if eid not in assigned or eid in aliases:
                    continue
                event = apply_decision(Entry.model_validate(item), decisions.get(eid))
                for talk in assigned[eid]:
                    slot = team_talks.calendar_slot(event, talk, at, held)
                    if slot:
                        entries.append(slot)
        return entries

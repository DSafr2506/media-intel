import json
from typing import Literal
from pydantic import BaseModel, Field
from fastapi import HTTPException
from backend.app.catalog import Entry, public_entry, verification
from .identity import stamp, now
from .catalog_window import catalog_event


class PlanInput(BaseModel):
    decision: Literal["saved", "going", "none"] = "saved"
    note: str = Field(default="", max_length=4000)
    visibility: Literal["private", "team"] = "private"
    revision: int = Field(default=0, ge=0)


class Planning:
    def __init__(self, storage, identity):
        self.db, self.identity = storage, identity

    def entries(self):
        at = now()
        return [
            Entry.model_validate(row)
            for row in self.db.rows("entries")
            if not row.get("isDemo")
            and catalog_event(
                Entry.model_validate(row), at, self.identity.config.catalog_year
            )
        ]

    def put(self, user_id, event_id, value):
        with self.db.connect() as conn:
            record = conn.execute(
                "SELECT payload FROM entries WHERE id=?", (event_id,)
            ).fetchone()
            if not record or json.loads(record["payload"]).get("isDemo"):
                raise HTTPException(404, "Мероприятие не найдено")
            calendar_revision = self.db.next_version(conn)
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
            "teamNotes": shared,
            "telegram": subscription,
            "devices": devices,
        }

    def calendar_entries(self, user_id):
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT e.payload,e.revision catalog_version,p.decision,p.revision,p.calendar_revision,p.updated_at FROM plans p "
                "JOIN entries e ON e.id=p.event_id WHERE p.user_id=?",
                (user_id,),
            ).fetchall()
        entries = []
        for row in rows:
            entry = Entry.model_validate_json(row["payload"])
            if entry.isDemo or not entry.start or not entry.end:
                continue
            # Saved bookmarks do not reserve calendar time. Explicit removals are tombstones.
            if row["decision"] == "saved":
                continue
            if row["decision"] == "going" and verification(entry)[0] not in (
                "verified",
                "stale",
                "cancelled",
            ):
                continue
            value = public_entry(entry)
            value["cancelled"] = (
                row["decision"] == "none" or entry.status == "cancelled"
            )
            value["planRevision"] = row["revision"]
            value["calendarSequence"] = max(
                row["catalog_version"], row["calendar_revision"]
            )
            value["planUpdatedAt"] = row["updated_at"]
            entries.append(value)
        return entries

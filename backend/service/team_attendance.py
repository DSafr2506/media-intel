"""Team attendance records, independent of anyone's personal plan."""

from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .identity import stamp

KEY = "team-attendance"
Status = Literal["none", "review", "attending"]
LABELS = {"review": "На согласовании", "attending": "Участвуем"}


class AttendanceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Status
    participantIds: list[str] = Field(max_length=10)
    revision: int = Field(ge=0)


def members(conn):
    return {
        row[0]: row[1]
        for row in conn.execute("SELECT id,name FROM users WHERE active=1 ORDER BY name,id")
    }


def view(record, users, uid):
    participants = [
        {"id": item, "name": users[item]}
        for item in record.get("participantIds", [])
        if item in users
    ]
    return dict(
        status=record.get("status", "none"),
        participants=participants,
        assigned=any(p["id"] == uid for p in participants),
        revision=record.get("revision", 0),
    )


def update(planning, event_id, actor, value):
    if actor["role"] not in ("admin", "editor"):
        raise HTTPException(403, "Командное участие меняет редактор.")
    db = planning.db
    with db.connect() as conn:
        db.lock(conn, 20261230)
        event = next((e for e in planning.entries(include_undated=True) if e.id == event_id), None)
        if not event or event.status == "cancelled":
            raise HTTPException(404, "Мероприятие недоступно.")
        users = members(conn)
        ids = sorted(set(value.participantIds))
        if not set(ids) <= users.keys():
            raise HTTPException(422, "Выберите активных участников команды.")
        records = db.get_setting(KEY, {})
        old = records.get(event_id, {})
        if old.get("revision", 0) != value.revision:
            raise HTTPException(409, "Карточку изменили. Откройте её заново.")
        if old.get("status", "none") == value.status and old.get("participantIds", []) == ids:
            return view(old, users, actor["id"])
        record = dict(status=value.status, participantIds=ids, revision=value.revision + 1, updatedAt=stamp())
        records[event_id] = record
        db.setting(KEY, records)
        planning.identity.audit(actor["id"], "team.attendance", event_id)
        return view(record, users, actor["id"])

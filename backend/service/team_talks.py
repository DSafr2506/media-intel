"""Staff speaking roles, independent of personal and team attendance."""

import json
from collections import defaultdict
from datetime import timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from backend.app.catalog import MSK, parse_time
from .event_decision import decide_event
from .identity import digest, now
from .participant_notifications import queue_participant_changes
from .registry import normalize
from .team_attendance import members

KEY = "team-talks"
MAX_TALKS = 30


class Talk(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    employeeId: str | None = Field(default=None, min_length=1, max_length=128)
    employeeName: str | None = Field(default=None, min_length=1, max_length=100)
    role: Literal["speaker", "panelist", "moderator"]
    title: str = Field(min_length=1, max_length=200)
    status: Literal["review", "confirmed"]
    startsAt: AwareDatetime | None = None
    slotId: str | None = Field(default=None, pattern=r"^talk-[a-f0-9]{64}$")

    @model_validator(mode="after")
    def employee(self):
        if (self.employeeId is None) == (self.employeeName is None):
            raise ValueError("Укажите сотрудника из списка или введите имя.")
        return self


class TalksInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=0)
    talks: list[Talk] = Field(max_length=MAX_TALKS)


def payload(talk):
    excluded = {"employeeName"} if talk.employeeId else set()
    if talk.startsAt is None:
        excluded.add("startsAt")
    if talk.slotId is None:
        excluded.add("slotId")
    return talk.model_dump(mode="json", exclude=excluded)


def identity_key(talk):
    return (talk["employeeId"], normalize(talk.get("employeeName") or ""),
            talk["role"], normalize(talk["title"]))


def slot_id(event_id, talk):
    return talk.get("slotId") or "talk-" + digest(json.dumps([event_id, identity_key(talk)]))


def source_name(talk, users):
    return talk.get("sourceName") or (users.get(talk["employeeId"]) if talk["employeeId"] else talk["employeeName"])


def trackable(talk):
    return bool(talk["employeeId"] and talk["status"] == "confirmed" and talk.get("startsAt"))


def format_time(value, event):
    zone = ZoneInfo(event.eventZone) if event.eventZone else MSK
    name = "МСК" if zone == MSK else event.eventZone
    return parse_time(value).astimezone(zone).strftime("%d.%m.%Y %H:%M") + " " + name


def queue_moves(db, conn, event, old_event, before, record):
    at = now()
    if decide_event(event, at)["calendar"] != "sync":
        return set()
    old_slots = {slot_id(event.id, talk): talk for talk in before if trackable(talk)}
    moved = defaultdict(list)
    for talk in record["talks"]:
        old = old_slots.get(talk["slotId"])
        if not old or not trackable(talk) or old["employeeId"] != talk["employeeId"]:
            continue
        start = parse_time(talk["startsAt"])
        if not max(at, parse_time(event.start)) <= start < parse_time(event.end):
            continue
        if parse_time(old["startsAt"]) != start:
            moved[talk["employeeId"]].append(
                f"«{talk['title']}»\nБыло {format_time(old['startsAt'], old_event)}\nСтало {format_time(talk['startsAt'], event)}"
            )
    messages = {}
    for uid, lines in moved.items():
        extra = f"\nЕщё изменилось выступлений — {len(lines) - 5}." if len(lines) > 5 else ""
        messages[uid] = f"Перенос выступления\n{event.title[:250]}\n\n" + "\n\n".join(lines[:5]) + extra
    queue_participant_changes(db, conn, f"talk:{event.id}:{record['revision']}", messages)
    return set(messages)


def set_record(db, conn, records, event, talks, *, old_event=None):
    previous = records.get(event.id, {})
    record = {
        "revision": previous.get("revision", 0) + 1,
        "talks": [{**talk, "slotId": slot_id(event.id, talk)} for talk in talks],
    }
    recipients = queue_moves(db, conn, event, old_event or event, previous.get("talks", []), record)
    records[event.id] = record
    return record, recipients


def view(record, users, uid, event_id, sync=None):
    return {
        "revision": record.get("revision", 0),
        "talks": [
            {
                **talk,
                "slotId": slot_id(event_id, talk),
                "employeeName": users[talk["employeeId"]] if talk["employeeId"] else talk["employeeName"],
                "mine": talk["employeeId"] == uid,
                **({"googleSync": sync[slot_id(event_id, talk)]}
                   if sync and talk["employeeId"] == uid and slot_id(event_id, talk) in sync else {}),
            }
            for talk in record.get("talks", [])
            if not talk["employeeId"] or talk["employeeId"] in users
        ],
    }


def update(planning, event_id, actor, value):
    db = planning.db
    with db.connect() as conn:
        db.lock(conn, 20261211)
        event = next((e for e in planning.entries(include_undated=True) if e.id == event_id), None)
        if not event or event.status == "cancelled" or event.isDemo:
            raise HTTPException(404, "Мероприятие недоступно для редактирования выступлений.")
        users = members(conn)
        talks = [payload(talk) for talk in value.talks]
        keys = {identity_key(talk) for talk in talks}
        if len(keys) != len(value.talks):
            raise HTTPException(422, "Одинаковое выступление сотрудника указано дважды.")
        if any(talk.employeeId and talk.employeeId not in users for talk in value.talks):
            raise HTTPException(422, "Выберите сотрудника из активных участников команды.")
        records = db.get_setting(KEY, {})
        old = records.get(event_id, {})
        if old.get("revision", 0) != value.revision:
            raise HTTPException(409, "Выступления уже изменились. Откройте редактирование заново.")
        previous = old.get("talks", [])
        known_ids = {slot_id(event_id, talk): talk for talk in previous}
        known_by_key = {identity_key(talk): slot_id(event_id, talk) for talk in previous}
        if any(talk.get("slotId") and talk["slotId"] not in known_ids for talk in talks):
            raise HTTPException(422, "Выступление не принадлежит этому мероприятию.")
        for talk in talks:
            talk["slotId"] = talk.get("slotId") or known_by_key.get(identity_key(talk)) or slot_id(event_id, talk)
            prior = known_ids.get(talk["slotId"])
            if prior and talk["employeeId"] and prior["employeeId"] in (None, talk["employeeId"]):
                name = prior.get("sourceName") or prior.get("employeeName")
                if name:
                    talk["sourceName"] = name
        if len({talk["slotId"] for talk in talks}) != len(talks):
            raise HTTPException(422, "Одно выступление нельзя сохранить дважды.")
        if talks == [{**talk, "slotId": slot_id(event_id, talk)} for talk in previous]:
            return view(old, users, actor["id"], event_id)
        record, _ = set_record(db, conn, records, event, talks)
        db.setting(KEY, records)
        planning.identity.audit(actor["id"], "team.talks", event_id)
        return view(record, users, actor["id"], event_id)


def calendar_slot(event, talk, at, held):
    decision = decide_event(event, at)["calendar"]
    key = slot_id(event.id, talk)
    if decision == "hold":
        held.add(key)
        return None
    if decision != "sync":
        return None
    start = parse_time(talk["startsAt"])
    end = min(start + timedelta(minutes=30), parse_time(event.end))
    if start < parse_time(event.start) or start >= end or end <= at:
        held.add(key)
        return None
    return {
        "id": key, "title": f"Выступление — {talk['title']}",
        "talkEvent": event.title, "address": event.address, "start": start.isoformat(),
        "end": end.isoformat(), "transparent": True,
    }

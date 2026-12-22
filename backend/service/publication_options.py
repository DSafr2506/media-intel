"""Public selection criteria and private user presets."""

import json
import re
from datetime import date, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from backend.app.deadlines import deadline_info
from backend.app.config import ROOT
from backend.app.catalog import MSK, parse_time, verification

from .identity import identifier, stamp
from .overview import period_bounds

Topic = Literal[
    "ai", "recsys", "it", "startups", "marketing", "media", "business", "science"
]
Section = Literal[
    "greeting",
    "count",
    "date",
    "place",
    "summary",
    "benefit",
    "topics",
    "speakers",
    "audience",
    "price",
    "deadline",
    "links",
    "calendar",
    "cta",
    "service",
    "tags",
]


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service: Literal["conference", "summit", "local", "all"]
    start: date
    end: date
    geography: Literal["all", "moscow", "spb", "both", "russia", "abroad", "unknown", "online"] = (
        "all"
    )
    topics: list[Topic] = Field(default_factory=list, max_length=8)
    cost: Literal["all", "free", "paid"] = "all"
    attendance: Literal["all", "offline", "online", "hybrid"] = "all"
    order: Literal["date", "popular", "relevance"] = "date"
    limit: Literal[0, 1, 3, 5, 10] = 0
    excludePublished: bool = False
    newOnly: bool = False
    deadlines: bool = False
    overlaps: Literal["allow", "warn", "avoid"] = "warn"
    style: Literal["team", "business", "friendly", "neutral", "engaging"] = "team"
    format: Literal[
        "short",
        "standard",
        "extended",
        "single",
        "reminder",
        "recommend",
        "weekly",
        "quarter",
    ] = "standard"
    channel: Literal["telegram", "chat", "email", "portal", "manager"] = "chat"
    language: Literal["ru", "en"] = "ru"
    sections: list[Section] = Field(
        default_factory=lambda: [
            "greeting",
            "count",
            "date",
            "place",
            "summary",
            "price",
            "deadline",
            "links",
            "cta",
            "service",
        ],
        max_length=16,
    )
    verifiedOnly: bool = False
    emoji: bool = True
    variant: Literal[0, 1, 2] = 0


class Publication(Options):
    ids: list[str] = Field(min_length=1, max_length=500)
    opening: str = Field(default="", max_length=500)
    closing: str = Field(default="", max_length=500)


class Template(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=70)
    period: Literal["week", "fortnight", "month", "quarter", "year", "custom"]
    options: Options


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")
    choice: Publication
    signature: str = Field(min_length=64, max_length=64)
    published: bool = False


def periods(at, year):
    start, conference, local = period_bounds(at, year)
    return dict(
        start=start,
        conference=conference - timedelta(days=1),
        local=local - timedelta(days=1),
        limit=date(year, 12, 31),
    )


def days(entry):
    zone = ZoneInfo(entry.eventZone) if entry.eventZone else MSK
    return (
        parse_time(entry.start).astimezone(zone).date(),
        (parse_time(entry.end) - timedelta(microseconds=1)).astimezone(zone).date(),
    )


COUNTRIES = json.loads((ROOT / "frontend/src/data/geography.json").read_text())


def region(e, registry_country=""):
    country = " ".join((e.country.strip() or registry_country).casefold().split())
    if country in COUNTRIES["unknown"]:
        return "russia" if e.city in ("moscow", "spb") else "unknown"
    if country in COUNTRIES["russia"]:
        return "russia"
    return "unknown" if e.city in ("moscow", "spb") else "abroad"


def matches(e, opt, at, registry_country=""):
    if e.isDemo or (e.end and parse_time(e.end) <= at):
        return False
    if (
        opt.verifiedOnly
        and verification(e, at)[0] != "verified"
        and not e.evidence.get("manualConfirmedBy")
    ):
        return False
    if opt.service == "summit":
        if e.service != "conference" or not (
            e.eventType == "summit" or re.search(r"\b(summit|саммит)\b", e.title, re.I)
        ):
            return False
    elif opt.service != "all" and e.service != opt.service:
        return False
    if e.start and e.end:
        start, end = days(e)
        if start > opt.end or end < opt.start:
            return False
    mode = e.attendanceMode or ("online" if e.city == "online" else "")
    if opt.attendance != "all" and mode != opt.attendance:
        return False
    area = region(e, registry_country)
    if not dict(
        all=True,
        moscow=e.city == "moscow",
        spb=e.city == "spb",
        both=e.city in ("moscow", "spb"),
        russia=area == "russia",
        abroad=area == "abroad",
        unknown=area == "unknown",
        online=mode in ("online", "hybrid"),
    )[opt.geography]:
        return False
    if opt.topics and not set(opt.topics).intersection(e.topics):
        return False
    price = e.price.casefold().strip()
    if opt.cost != "all":
        if re.fullmatch(
            r"(?:бесплатно|free|0(?:[.,]00)?(?:\s*(?:₽|руб\.?|rub|usd|eur))?)", price
        ):
            cost = "free"
        elif re.fullmatch(
            r"(?:от\s*)?[$€₽]?[1-9][\d\s.,]*(?:₽|руб\.?|rub|usd|eur|[$€])?", price
        ):
            cost = "paid"
        else:
            return False
        if cost != opt.cost:
            return False
    if opt.deadlines or opt.format == "reminder":
        info = deadline_info(e, at)
        return bool(info and not info["closed"] and 0 <= info["days"] <= 7
                    and verification(e, at)[0] == "verified")
    return True


def library(db, uid):
    return db.get_setting(
        "publications:" + uid, {"templates": [], "history": [], "published": {}}
    )


def mutate(db, uid, *, template=None, remove=None, record=None):
    with db.connect() as conn:
        db.lock(conn, 20261218)
        data = library(db, uid)
        if template:
            name = template.name.strip()
            if not name:
                raise HTTPException(422, "Укажите название шаблона")
            rows = data["templates"]
            if any(t["name"].casefold() == name.casefold() for t in rows):
                raise HTTPException(409, "Шаблон с таким названием уже есть")
            if len(rows) >= 30:
                raise HTTPException(
                    422, "Сохранено 30 шаблонов. Удалите ненужный шаблон."
                )
            rows.insert(
                0,
                {**template.model_dump(mode="json"), "id": identifier(), "name": name},
            )
        if remove:
            data["templates"] = [t for t in data["templates"] if t["id"] != remove]
        if record:
            history = data["history"]
            old = next(
                (v for v in history if v["signature"] == record["signature"]), None
            )
            if old and (old["published"] or not record["published"]):
                return data
            if old:
                history.remove(old)
            history.insert(0, dict(record, at=stamp()))
            del history[50:]
            if record["published"]:
                for eid in record["choice"]["ids"]:
                    data["published"][eid] = history[0]["at"]
        db.setting("publications:" + uid, data)
        return data


def metrics(db, options, at):
    popular = {}
    recent = set()
    if db is not None:
        with db.connect() as conn:
            if options.order == "popular":
                popular = {
                    r[0]: r[1]
                    for r in conn.execute(
                        "SELECT event_id,COUNT(*) FROM plans JOIN users ON users.id=plans.user_id WHERE visibility='team' AND decision IN ('going','saved') AND active=1 GROUP BY event_id"
                    )
                }
            if options.newOnly:
                first = {}
                for row in conn.execute(
                    "SELECT event_id,observed_at,payload FROM event_revisions ORDER BY observed_at"
                ):
                    if row[0] not in first:
                        item = json.loads(row[2])
                        if (
                            item.get("sourceOfficial")
                            and item.get("status") == "active"
                        ):
                            first[row[0]] = parse_time(row[1])
                recent = {
                    k for k, v in first.items() if at - timedelta(days=7) <= v <= at
                }
    return popular, recent

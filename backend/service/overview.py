"""A catalog-based management overview, independent of personal participation."""

import calendar
from datetime import datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo
from pydantic import BaseModel, Field
from fastapi import HTTPException
from backend.app.deadlines import deadline_label, due_at
from backend.app.catalog import MSK, CITIES, parse_time, public_entry, verification
from .identity import now
from .catalog_window import catalog_event
from .event_decision import decide_event


class OverviewPreferences(BaseModel):
    cities: list[Literal["moscow", "spb", "online"]] = Field(
        default_factory=lambda: ["moscow", "spb"], min_length=1, max_length=3
    )
    topics: list[
        Literal[
            "ai",
            "recsys",
            "it",
            "startups",
            "marketing",
            "media",
            "business",
            "science",
        ]
    ] = Field(default_factory=list, max_length=8)
    revision: int = Field(default=0, ge=0)


def add_months(day, months):
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    return day.replace(
        year=year,
        month=month + 1,
        day=min(day.day, calendar.monthrange(year, month + 1)[1]),
    )


def period_bounds(at, year=None):
    day = at.astimezone(MSK).date()
    year = year if year is not None else day.year
    day = max(day, day.replace(year=year, month=1, day=1))
    limit = day.replace(year=year + 1, month=1, day=1)
    day = min(day, limit - timedelta(days=1))
    return day, min(add_months(day, 3), limit), min(day + timedelta(days=14), limit)


def clean(value, limit):
    value = " ".join(str(value).split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def display_date(entry):
    zone = ZoneInfo(entry.eventZone) if entry.eventZone else MSK
    label = entry.eventZone if zone != MSK else "МСК"
    start, end = (
        parse_time(entry.start).astimezone(zone),
        parse_time(entry.end).astimezone(zone),
    )
    last = end - timedelta(microseconds=1)
    if entry.allDay:
        return (
            f"{start:%d.%m.%Y}"
            if start.date() == last.date()
            else f"{start:%d.%m.%Y}–{last:%d.%m.%Y}"
        ) + " · весь день"
    if start.date() == last.date():
        return f"{start:%d.%m.%Y} · {start:%H:%M}–{end:%H:%M} {label}"
    return f"{start:%d.%m.%Y %H:%M} — {end:%d.%m.%Y %H:%M} {label}"


def event_block(entry, at=None):
    city = CITIES.get(entry.city, entry.cityLabel or "Город уточняется")
    lines = [
        clean(entry.title, 180),
        display_date(entry),
        clean(city + " · " + (entry.address or "Онлайн"), 220),
    ]
    if entry.registrationDeadline:
        lines.append("Регистрация завершена" if at and due_at(entry) <= at else "Регистрация до " + deadline_label(entry))
    for label, url in [
        ("Источник", entry.sourceUrl),
        ("Регистрация", entry.registrationUrl),
    ]:
        if url and (label != "Регистрация" or url != entry.sourceUrl):
            if len(url.encode("utf-16-le")) // 2 <= (
                1400 if label == "Источник" else 800
            ) and not any(c in url for c in "\r\n"):
                lines.append(label + ": " + url)
            else:
                lines.append(label + ": ссылка доступна в карточке Media Intel")
    return "\n".join(lines)


def message_parts(blocks, as_of):
    # Cards are atomic. Reserve room for the part number, even with UTF-16 emoji.
    parts, current = [], ""
    for block in blocks:
        candidate = current + "\n\n" + block if current else block
        if len(candidate.encode("utf-16-le")) // 2 > 3300 and current:
            parts.append(current)
            current = block
        else:
            current = candidate
    if current:
        parts.append(current)
    return [
        f"Обзор мероприятий · {as_of:%d.%m.%Y} · {i + 1}/{len(parts)}\n\n{part}"
        for i, part in enumerate(parts)
    ]


def build_overview(entries, preferences, at=None, year=None):
    at = at or now()
    start, conference_end, event_end = period_bounds(at, year)
    begin = datetime.combine(start, time.min, MSK)
    ends = {
        "conference": datetime.combine(conference_end, time.min, MSK),
        "local": datetime.combine(event_end, time.min, MSK),
    }
    selected = {"conference": [], "local": []}
    held, undated = 0, 0
    for entry in entries:
        if not catalog_event(entry, at, year):
            continue
        if entry.isDemo or (
            preferences.topics
            and not set(entry.topics).intersection(preferences.topics)
        ):
            continue
        # Conferences are not limited to Moscow/SPb; local events follow city filters.
        if entry.service == "local" and entry.city not in preferences.cities:
            continue
        if not entry.start or not entry.end:
            if entry.status not in ("cancelled",):
                undated += 1
            continue
        if parse_time(entry.start) >= ends[entry.service] or parse_time(
            entry.end
        ) <= max(begin, at):
            continue
        status, _ = verification(entry, at)
        if status == "verified":
            selected[entry.service].append(entry)
        elif status != "cancelled":
            held += 1
    for values in selected.values():
        values.sort(key=lambda e: (parse_time(e.start), e.title, e.id))
    blocks = [
        "Коллеги, собрали ближайшие профессиональные мероприятия.\n"
        "Конференции — на следующие три месяца, ивенты — на ближайшие две недели.\n"
        "Включены сведения, прошедшие проверку по первоисточникам. Участие каждый выбирает отдельно."
    ]
    for service, title, end in [
        ("conference", "Конференции · следующие три месяца", conference_end),
        ("local", "Ивенты · ближайшие две недели", event_end),
    ]:
        heading = f"{title}\n{start:%d.%m.%Y}–{end - timedelta(days=1):%d.%m.%Y}"
        cards = [event_block(e, at) for e in selected[service]]
        blocks.append(
            heading
            + "\n\n"
            + (
                cards[0]
                if cards
                else "Проверенных мероприятий на этот период пока нет."
            )
        )
        blocks.extend(cards[1:])
    if held or undated:
        blocks.append(
            f"Не включены: {held} записей на перепроверке в выбранном периоде; {undated} записей без точных дат. Подборка может быть неполной."
        )
    parts = message_parts(blocks, start)
    return {
        "year": start.year,
        "asOf": at.isoformat(),
        "conferenceStart": start.isoformat(),
        "conferenceEnd": (conference_end - timedelta(days=1)).isoformat(),
        "eventStart": start.isoformat(),
        "eventEnd": (event_end - timedelta(days=1)).isoformat(),
        "conferenceCount": len(selected["conference"]),
        "eventCount": len(selected["local"]),
        "heldCount": held,
        "undatedCount": undated,
        "parts": parts,
        "text": "\n\n".join(blocks),
        "conferences": [public_entry(e, at) for e in selected["conference"]],
        "events": [public_entry(e, at) for e in selected["local"]],
    }


class Overview:
    def __init__(self, storage, planning):
        self.db, self.planning = storage, planning

    def preferences(self, user_id):
        value = self.db.get_setting("overview:" + user_id)
        return (
            OverviewPreferences.model_validate(value)
            if value
            else OverviewPreferences()
        )

    def save(self, user_id, value):
        with self.db.connect() as conn:
            self.db.lock(conn, 20261217)
            if self.preferences(user_id).revision != value.revision:
                raise HTTPException(
                    409, "Настройки изменились на другом устройстве. Обновите обзор."
                )
            saved = value.model_copy(update={"revision": value.revision + 1})
            self.db.setting("overview:" + user_id, saved.model_dump())
        return self.preview(user_id)

    def preview(self, user_id, at=None):
        preferences = self.preferences(user_id)
        return {
            **build_overview(
                self.planning.entries(),
                preferences,
                at,
                self.planning.identity.config.catalog_year,
            ),
            "preferences": preferences.model_dump(),
        }

    def calendar_entries(self, user_id, at=None, *, held=None):
        at = at or now()
        selected = self.preview(user_id, at)
        if held is not None:
            # Losing confidence in an existing date is not a cancellation.
            for entry in self.planning.entries(include_undated=True):
                decision = decide_event(entry, at)
                if decision["source"] == "public" and decision["calendar"] == "hold":
                    held.add(entry.id)
        with self.db.connect() as conn:
            versions = {
                r["id"]: r["revision"]
                for r in conn.execute("SELECT id,revision FROM entries")
            }
        return [
            {
                **entry,
                "cancelled": False,
                "transparent": True,
                "planUpdatedAt": entry["checkedAt"],
                "calendarSequence": versions[entry["id"]],
            }
            for entry in selected["conferences"] + selected["events"]
        ]

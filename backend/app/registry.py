import json
from datetime import datetime, timedelta
from .catalog import Entry, MSK
from .config import ROOT


def load_registry():
    source = json.loads((ROOT / "frontend/src/data/registry.json").read_text())
    if not source.get("loaded") or not source["editions"]:
        raise ValueError("Missing conference registry")
    return source


def import_registry(db):
    source = load_registry()
    existing = {e["id"] for e in db.rows("entries")}
    for raw in source["editions"]:
        if raw["id"] not in existing:
            entry = registry_entry(raw)
            db.put("entries", entry.id, entry.model_dump())


def registry_entry(raw):
    months = {
        name: n
        for n, name in enumerate(
            [
                "январь",
                "февраль",
                "март",
                "апрель",
                "май",
                "июнь",
                "июль",
                "август",
                "сентябрь",
                "октябрь",
                "ноябрь",
                "декабрь",
            ],
            1,
        )
    }
    import re

    start = end = None
    match = re.fullmatch(r"(\d{1,2})(?:\s*[-–]\s*(\d{1,2}))?", raw["dateRaw"].strip())
    month = months.get(raw.get("month", "").lower())
    if match and month:
        try:
            start_date = datetime(int(raw["year"]), month, int(match[1]), tzinfo=MSK)
            end_date = datetime(
                int(raw["year"]), month, int(match[2] or match[1]), tzinfo=MSK
            ) + timedelta(days=1)
            if end_date > start_date:
                start, end = start_date.isoformat(), end_date.isoformat()
        except ValueError:
            pass
    city_raw = raw.get("city", "")
    city = {"москва": "moscow", "санкт-петербург": "spb", "онлайн": "online"}.get(
        city_raw.lower(), "other"
    )
    return Entry(
        id=raw["id"],
        service="conference",
        title=raw["title"],
        eventType="conference",
        city=city,
        cityLabel=city_raw,
        start=start,
        end=end,
        allDay=True,
        sourceUrl=raw.get("website") or "",
        status="pending",
        description=raw.get("description") or "",
        price=raw.get("priceRaw") or "Стоимость уточняется",
    )

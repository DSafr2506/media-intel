"""Attendee registration only. A calendar date never implies a closing hour."""

import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .catalog import MSK, parse_time

MONTHS = {
    key: i
    for names in (
        "jan feb mar apr may jun jul aug sep oct nov dec",
        "янв фев мар апр мая июн июл авг сен окт ноя дек",
    )
    for i, key in enumerate(names.split(), 1)
}
MONTH = (
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|"
    r"января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря"
)
CLOSE = re.compile(
    r"\b(?:регистрация(?: участников| на мероприятие)? (?:открыта до|продлена до|до|закрывается|закроется|завершится|завершается)|"
    r"(?:окончание|завершение|дедлайн) регистрации(?: участников)?|зарегистрироваться можно до|"
    r"(?:attendee )?registration (?:closes|ends|deadline|until|extended to)|register by)"
    r"\s*(?:[:—–-]\s*)?(?:(?:on|is|до) )?"
    rf"(?P<day>20\d\d-\d\d-\d\d|\d{{1,2}}\.\d{{1,2}}\.20\d\d|"
    rf"(?:\d{{1,2}} (?:{MONTH})|(?:{MONTH}) \d{{1,2}}),? 20\d\d)(?!\d)"
    r"(?: г(?:ода|\.)?(?!\w))?(?:[, ]*(?:T|в |at )?(?P<clock>\d{1,2}:\d\d)"
    r"(?:\s*(?P<ampm>am|pm)\b)?(?:\s*(?P<zone>МСК\b|MSK\b|UTC\b|GMT\b|Z\b|[+-]\d\d:\d\d))?)?",
    re.I,
)
EXCLUDED = re.compile(
    r"early[ -]?bird|скидк|льготн|ранн[яе]|тариф|discount|speaker|author|paper|submission|"
    r"спикер|докладчик|автор|подач[аи]|волонт[её]р|пресс[ыа]|экспонент|sponsor|workshop|"
    r"мастер-класс|не позднее подачи|не закрывается|не завершится|\b(?:not|no|не)\b",
    re.I,
)


def parse_day(raw):
    if "-" in raw:
        return date.fromisoformat(raw)
    if "." in raw:
        return datetime.strptime(raw, "%d.%m.%Y").date()
    a, b, year = raw.replace(",", "").split()
    day, month = (a, b) if a.isdigit() else (b, a)
    return date(int(year), MONTHS[month.lower()[:3]], int(day))


def extract_deadline(texts, start, zone, *, through=None):
    """Only call with official, edition-scoped text. Preserve the actual quote."""
    if not start:
        return None, {}
    local = ZoneInfo(zone) if zone else MSK
    opening = date.fromisoformat(start) if len(start) == 10 else parse_time(start).astimezone(local).date()
    closing = date.fromisoformat(through) if through else opening
    found = {}
    for text in texts:
        text = " ".join(text.split())
        for match in CLOSE.finditer(text):
            prefix = re.split(
                r"[.;!?]", text[max(0, match.start() - 65) : match.start()]
            )[-1]
            suffix = text[match.end() : match.end() + 42]
            if EXCLUDED.search(prefix + match[0] + re.split(r"[.;!?]", suffix)[0]):
                continue
            try:
                day = parse_day(match["day"])
                if day > closing or (opening - day).days > 366:
                    continue
                value = day.isoformat()
                if match["clock"]:
                    tz = (match["zone"] or "").upper()
                    # Never silently interpret an unsupported time zone as venue time.
                    if re.match(
                        r"\s*(?:[+-]\d|\(?[A-Z]{2,6}\b|:\d|[a-z]+/[a-z]+)", suffix
                    ):
                        continue
                    if not tz and not zone:
                        continue
                    clock = datetime.strptime(
                        match["clock"] + (match["ampm"] or ""),
                        "%I:%M%p" if match["ampm"] else "%H:%M",
                    ).time()
                    if tz.startswith(("+", "-")):
                        stamp = datetime.fromisoformat(f"{day}T{clock}{tz}")
                    else:
                        offset = (
                            MSK
                            if tz in ("МСК", "MSK")
                            else timezone.utc
                            if tz
                            else local
                        )
                        stamp = datetime.combine(day, clock, offset)
                        if stamp.utcoffset() != stamp.replace(fold=1).utcoffset():
                            continue
                    value = stamp.isoformat()
                found[value] = match[0]
            except (KeyError, ValueError, OverflowError):
                continue
    if len(found) == 1:
        value, quote = next(iter(found.items()))
        return value, {"registrationDeadline": quote}
    if found:
        return None, {"deadlineConflict": " · ".join(sorted(found)[:4])}
    return None, {}


def due_at(entry):
    raw = entry.registrationDeadline
    if len(raw) != 10:
        return parse_time(raw)
    # Exclusive boundary for sorting and expiry only. Never displayed as source time.
    day = date.fromisoformat(raw)
    return datetime.combine(
        day + timedelta(days=1),
        datetime.min.time(),
        ZoneInfo(entry.eventZone) if entry.eventZone else MSK,
    )


def deadline_label(entry):
    if len(entry.registrationDeadline) == 10:
        return date.fromisoformat(entry.registrationDeadline).strftime("%d.%m.%Y")
    return due_at(entry).astimezone(MSK).strftime("%d.%m.%Y %H:%M МСК")


def deadline_info(entry, at):
    if not entry.registrationDeadline or entry.status != "active":
        return None
    precise = len(entry.registrationDeadline) != 10
    due = due_at(entry)
    zone = MSK if precise or not entry.eventZone else ZoneInfo(entry.eventZone)
    day = (
        due.astimezone(zone).date()
        if precise
        else date.fromisoformat(entry.registrationDeadline)
    )
    return dict(
        label=deadline_label(entry),
        precise=precise,
        closed=due <= at,
        days=(day - at.astimezone(zone).date()).days,
        sort=due.timestamp(),
    )

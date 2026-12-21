"""Reproducible registry decisions, separate from the original entries and user plans."""

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.app.catalog import parse_time
from .conference_fields import (
    AnnouncementPage, deadline_result, field, official_excerpt, registration_snapshot, unavailable,
)
from .discovery import title_pattern
from .discovery_jobs import job_key, results
from .documents import read_snapshot
from .extraction import (
    direct_facts,
    explicit_dates,
    excerpts,
    matching,
    validate,
    FIELDS,
    MONTH,
    WRITTEN_DATE,
    DEADLINE,
    NON_EVENT,
)
from .extraction_jobs import current_results
from .identity import digest, now
from .models import TextPage
from .organizers import ORGANIZERS, layout_evidence
from .registry import discovery_inputs, identity, normalize, source_key, match_key

VERSION = "verification-5"
DATE_CONFLICT = "В тексте указаны разные даты выпуска"
# Reviewed page identities only. No dates or venues are taken from these profiles.
PROFILES = {
    "https://events.linuxfoundation.org/kubecon-cloudnativecon-europe/": "The Linux Foundation",
    "https://interforums.ru/pm27/home": "InterForum ( ООО Интер Форум )",
    "https://interforums.ru/pr27/home": "InterForum ( ООО Интер Форум )",
}
# Aliases validate the city/country pair independently of the model. Additional
# cities can be configured explicitly on the administrator-approved source.
PLACES = (
    (("москва", "moscow"), ("россия", "ru", "russia"), "Europe/Moscow"),
    (
        ("санкт-петербург", "saint petersburg", "st. petersburg"),
        ("россия", "ru", "russia"),
        "Europe/Moscow",
    ),
    (("барселона", "barcelona"), ("es", "spain", "испания", "españa"), "Europe/Madrid"),
    (
        ("лондон", "london"),
        ("gb", "uk", "united kingdom", "великобритания"),
        "Europe/London",
    ),
    (("сингапур", "singapore"), ("singapore", "sg", "сингапур"), "Asia/Singapore"),
    (("алматы", "almaty"), ("kz", "казахстан", "kazakhstan"), "Asia/Almaty"),
    (
        ("макао", "macau", "macao"),
        ("mo", "китай (макао)", "macao", "macau"),
        "Asia/Macau",
    ),
    (("ханчжоу", "hangzhou"), ("cn", "china", "китай"), "Asia/Shanghai"),
    (
        ("сиэтл", "seattle"),
        ("us", "usa", "сша", "united states"),
        "America/Los_Angeles",
    ),
)
MODES = {
    "OfflineEventAttendanceMode": "offline",
    "OnlineEventAttendanceMode": "online",
    "MixedEventAttendanceMode": "hybrid",
}


def approved(url, sources):
    key = source_key(url)
    if not key:
        return {}
    profile = next((v for k, v in PROFILES.items() if source_key(k) == key), "")
    for row in sources:
        if source_key(row["url"]) == key:
            if (
                not row.get("enabled", True)
                or not row.get("official")
                or row.get("service") != "conference"
            ):
                return {}
            reviewed = ORGANIZERS.get(url)
            return {
                **row,
                "organizer": row.get("organizer")
                or profile
                or (reviewed[0] if reviewed else ""),
            }
    return {"organizer": profile} if profile else {}


def local_span(start, end, zone_name):
    zone = ZoneInfo(zone_name)
    day_only = bool(re.fullmatch(r"\d{4}-\d\d-\d\d", start))
    if day_only != bool(re.fullmatch(r"\d{4}-\d\d-\d\d", end)):
        raise ValueError("precision")

    def local(value):
        wall = datetime.fromisoformat(value)
        if wall.tzinfo:
            result = wall.astimezone(zone)
            if (
                wall.utcoffset() != timedelta(0)
                and wall.utcoffset() != result.utcoffset()
            ):
                raise ValueError("offset")
            return result
        result = wall.replace(tzinfo=zone)
        if result.utcoffset() != result.replace(fold=1).utcoffset():
            raise ValueError("ambiguous time")
        return result

    begin = local(start)
    finish = local(end) + timedelta(days=1) if day_only else local(end)
    if finish.astimezone(timezone.utc) <= begin.astimezone(timezone.utc):
        raise ValueError("order")
    return begin, finish, day_only


def source_text(db, a):
    doc = a["document"]

    def load(key):
        raw = read_snapshot(db, key)
        if digest(a["url"] + hashlib.sha256(raw).hexdigest()) != key:
            raise ValueError("url mismatch")
        return raw

    raw = load(doc["id"])
    if hashlib.sha256(raw).hexdigest() != doc["contentHash"]:
        raise ValueError("document mismatch")
    derived = doc.get("textId") or doc.get("renderedId")
    body = (load(derived) if derived else raw).decode("utf-8", "replace")
    if doc["kind"] == "pdf":
        return body, ""
    parser = TextPage()
    parser.feed(body)
    return " ".join(parser.parts), body


MONTH_NUMBER = {
    word: i
    for names in (
        "jan feb mar apr may jun jul aug sep oct nov dec",
        "янв фев мар апр мая июн июл авг сен окт ноя дек",
    )
    for i, word in enumerate(names.split(), 1)
}


def written_span(value):
    months = [MONTH_NUMBER[x[:3].casefold()] for x in re.findall(MONTH, value, re.I)]
    *days, year = map(int, re.findall(r"\d+", value))
    start, end = date(year, months[0], days[0]), date(year, months[-1], days[-1])
    if start > end:
        raise ValueError("Reversed event date range")
    if re.search(r"&|\b(?:and|и)\b", value, re.I) and end - start != timedelta(days=1):
        raise ValueError("Separate dates do not form one continuous range")
    return start, end


def source_day(value):
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value)
    return parse_time(value).date()


def visible_spans(text, seed, dates, city=""):
    spans = set()

    def add(value):
        try:
            spans.add(written_span(value))
        except (KeyError, ValueError):
            pass

    for fact in dates:
        # The generic extractor can match just the tail of "23-24-25 June".
        prefix = fact["quote"][: -len(fact["value"])]
        extra = re.search(r"(\d{1,2})[-–—]$", prefix)
        value = fact["value"]
        if extra:
            value = extra[0] + value
        add(value)
    for match in WRITTEN_DATE.finditer(text):
        before = text[max(0, match.start() - 120) : match.start()]
        if (
            not match[0].endswith(str(seed.year))
            or DEADLINE.search(before[-45:])
            or NON_EVENT.search(before[-15:])
        ):
            continue
        # A city immediately preceding the range anchors a venue/date banner.
        if city and re.search(
            r"(?<!\w)"
            + re.escape(city)
            + r"(?:, [\w -]+)?(?: from|,)?\s*(?:\d{1,2}[-–—])?$",
            before,
            re.I,
        ):
            prefix = re.search(r"(\d{1,2})[-–—]$", before)
            add((prefix[0] if prefix else "") + match[0])
        if re.search(
            r"(?:conference dates?|sets return for|даты проведения|пройдет|пройдёт)[: ]*$",
            before,
            re.I,
        ) and title_pattern(seed).search(normalize(before)):
            add(match[0])
    return spans


def venue_hints(text, span):
    # Compare only venues directly attached to the same date, not unrelated exhibitors.
    hints = set()
    for match in WRITTEN_DATE.finditer(text):
        tail = text[match.end() : match.end() + 100]
        label = re.match(
            r"\s*[|·,]?\s*([A-ZА-Я][\w-]*(?: [A-ZА-Я][\w-]*){0,5}?)\s+(?P<type>(?i:expo|sands|centre|center|hall|арена))\b",
            tail,
        )
        if label and not DEADLINE.search(text[max(0, match.start() - 48) : match.start()]):
            try:
                matches_span = written_span(match[0]) == span
            except (KeyError, ValueError):
                continue
            if matches_span:
                hints.add(normalize(label[1] + " " + label[2]))
    return hints


def check_fields(db, seed, source_url, source, text, body, raw, evidence, windows, descriptions, loader):
    page = AnnouncementPage()
    page.feed(body)
    native = defaultdict(set)
    for fact in raw:
        native[fact["field"]].add(fact["value"])
    city_names = native["city"]
    if not city_names:
        city_names = {f["value"] for f in evidence if f["field"] == "city"}
    city_reason = "В анонсе не найден город проведения."
    if not city_names and seed.city:
        expected = seed.city.split(" (")[0]
        # Registry data are only a search hint. Match location in a heading near an event date.
        for _, _, chunk in windows:
            for match in WRITTEN_DATE.finditer(chunk):
                nearby = chunk[max(0, match.start() - 65):match.end() + 85]
                if match[0].endswith(str(seed.year)) and re.search(
                    rf"(?<!\w){re.escape(expected)}(?!\w)", nearby, re.I
                ):
                    city_names = {expected}
                    break
    if len(city_names) == 1:
        city = next(iter(city_names))
        city_result = field("confirmed", value=city, source=source_url)
    else:
        city = ""
        city_result = field("conflict", "Указаны разные города проведения.", source=source_url) if city_names else field("missing", city_reason, source=source_url)
    # A city alone may also anchor dates of a different event in a navigation banner.
    spans = visible_spans(text, seed, explicit_dates(windows, seed))
    for fact in [*evidence, *raw]:
        if fact["field"] != "eventDate" or fact["method"] not in ("model", "adapter"):
            continue
        value = re.sub(r"\s+г(?:ода|\.)?$", "", fact["value"]).strip()
        if fact["method"] == "adapter" and not re.search(r"\b20\d{2}\b", value):
            # The adapter found a date block and independently matched the edition's title and year.
            value = f"{value} {seed.year}"
        if WRITTEN_DATE.fullmatch(value):
            try:
                spans.add(written_span(value))
            except (KeyError, ValueError):
                continue
    if len(native["start"]) == len(native["end"]) == 1:
        try:
            start = source_day(next(iter(native["start"])))
            end = source_day(next(iter(native["end"])))
            if start.year == seed.year and start <= end:
                spans.add((start, end))
        except ValueError:
            pass
    if len(spans) == 1:
        start, end = next(iter(spans))
        date_result = field("confirmed", value={"start": start.isoformat(), "end": end.isoformat()}, source=source_url)
    elif spans:
        date_result = {**field("conflict", "Указаны разные даты проведения.", source=source_url),
                       "candidates": [{"start": start.isoformat(), "end": end.isoformat()} for start, end in sorted(spans)[:5]]}
    else:
        date_result = field("missing", "Дата проведения не найдена в анонсе.", source=source_url)
    description = official_excerpt(page, descriptions, seed)
    zone = source.get("eventZone", "") or next((p[2] for p in PLACES if normalize(city) in p[0]), "")
    return {
        "date": date_result, "city": city_result,
        "description": field("confirmed", value=description, source=source_url) if description else
        field("missing", "В анонсе нет подходящего описания конференции.", source=source_url),
        "registrationDeadline": deadline_result(
            db, seed, page, source_url, descriptions + [w[2] for w in windows],
            date_result, native["registration"], zone, loader,
        ),
    }


def assess(db, seed, a, record, sources, at, *, registration_loader=None):
    issues = []
    conflicts = []
    field_checks = unavailable("Нет доступного снимка анонса этого выпуска.")

    def verdict():
        return dict(
            status="disputed" if conflicts else "pending",
            reasons=list(dict.fromkeys(conflicts + issues)),
            fieldChecks=field_checks,
        )

    if not a or a.get("status") != "candidate" or not a.get("document"):
        issues.append("Нет доступного снимка анонса этого выпуска")
        return verdict()
    doc = a["document"]
    if not record or record["documentId"] != doc["id"] or record["runId"] != a["runId"]:
        reason = "Нет результата извлечения для этого снимка"
        issues.append(reason)
        field_checks = unavailable(reason)
        return verdict()
    text, body = source_text(db, a)
    source = approved(a["url"], sources)
    trusted = bool(source and urlsplit(a["url"]).hostname == urlsplit(seed.website).hostname)
    if not trusted:
        issues.append("Страница организатора не подтверждена")
    observed = parse_time(doc["observedAt"])
    fresh = -timedelta(minutes=5) <= at - observed <= timedelta(hours=72)
    if not fresh:
        issues.append("Необходим свежий снимок источника")
    descriptions = []
    raw = direct_facts(body, seed, a, descriptions=descriptions) if body else []
    windows = excerpts(text, seed, 3400)
    dates = explicit_dates(windows, seed)
    # Re-read native values rather than granting authority to saved model output.
    values = defaultdict(set)
    objects = set()
    for f in raw:
        if f["method"] == "json_ld":
            objects.add(tuple(f["path"].split("].")[:2]))
            values[f["field"]].add(f["value"])
    if len(objects) > 1:
        conflicts.append("На странице несколько совпадающих описаний выпуска")
    evidence = list(dates)
    for fact in record["facts"]:
        if fact["method"] == "model":
            data = json.dumps(
                {"facts": [{k: fact[k] for k in ("value", "field", "quote")}]}
            )
            if not any(validate(data, seed, w[2], FIELDS)[0] for w in windows):
                issues.append("Цитата ИИ не подтверждается в документе")
            else:
                evidence.append(fact)
        elif fact not in raw and fact not in dates:
            issues.append("Извлечённое значение не совпадает со снимком")
    if any(f["method"] == "json_ld" and f not in record["facts"] for f in raw):
        issues.append("Извлечение не содержит всех исходных полей")
    field_checks = (
        check_fields(db, seed, a["url"], source, text, body, raw, evidence, windows, descriptions, registration_loader)
        if trusted and fresh else unavailable(
            "Страница организатора не подтверждена." if not trusted else "Снимок источника устарел."
        )
    )
    layout = None
    if not values and source and any(f["method"] == "adapter" for f in raw):
        layout = layout_evidence(body, a["url"], observed)
    if layout:
        entry, owner, reference, attendance, mode_quote, link = layout
        if any(f not in record["facts"] for f in raw if f["method"] == "adapter"):
            issues.append("Неполный результат разбора страницы организатора")
        start_day = parse_time(entry.start).date()
        end_day = parse_time(entry.end).date() - timedelta(days=1)
        if start_day.year != seed.year or match_key(
            entry.title, seed.year, a["url"]
        ) != match_key(seed.title, seed.year, a["url"]):
            issues.append("Разметка организатора относится к другому выпуску")
        # Each supported layout explicitly names Moscow and the venue in the address.
        fields = dict(
            title=entry.title,
            organizer=owner,
            start=start_day.isoformat(),
            end=end_day.isoformat(),
            city=entry.cityLabel,
            country="RU",
            address=entry.address,
            venue=entry.address,
            status="EventScheduled",
            format=next(k for k, v in MODES.items() if v == attendance),
        )
        if link:
            fields["registration"] = link
        for key, value in fields.items():
            values[key].add(value)
    if not values:
        if any(f["method"] == "adapter" for f in raw):
            issues.append(
                "Для разметки организатора нужны подтверждения дат, организатора и формата участия"
            )
        else:
            issues.append("Нет полного структурированного подтверждения выпуска")
        if not raw and not dates and not record["facts"]:
            issues.append("Не найдено пригодных сведений")

        return verdict()

    def single(field, label):
        items = values[field]
        if len(items) > 1:
            conflicts.append("Расходятся сведения о поле «" + label + "»")
        if not items or any(
            normalize(v) in {"tbd", "tba", "unknown", "уточняется"} for v in items
        ):
            issues.append("Не подтверждено поле «" + label + "»")
            return ""
        return sorted(items)[0]

    name = single("title", "Название")
    if name and not matching(name, seed):
        conflicts.append("Название не соответствует выпуску")
    elif (
        name
        and not layout
        and identity(name, seed.year) != identity(seed.title, seed.year)
    ):
        issues.append("Необходимо подтвердить полное название выпуска")
    organizer = single("organizer", "Организатор")
    if not source.get("organizer"):
        issues.append("Нет проверенного названия организатора для этой страницы")
    elif organizer and normalize(organizer) != normalize(source["organizer"]):
        conflicts.append("Организатор отличается от подтверждённого")
    mode = MODES.get(single("format", "Формат").rsplit("/", 1)[-1])
    if not mode:
        issues.append("Требуется явный формат участия")
    status = single("status", "Статус").rsplit("/", 1)[-1]
    # Status changes must refer to this edition in both JSON-LD and visible text.
    cancelled = status == "EventCancelled"
    change = re.compile(
        title_pattern(seed).pattern + rf"\W*{seed.year}\W*"
        r"(?:(?:the )?event |мероприятие )?(?:has been |is )?"
        r"(cancelled|canceled|отменен[ао]?|rescheduled|перенесен[ао]?|postponed)\b(?!\s*\?)",
        re.I,
    )
    visible = normalize(text).replace("ё", "е")
    notices = {m[1] for m in change.finditer(visible)}
    generic = set(
        re.findall(
            r"(?:\bevent (?:has been |is )?|мероприятие )(cancelled|canceled|rescheduled|postponed|отменено|перенесено)\b",
            visible,
        )
    )
    if cancelled or status == "EventRescheduled":
        allowed = (
            {"cancelled", "canceled", "отменен", "отменено", "отменена"}
            if cancelled
            else {"rescheduled", "перенесен", "перенесено", "перенесена"}
        )
        if not notices or not (notices | generic).issubset(allowed):
            conflicts.append(
                "Отмена или перенос не подтверждены текстом анонса выпуска"
            )
    elif status and status != "EventScheduled":
        conflicts.append("Источник не подтверждает проведение по расписанию")
    elif notices or generic:
        conflicts.append("Найдено сообщение об отмене или переносе")
    zone = source.get("eventZone", "")
    registration = ""
    city = country = address = venue = ""
    code = "online" if mode == "online" else "other"
    if mode in {"online", "hybrid"}:
        registration = single("registration", "Онлайн-регистрация")
        if (
            not registration
            or not source_key(registration)
            or urlsplit(registration).hostname != urlsplit(a["url"]).hostname
        ):
            issues.append("Нет подтверждённой ссылки для онлайн-участия")
    if mode != "online":
        city = single("city", "Город")
        country = single("country", "Страна")
        venue = single("venue", "Площадка")
        address = single("address", "Улица и адрес")
        place = next((p for p in PLACES if normalize(city) in p[0]), None)
        if place:
            cities, countries, expected = place
            if (
                source.get("eventCity") and normalize(source["eventCity"]) not in cities
            ) or (
                source.get("eventCountry")
                and normalize(source["eventCountry"]) not in countries
            ):
                conflicts.append("География расходится с настройками источника")
            if (country and normalize(country) not in countries) or (
                zone and zone != expected
            ):
                conflicts.append("Город, страна или часовой пояс не согласуются")
            zone = expected
            if seed.country and normalize(seed.country) not in (
                *countries,
                "tbd",
                "уточняется",
            ):
                conflicts.append("Страна отличается от реестра")
            if seed.city and normalize(seed.city).split(" (")[0] not in (
                *cities,
                "tbd",
                "уточняется",
            ):
                conflicts.append("Город отличается от реестра")
            code = {"москва": "moscow", "санкт-петербург": "spb"}.get(
                cities[0], "other"
            )
        elif not (
            city
            and country
            and normalize(city) == normalize(source.get("eventCity", ""))
            and normalize(country) == normalize(source.get("eventCountry", ""))
        ):
            issues.append("Нет проверенной пары города и страны")
        if len(values["venue"]) > 1 or len(values["address"]) > 1:
            conflicts.append("Для нескольких площадок требуется отдельная проверка")
    try:
        spans = visible_spans(text, seed, dates, city)
        if layout:
            spans.add((start_day, end_day))
        for f in record["facts"]:
            if f["field"] == "eventDate" and WRITTEN_DATE.fullmatch(f["value"]):
                try:
                    spans.add(written_span(f["value"]))
                except (KeyError, ValueError):
                    continue
        if len(spans) > 1:
            conflicts.append(DATE_CONFLICT)
    except (ValueError, KeyError):
        spans = set()
        issues.append("Не удалось однозначно определить дату в тексте")
    start = single("start", "Дата начала")
    end = single("end", "Дата окончания")
    if not zone:
        issues.append("Часовой пояс не подтверждён")
    if start and end and zone:
        try:
            begin, finish, all_day = local_span(start, end, zone)
            span = (begin.date(), (finish - timedelta(days=int(all_day))).date())
            if not spans:
                issues.append("Видимый текст не подтверждает даты проведения")
            elif span not in spans:
                conflicts.append("Даты в тексте и JSON-LD расходятся")
            if len(venue_hints(text, span)) > 1:
                conflicts.append("В анонсе указаны разные площадки на одни даты")
            if begin.year != seed.year:
                conflicts.append("Год проведения отличается от выпуска")
            if finish <= at:
                issues.append("Мероприятие завершилось")
        except (ValueError, ZoneInfoNotFoundError, OverflowError):
            conflicts.append(
                "Даты или смещение времени не согласуются с часовым поясом"
            )
    if not title_pattern(seed).search(normalize(text)) or not re.search(
        rf"(?<!\d){seed.year}(?!\d)", text
    ):
        issues.append("Видимый текст не подтверждает название и год")
    if issues or conflicts:
        return verdict()
    checked_deadline = field_checks["registrationDeadline"]
    deadline, proof = None, {}
    if not cancelled and checked_deadline["status"] == "confirmed":
        deadline = checked_deadline["value"]
        proof = {"registrationDeadline": checked_deadline["quote"]}
        if checked_deadline["source"] != a["url"]:
            proof["registrationDeadlineSource"] = checked_deadline["source"]
    elif checked_deadline["status"] == "conflict":
        proof = {"deadlineConflict": checked_deadline["reason"]}
    source_descriptions = {" ".join(value.split()) for value in descriptions if value.strip()}
    description = entry.description if layout else (
        next(iter(source_descriptions))[:4000] if len(source_descriptions) == 1 else field_checks["description"].get("value", "")
    )
    return dict(
        status="cancelled" if cancelled else "verified",
        reasons=[],
        fieldChecks=field_checks,
        fields=dict(
            title=name,
            city=code,
            cityLabel=city or "Онлайн",
            country=country,
            venue=venue,
            address=address if layout else ", ".join(filter(None, [venue, address])),
            **({"description": description} if description else {}),
            organizer=organizer,
            eventZone=zone,
            attendanceMode=mode,
            start=begin.isoformat(),
            end=finish.isoformat(),
            allDay=all_day,
            status="cancelled" if cancelled else "active",
            sourceOfficial=True,
            sourceUrl=a["url"],
            registrationUrl=registration,
            registrationDeadline=deadline,
            checkedAt=doc["observedAt"],
            evidence=dict(
                date=start + " — " + end,
                location=address or registration,
                status=status,
                organizer=organizer,
                format=mode,
                **proof,
                **({"description": description} if description else {}),
                documentHash=doc["contentHash"],
                **({"renderedId": doc["renderedId"]} if doc.get("renderedId") else {}),
                verifiedBy=VERSION,
                **(
                    {
                        "parser": entry.evidence["parser"],
                        "dateQuote": entry.evidence["date"],
                        "statusQuote": entry.evidence["status"],
                        "formatQuote": mode_quote,
                        "organizerReference": reference,
                    }
                    if layout
                    else {}
                ),
            ),
        ),
    )


def policy_key(sources):
    return digest(
        json.dumps(
            [
                VERSION,
                sorted(
                    (
                        s["url"],
                        s.get("enabled", True),
                        s.get("official"),
                        s.get("service"),
                        s.get("organizer", ""),
                        s.get("eventCity", ""),
                        s.get("eventCountry", ""),
                        s.get("eventZone", ""),
                    )
                    for s in sources
                ),
            ],
            ensure_ascii=False,
        )
    )


def run_verification(db, config, stop):
    year = config.catalog_year
    job = db.get_setting(job_key(year), {})
    run = job.get("runId")
    extracted = db.get_setting(f"extraction-job:{year}", {})
    if (
        not run
        or job.get("state") != "done"
        or extracted.get("runId") != run
        or not extracted.get("done")
    ):
        return
    sources = db.rows("sources")
    policy = policy_key(sources)
    key = f"verification:{year}"
    old = db.get_setting(key, {})
    if old.get("runId") == run and old.get("policy") == policy:
        return
    announcements = results(db, year)
    records = current_results(db, year, announcements)
    decisions = {}
    at = now()
    for seed in discovery_inputs(db, year):
        if stop.is_set():
            return
        a = announcements.get(seed.edition_id, {})
        try:
            decision = assess(
                db,
                seed,
                a if a.get("runId") == run else None,
                records.get(seed.edition_id),
                sources,
                at,
                registration_loader=registration_snapshot,
            )
        except (
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            OverflowError,
            RecursionError,
            OSError,
        ):
            decision = {
                "status": "pending",
                "reasons": ["Не удалось проверить целостность или структуру документа"],
            }
        decisions[seed.event_id] = {
            **decision,
            "editionId": seed.edition_id,
            "seedHash": digest(seed.model_dump_json()),
            "documentId": a.get("document", {}).get("id"),
        }
    with db.connect() as conn:
        db.lock(conn, 20261211)
        if (
            db.get_setting(job_key(year), {}).get("runId") == run
            and policy_key(db.rows("sources")) == policy
        ):
            db.setting(
                key,
                {
                    "policy": policy,
                    "runId": run,
                    "decisions": decisions,
                    "checkedAt": at.isoformat(),
                },
            )


def decisions_for(db, year):
    batch = db.get_setting(f"verification:{year}", {})
    decisions = batch.get("decisions", {})
    if not decisions:
        return {}
    job = db.get_setting(job_key(year), {})
    changed = job.get("state") == "done" and job.get("runId") != batch["runId"]
    if changed or batch["policy"] != policy_key(db.rows("sources")):
        return {
            key: {
                "status": "pending",
                "reasons": ["Обновились снимки или настройки первоисточников"],
            }
            for key in decisions
        }
    return decisions


def protected(entry):
    return (
        entry.status in ("cancelled", "disputed")
        or "reviewedDocumentHash" in entry.evidence
    )


def apply_decision(entry, decision):
    # Only the durable version can supply dates to the catalog and calendar.
    if not decision or protected(entry):
        return entry
    if decision["status"] in ("verified", "cancelled"):
        if decision.get("committed"):
            return entry
        decision = {
            "status": "pending",
            "reasons": ["Ожидается сохранение проверенных данных"],
        }
    return entry.model_copy(
        update={
            "status": decision["status"],
            "evidence": {**entry.evidence, "reason": decision["reasons"][0]},
        }
    )

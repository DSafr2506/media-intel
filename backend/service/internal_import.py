"""Parse the internal Word template and preview catalog changes locally."""

import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException

from backend.app.catalog import Entry, parse_time
from .discovery import clean_url
from .identity import now
from .import_files import office
from .registry import normalize
from . import team_talks
from .team_attendance import members
from .updates import save

FIELDS = {
    "Название": "title",
    "Начало": "start",
    "Окончание": "end",
    "Формат": "format",
    "Город": "city",
    "Площадка": "venue",
    "Часовой пояс": "zone",
    "Организатор": "organizer",
    "Направление": "topic",
    "Описание": "description",
    "Регистрация до": "deadline",
    "Внутренняя ссылка": "link",
}
MODES = {"очно": "offline", "онлайн": "online", "гибрид": "hybrid"}
EVENT_HEADER = ["Поле", "Внутреннее мероприятие"]
TALK_HEADER = ["Сотрудник", "Роль", "Тема выступления", "Статус"]
TALK_ROLES = {"доклад": "speaker", "панель": "panelist", "модерация": "moderator"}
TALK_STATUSES = {"": "review", "на согласовании": "review", "подтверждено": "confirmed"}


def read_internal(data):
    rows = []
    current = None
    try:
        for table_number, (sheet, table) in enumerate(office(data, "docx"), 1):
            if not table or sheet == "Word":
                continue
            sheet = f"Таблица {table_number}"
            header = [cell.strip() for cell in table[0][1]]
            if len(set(header).intersection(TALK_HEADER)) >= 2:
                if current is None:
                    raise HTTPException(422, "Перед таблицей выступлений поместите таблицу её мероприятия.")
                if header != TALK_HEADER:
                    current["error"] = "Проверьте заголовки таблицы выступлений по шаблону."
                    continue
                talks = current["talkRows"]
                for row_number, cells in table[1:]:
                    if not any(cell.strip() for cell in cells):
                        continue
                    if len(talks) == team_talks.MAX_TALKS:
                        current["error"] = "На одно мероприятие допускается до 30 выступлений."
                        break
                    talks.append({"sheet": sheet, "row": row_number, "cells": cells})
                continue
            if header != EVENT_HEADER:
                current = None
                continue
            values = {}
            problem = ""
            for _, cells in table[1:]:
                if len(cells) != 2 or cells[0] not in FIELDS or FIELDS[cells[0]] in values:
                    problem = "Проверьте названия полей в таблице по шаблону."
                    continue
                values[FIELDS[cells[0]]] = cells[1].strip()
            if any(len(value) > 4000 for value in values.values()):
                problem = "В одном поле допускается до 4 000 символов."
            current = {
                "values": values, "error": problem, "talkRows": [],
                "sourceRef": {"sheet": sheet, "row": 1},
            }
            rows.append(current)
            if len(rows) > 500:
                raise ValueError("Too many tables")
    except (ValueError, KeyError, OSError, AttributeError, BadZipFile, ParseError) as exc:
        raise HTTPException(422, "Не удалось прочитать DOCX по шаблону.") from exc
    if not rows:
        raise HTTPException(422, "В DOCX нет таблиц «Внутреннее мероприятие». Скачайте шаблон.")
    return rows


def read_talk(row):
    try:
        employee, role, title, status = row["cells"]
        talk = team_talks.Talk(
            employeeName=employee, role=TALK_ROLES[normalize(role)], title=title,
            status=TALK_STATUSES[normalize(status)],
        )
        return team_talks.payload(talk)
    except (ValueError, KeyError) as exc:
        fields = "Укажите имя до 100 символов, роль и тему до 200 символов. Проверьте статус."
        raise ValueError(f"{row['sheet']}, строка {row['row']}. {fields}") from exc


def talk_key(talk, users):
    employee = team_talks.source_name(talk, users)
    return normalize(employee or ""), talk["role"], normalize(talk["title"])


def matching_keys(talk, users):
    key = talk_key(talk, users)
    name = users.get(talk["employeeId"])
    return {key, (normalize(name), *key[1:])} if name else {key}


def merge_talks(imported, saved, users):
    known = {}
    for talk in saved:
        for key in matching_keys(talk, users):
            known.setdefault(key, set()).add(talk["status"])
    added = []
    for talk in imported:
        key = talk_key(talk, users)
        if key not in known:
            known[key] = {talk["status"]}
            added.append(talk)
        elif known[key] != {talk["status"]}:
            raise ValueError(f"Статусы выступления «{talk['title']}» расходятся. Уточните статус в карточке или в файле.")
    if len(saved) + len(added) > team_talks.MAX_TALKS:
        raise ValueError("После добавления получится больше 30 выступлений.")
    return added


def merge_program_talks(imported, saved, users):
    proposed = {}
    for talk in imported:
        key = talk_key(talk, users)
        if key in proposed and proposed[key].get("startsAt") != talk.get("startsAt"):
            raise ValueError(f"В программе указаны разные часы для выступления «{talk['title']}».")
        proposed[key] = talk
    result = list(saved)
    added, changed = [], []
    matched_starts = {}
    for key, talk in proposed.items():
        matches = [i for i, current in enumerate(saved) if key in matching_keys(current, users)]
        if len(matches) > 1:
            raise ValueError(f"Нельзя однозначно определить выступление «{talk['title']}».")
        if not matches:
            added.append(talk)
            continue
        index = matches[0]
        before, after = saved[index].get("startsAt"), talk.get("startsAt")
        if index in matched_starts:
            if matched_starts[index] != after:
                raise ValueError(f"В программе указаны разные часы для выступления «{talk['title']}».")
            continue
        matched_starts[index] = after
        if after and (not before or parse_time(before) != parse_time(after)):
            result[index] = {**saved[index], "startsAt": after}
            changed.append({"employeeName": talk["employeeName"], "title": talk["title"],
                            "before": before, "after": after})
    if len(result) + len(added) > team_talks.MAX_TALKS:
        raise ValueError("После добавления получится больше 30 выступлений.")
    return [*result, *added], added, changed


def program_key(entry):
    return (normalize(entry.title), normalize(entry.organizer), parse_time(entry.start).year)


def program_target(entry, previous, catalog):
    candidates = [old for old in catalog if program_key(old) == program_key(entry)]
    same = [old for old in candidates if parse_time(old.start) == parse_time(entry.start)]
    if len(same) == 1:
        return same[0]
    if not same and previous:
        when, day_only = date_value(previous, ZoneInfo(entry.eventZone))
        matches = [old for old in candidates if (
            parse_time(old.start).astimezone(when.tzinfo).date() == when.date()
            if day_only else parse_time(old.start) == when
        )]
        if len(matches) == 1:
            return matches[0]
    if candidates or previous:
        raise ValueError("Не удалось однозначно сопоставить дату. Для переноса укажите прежнюю дату в программе.")
    return None


def date_value(value, zone):
    for fmt in ("%d.%m.%Y %H:%M", "%Y-%m-%d %H:%M", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(value, fmt)
        except ValueError:
            continue
        aware = dt.replace(tzinfo=zone)
        timed = "%H" in fmt
        if timed and (
            aware.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) != dt
            or aware.replace(fold=1).utcoffset() != aware.utcoffset()
        ):
            raise ValueError("Укажите однозначное местное время.")
        return aware, not timed
    raise ValueError("Укажите дату в формате ДД.ММ.ГГГГ, время — ЧЧ:ММ.")


def interval(values, year):
    zone_name = values.get("zone") or "Europe/Moscow"
    try:
        zone = ZoneInfo(zone_name)
    except ZoneInfoNotFoundError:
        raise ValueError("Укажите часовой пояс, например Europe/Moscow.") from None
    start, all_day = date_value(values.get("start", ""), zone)
    finish = values.get("end")
    if finish:
        end, end_all_day = date_value(finish, zone)
        if all_day != end_all_day:
            raise ValueError("Укажите время либо в обеих датах, либо ни в одной.")
        if all_day:
            end += timedelta(days=1)
    elif all_day:
        end = start + timedelta(days=1)
    else:
        raise ValueError("Если задано время начала, укажите дату и время окончания.")
    if end <= start or start.year != year or end <= now():
        raise ValueError(f"Нужен корректный интервал незавершившегося мероприятия {year} года.")
    return start, end, all_day, zone_name, zone


def card(values, year):
    title = values.get("title", "")
    if not title or len(title) > 400:
        raise ValueError("Укажите название до 400 символов.")
    mode = MODES.get(normalize(values.get("format", "")))
    if not mode:
        raise ValueError("Укажите формат: очно, онлайн или гибрид.")
    city = values.get("city", "")
    venue = values.get("venue", "")
    if mode != "online" and not (city and venue):
        raise ValueError("Для очного участия укажите город и площадку.")
    start, end, all_day, zone_name, zone = interval(values, year)
    deadline = None
    if values.get("deadline"):
        dt, date_only = date_value(values["deadline"], zone)
        deadline = dt.date().isoformat() if date_only else dt.isoformat()
    raw_link = values.get("link", "")
    link = clean_url("", raw_link) if raw_link else ""
    if raw_link and not link:
        raise ValueError("Внутренняя ссылка должна начинаться с HTTPS.")
    city_code = "online" if mode == "online" else {
        "москва": "moscow", "санкт-петербург": "spb"
    }.get(normalize(city), "other")
    key = hashlib.sha256(
        json.dumps([normalize(title), start.isoformat(), normalize(city)], ensure_ascii=False).encode()
    ).hexdigest()
    return Entry(
        id="internal-" + key, service="local", title=title, eventType="meetup",
        city=city_code, cityLabel=city, venue=venue, address=venue,
        attendanceMode=mode, eventZone=zone_name, start=start.isoformat(), end=end.isoformat(),
        allDay=all_day, status="active", isInternal=True, organizer=values.get("organizer", ""),
        description=values.get("description", ""), registrationDeadline=deadline, sourceUrl=link,
        topics=[v for v in ("ai", "it", "media", "business", "marketing", "recsys", "science", "startups")
                if v == normalize(values.get("topic", ""))],
    )


def process_internal(app, actor, rows, batch_id, token=None, selection=None, *, program=False):
    db, year = app.state.db, app.state.config.catalog_year
    with db.connect() as conn:
        db.lock(conn, 20261211)
        records = db.get_setting(team_talks.KEY, {})
        staff = members(conn)
        catalog = []
        if program:
            catalog = [
                Entry.model_validate(item) for item in db.rows("entries")
                if item.get("isInternal") and item.get("start") and item.get("organizer")
            ]
        report, candidates, seen = [], {}, set()
        for index, row in enumerate(rows):
            values = row["values"]
            item = dict(index=index, **row["sourceRef"], title=values.get("title") or "Без названия",
                        description=values.get("description", "")[:350], city=values.get("city", ""),
                        date=" — ".join(filter(None, [values.get("start"), values.get("end")])),
                        website="", status="invalid", reason=row["error"])
            report.append(item)
            if program and row.get("aiQuote"):
                item["aiQuote"] = row["aiQuote"]
            if program and row.get("aiModel"):
                item["aiModel"] = row["aiModel"]
            if item["reason"]:
                continue
            try:
                entry = card(values, year)
                imported = row["programTalks"] if program else [read_talk(talk) for talk in row.get("talkRows", [])]
            except ValueError as exc:
                item["reason"] = str(exc)
                continue
            old = None
            if program:
                try:
                    old = program_target(entry, row.get("previousStart"), catalog)
                except ValueError as exc:
                    item.update(status="conflict", reason=str(exc))
                    continue
                if old is not None:
                    entry = old.model_copy(update={
                        "start": entry.start, "end": entry.end, "allDay": entry.allDay,
                        "eventZone": entry.eventZone,
                    })
            if entry.id in seen:
                item.update(status="duplicate", reason="Повтор мероприятия. Соберите его выступления под одной таблицей.")
                continue
            existing = conn.execute("SELECT payload FROM entries WHERE id=?", (entry.id,)).fetchone()
            if existing and old is None:
                old = Entry.model_validate_json(existing["payload"])
                if program and old.organizer and normalize(old.organizer) != normalize(entry.organizer):
                    item.update(status="conflict", reason="У одноимённого мероприятия указан другой организатор.")
                    continue
                if program and not old.organizer:
                    entry = old.model_copy(update={"organizer": entry.organizer})
            stored = records.get(entry.id, {})
            saved_talks = stored.get("talks", [])
            changed = []
            try:
                if program:
                    next_talks, additions, changed = merge_program_talks(imported, saved_talks, staff)
                    if any(talk.get("startsAt") and not (
                        parse_time(entry.start) <= parse_time(talk["startsAt"]) < parse_time(entry.end)
                    ) for talk in next_talks):
                        raise ValueError("Уточните время выступлений после переноса мероприятия.")
                else:
                    additions = merge_talks(imported, saved_talks, staff)
                    next_talks = [*saved_talks, *additions]
            except ValueError as exc:
                item.update(status="conflict", reason=str(exc))
                continue
            seen.add(entry.id)
            event_changed = program and old is not None and entry != old
            if old and old.status == "cancelled" and (additions or changed or event_changed):
                item.update(status="conflict", reason="Мероприятие отменено. Выступления добавить нельзя.")
                continue
            if imported:
                item["talks"] = additions
                item["talksAdded"] = len(additions)
            if changed:
                item["talkChanges"] = changed
            if program:
                item["zone"] = entry.eventZone
            if event_changed and (old.start, old.end) != (entry.start, entry.end):
                item["scheduleChange"] = {
                    "before": old.start, "after": entry.start,
                    "beforeEnd": old.end, "afterEnd": entry.end,
                    "beforeAllDay": old.allDay, "afterAllDay": entry.allDay,
                    "beforeZone": old.eventZone, "afterZone": entry.eventZone,
                }
            if old and not (additions or changed or event_changed):
                item.update(status="existing", reason="Уже в каталоге.")
                continue
            item["status"] = "update" if existing else "new"
            candidates[index] = {
                "entry": entry.model_dump() if not old or event_changed else None,
                "old": old.model_dump() if old else None, "id": entry.id,
                "revision": stored.get("revision", 0),
                "talks": next_talks if additions or changed else None,
                "added": len(additions), "changed": len(changed),
            }
        signature = hashlib.sha256(json.dumps(
            [actor["id"], batch_id, year, report, candidates],
            sort_keys=True,
        ).encode()).hexdigest()
        if token is None:
            return dict(token=signature, rows=report, counts=Counter(r["status"] for r in report), year=year)
        if token != signature or not selection or not set(selection).issubset(candidates):
            raise HTTPException(409, "Выбор изменился. Обновите предпросмотр загрузки.")
        created = updated = talks_added = talks_changed = 0
        for index in dict.fromkeys(selection):
            choice = candidates[index]
            entry_id = choice["id"]
            old = Entry.model_validate(choice["old"]) if choice["old"] is not None else None
            entry = Entry.model_validate(choice["entry"]) if choice["entry"] is not None else old
            notified = set()
            if choice["talks"] is not None:
                _, notified = team_talks.set_record(db, conn, records, entry, choice["talks"], old_event=old)
                talks_added += choice["added"]
                talks_changed += choice["changed"]
            if old is None:
                db.put("entries", entry_id, choice["entry"])
                created += 1
            else:
                updated += 1
                if choice["entry"] is not None:
                    save(db, conn, old, entry, skip_recipients=notified)
        if talks_added or talks_changed:
            db.setting(team_talks.KEY, records)
        app.state.identity.audit(actor["id"], "internal.import", batch_id)
        result = dict(created=created, updated=updated, queued=False)
        if talks_added:
            result["talksAdded"] = talks_added
        if talks_changed:
            result["talksChanged"] = talks_changed
        return result

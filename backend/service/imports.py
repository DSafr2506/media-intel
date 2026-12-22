"""Recompute the preview on commit. Original files stay in memory. Model-assisted text requires per-batch consent."""

import hashlib
import json
import re
from collections import Counter
from threading import BoundedSemaphore
from urllib.parse import urlsplit

from fastapi import HTTPException

from backend.app.catalog import Entry
from backend.app.registry import registry_entry
from .discovery import clean_url
from .discovery_jobs import job_key, queue_discovery
from .documents import DocumentError
from .import_files import parse_file
from .registry import identity, normalize, prepare, seed_registry
from .updates import save

slots = BoundedSemaphore(2)
LABELS = dict(
    country="Страна",
    city="Город",
    website="Сайт",
    month="Месяц",
    dateRaw="Дата",
    topic="Тематика",
    description="Описание",
    priceRaw="Стоимость",
)
EMPTY = {"", "tbd", "tba", "уточняется", "стоимость уточняется", "—", "-"}


def read(data, kind, *, wait=False):
    if kind not in {"xlsx", "csv", "docx", "pdf", "txt"}:
        raise HTTPException(415, "Поддерживаются XLSX, CSV, DOCX, PDF и TXT.")
    if not slots.acquire(wait):
        raise HTTPException(429, "Уже обрабатываются два документа. Повторите позже.")
    try:
        rows = parse_file(data, kind)
    except DocumentError as exc:
        raise HTTPException(
            422, "Не удалось прочитать PDF. Нужен текстовый слой без пароля."
        ) from exc
    except Exception as exc:
        raise HTTPException(
            422,
            "Проверьте формат документа. Максимум 500 строк и 4000 символов в поле.",
        ) from exc
    finally:
        slots.release()
    if not rows:
        raise HTTPException(
            422,
            "Не найдено мероприятий. Для таблицы нужны заголовки «Название» и «Год», для текста — название и год в одной строке.",
        )
    return rows


def issue(item, year):
    if item.get("error"):
        return item["error"]
    title = item.get("title", "")
    years = set(re.findall(r"(?<!\d)20\d\d(?!\d)", title))
    if item.get("year", ""):
        years.add(item["year"])
    if years != {str(year)}:
        return f"Нужен однозначный год выпуска {year}"
    if (
        len(title) > 400
        or not re.search(r"[^\W\d_]", title)
        or re.match("https?://", title)
        or any("\x00" in v for v in item.values() if isinstance(v, str))
    ):
        return "Не распознано название"
    if item.get("website"):
        url = clean_url("", item["website"])
        if (
            not url
            or "." not in urlsplit(url).hostname
            or re.search(r"\s", item["website"])
        ):
            return "Проверьте HTTPS-ссылку"
    return ""


def changed(old, new):
    return [
        k
        for k in LABELS
        if normalize(old.get(k, "")) not in EMPTY
        and normalize(new.get(k, "")) not in EMPTY
        and normalize(old[k]) != normalize(new[k])
    ]


def plan(db, conn, rows, year, snapshot):
    seeds = {
        row["id"]: json.loads(row["seed"])
        for row in conn.execute(
            "SELECT id,seed FROM conference_editions WHERE year=?", (year,)
        )
    }
    entries = {item["id"]: item for item in db.rows("entries")}
    known_ids = {seed["event_id"] for seed in seeds.values()}
    other = {
        identity(e["title"], year)
        for e in entries.values()
        if e["id"] not in known_ids
        and e["service"] == "conference"
        and not e.get("isDemo")
        and (e.get("start") or str(year)).startswith(str(year))
        and normalize(e["title"]) not in ("", str(year))
    }
    report, groups, changes = [], {}, {}
    for i, raw in enumerate(rows):
        item = dict(raw)
        reason = issue(item, year)
        row = dict(
            index=i,
            title=item.get("title", "Без названия"),
            **item["sourceRef"],
            status="invalid",
            reason=reason,
            description=item.get("description", "")[:350],
            city=item.get("city", ""),
            website=item.get("website", ""),
            date=item.get("aiDate") or " ".join(
                filter(None, [item.get("dateRaw"), item.get("month"), item.get("year")])
            ),
        )
        if item.get("aiQuote"):
            row["aiQuote"] = item["aiQuote"]
        report.append(row)
        if reason:
            continue
        item["year"] = year
        edition = next(iter(prepare({"editions": [item], "snapshotId": snapshot})[0]))
        if edition in groups:
            base, first = groups[edition]
            if item.get("aiQuote"):
                first.setdefault("aiQuote",item["aiQuote"])
            diff = changed(base, item)
            if diff:
                first.update(
                    status="conflict",
                    reason="Различаются строки: "
                    + ", ".join(LABELS[k] for k in diff),
                )
            else:
                for k in LABELS:
                    if (
                        normalize(base.get(k, "")) in EMPTY
                        and normalize(item.get(k, "")) not in EMPTY
                    ):
                        base[k] = item[k]
            base.setdefault("duplicateRefs", []).append(item["sourceRef"])
            row.update(
                status="duplicate",
                reason=f"Повтор: {first['sheet']}, строка {first['row']}",
            )
            continue
        groups[edition] = item, row

    for edition, (item, row) in groups.items():
        if row["status"] == "conflict":
            continue
        seed = seeds.get(edition)
        row.update(website=item.get("website", ""), city=item.get("city", ""))
        if not seed:
            if identity(item["title"], year) in other:
                row.update(
                    status="conflict", reason="Есть одноимённая карточка вне реестра"
                )
                continue
            row.update(
                status="new", reason="Без сайта" if not item.get("website") else ""
            )
            changes[row["index"]] = (item, None)
            continue
        card = Entry.model_validate(entries[seed["event_id"]])
        old = {**seed, "description": card.description, "priceRaw": card.price}
        if card.sourceOfficial:
            old.pop("description")
            old.pop("priceRaw")
        diff = changed(old, item)
        if diff:
            row.update(
                status="conflict",
                reason="; ".join(
                    f"{LABELS[k]}: {old[k][:90]} → {item[k][:90]}" for k in diff
                ),
            )
            continue
        fill = [
            k
            for k in LABELS
            if normalize(old.get(k, "")) in EMPTY
            and normalize(item.get(k, "")) not in EMPTY
        ]
        if (
            not fill
            or card.sourceOfficial
            or card.status != "pending"
            or card.evidence.get("reviewedDocumentHash")
        ):
            row.update(status="existing", reason="Уже в каталоге")
            continue
        merged = {
            **old,
            **{k: item[k] for k in fill},
            "sourceRef": item["sourceRef"],
            "duplicateRefs": item.get("duplicateRefs", []),
        }
        row.update(
            status="update", reason="Заполнить: " + ", ".join(LABELS[k] for k in fill)
        )
        changes[row["index"]] = (merged, card)
    return report, changes


def process(app, actor, data, kind, token=None, selection=""):
    rows = read(data, kind)
    snapshot = hashlib.sha256(data).hexdigest().upper()
    return process_rows(app, actor, rows, snapshot, kind, token, selection)


def process_rows(app, actor, rows, snapshot, kind, token=None, selection=""):
    db, year = app.state.db, app.state.config.catalog_year
    with db.connect() as conn:
        if token is not None:
            db.lock(conn, 20261211)
        report, changes = plan(db, conn, rows, year, snapshot)
        state = [
            (i, item, card.model_dump() if card else None)
            for i, (item, card) in changes.items()
        ]
        signature = hashlib.sha256(
            json.dumps(
                [actor["id"], snapshot, kind, year, report, state], sort_keys=True
            ).encode()
        ).hexdigest()
        if token is None:
            return dict(
                token=signature,
                rows=report,
                counts=Counter(r["status"] for r in report),
                year=year,
            )
        if token != signature:
            raise HTTPException(
                409,
                "Документ или каталог изменился. Повторите предварительную проверку.",
            )
        if isinstance(selection, list):
            indices = set(selection)
        elif re.fullmatch(r"\d{1,3}(?:,\d{1,3}){0,499}", selection):
            indices = set(map(int, selection.split(",")))
        else:
            raise HTTPException(422, "Выберите строки для импорта.")
        if not indices or not indices.issubset(changes):
            raise HTTPException(409, "Выбранные строки недоступны для импорта.")
        if db.get_setting(job_key(year), {}).get("state") == "running":
            raise HTTPException(
                409, "Идёт проверка каталога. Повторите импорт после её завершения."
            )
        items = [changes[i] for i in sorted(indices)]
        try:
            result = seed_registry(
                db, {"snapshotId": snapshot, "editions": [item for item, _ in items]}
            )
        except ValueError as exc:
            raise HTTPException(
                409, "Найдено неоднозначное совпадение. Проверьте выбранные строки."
            ) from exc
        updated = 0
        for item, old in items:
            if not old:
                continue
            candidate = registry_entry({**item, "id": old.id})
            patch = {}
            if not old.start and candidate.start:
                patch.update(start=candidate.start, end=candidate.end, allDay=True)
            if normalize(old.cityLabel) in EMPTY and candidate.cityLabel:
                patch.update(city=candidate.city, cityLabel=candidate.cityLabel)
            for k in ("description", "price", "sourceUrl"):
                if normalize(getattr(old, k)) in EMPTY and getattr(candidate, k):
                    patch[k] = getattr(candidate, k)
            save(db, conn, old, old.model_copy(update=patch))
            updated += 1
        queue_discovery(db, year)
        app.state.identity.audit(actor["id"], "registry.import", snapshot)
        return dict(created=result["created"], updated=updated, queued=True)

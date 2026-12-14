"""Recheck disputed editions against a separate page, without writing catalog entries."""

import re
from datetime import timedelta
from urllib.parse import urlsplit

from backend.app.catalog import parse_time
from .discovery import discover, title_pattern
from .discovery_jobs import job_key, results
from .extraction import direct_facts, excerpts, explicit_dates, prepare, WRITTEN_DATE
from .identity import now, stamp
from .registry import discovery_inputs, normalize, source_key
from .verification import (
    DATE_CONFLICT,
    PROFILES,
    approved,
    assess,
    policy_key,
    source_text,
    visible_spans,
    venue_hints,
    written_span,
)

COMPARE = (
    "title",
    "organizer",
    "start",
    "end",
    "format",
    "status",
    "country",
    "city",
    "venue",
    "address",
    "registration",
)
UPDATED = re.compile(
    r"(?:updated dates?|confirmed dates?|new dates?|новые даты|даты подтверждены|уточн[её]нные даты)\s*[:–—-]?\s*$",
    re.I,
)


def describe(db, seed, a, sources):
    text, body = source_text(db, a)
    facts = direct_facts(body, seed, a) if body else []
    values = {
        key: sorted(
            {
                f["value"]
                for f in facts
                if f["method"] == "json_ld" and f["field"] == key
            }
        )
        for key in COMPARE
    }
    city = next(iter(values["city"]), "")
    dates = explicit_dates(excerpts(text, seed, 3400), seed)
    spans = visible_spans(text, seed, dates, city)
    hints = set()
    for span in spans:
        hints.update(venue_hints(text, span))
    doc = a["document"]
    return dict(
        url=a["url"],
        documentId=doc["id"],
        contentHash=doc["contentHash"],
        derivedId=doc.get("renderedId") or doc.get("textId"),
        observedAt=doc["observedAt"],
        approved=bool(approved(a["url"], sources).get("organizer")),
        values={
            **values,
            "dates": [f"{start} — {end}" for start, end in sorted(spans)],
            "venues": sorted(hints),
        },
    ), text


def confirmed_range(seed, text, dates):
    if len(dates) != 1:
        return False
    # Require the clarification to immediately follow the edition name. Avoid
    # "unconfirmed dates", ticket deadlines and updates for neighboring events.
    marker = re.compile(
        title_pattern(seed).pattern + rf"\W*(?:{seed.year}\W*)?" + UPDATED.pattern, re.I
    )
    for m in WRITTEN_DATE.finditer(text):
        before = normalize(text[max(0, m.start() - 300) : m.start()])
        if (
            marker.search(before)
            and " — ".join(map(str, written_span(m[0]))) == dates[0]
        ):
            return True
    return False


def compare(db, seed, primary, other, decision, sources):
    left, first = describe(db, seed, primary, sources)
    report = dict(
        state="review",
        primary=left,
        reasons=decision["reasons"],
        attempted=other.get("attempted", 0),
        searchReason=other["reason"],
        checkedAt=stamp(),
    )
    held = {**decision, "resolution": report}
    if other.get("status") != "candidate":
        report["message"] = "Дополнительный анонс выпуска не найден или недоступен"
        return held
    right, second = describe(db, seed, other, sources)
    report["secondary"] = right
    u, v = urlsplit(left["url"]), urlsplit(right["url"])
    if (
        u.hostname != v.hostname
        or u.path.rstrip("/") == v.path.rstrip("/")
        or source_key(left["url"]) == source_key(right["url"])
        or left["contentHash"] == right["contentHash"]
        or normalize(first) == normalize(second)
    ):
        report["message"] = "Страницы не дают независимого подтверждения"
        return held
    facts, _ = prepare(db, seed, other, 3400)
    record = dict(documentId=right["documentId"], runId=other["runId"], facts=facts)
    verdict = assess(db, seed, other, record, sources, now())
    report["secondaryReasons"] = verdict["reasons"]
    a, b = left["values"], right["values"]
    report["differences"] = [k for k in a if a[k] and b[k] and a[k] != b[k]]
    # Never vote past a cancellation, an organizer mismatch, or an untrusted source.
    # An explicit date clarification can disambiguate competing dates on a banner
    # only when both structured records already agree on every field.
    if now() - parse_time(left["observedAt"]) > timedelta(hours=72):
        report["message"] = "Нужен свежий снимок исходного анонса"
    elif not (left["approved"] and right["approved"]):
        report["message"] = "Нужно проверить принадлежность страниц организатору"
    elif verdict["status"] != "verified":
        report["message"] = "Дополнительная страница не прошла полную проверку"
    elif any(a[k] != b[k] for k in COMPARE) or "venues" in report["differences"]:
        report["message"] = "Данные страниц различаются или неполны"
    elif (
        decision["reasons"] == [DATE_CONFLICT]
        and len(a["dates"]) > 1
        and set(b["dates"]).issubset(a["dates"])
        and confirmed_range(seed, second, b["dates"])
    ):
        report.update(
            state="resolved",
            message="Организатор явно уточнил даты. Структурированные данные двух страниц совпадают.",
        )
        fields = verdict["fields"]
        fields["checkedAt"] = min(
            left["observedAt"], right["observedAt"], key=parse_time
        )
        fields["evidence"]["corroboratingDocumentHash"] = left["contentHash"]
        return {**decision, **verdict, "resolution": report}
    else:
        report["message"] = (
            "Требуется явное уточнение организатора по спорным сведениям"
        )
    return held


def run_resolution(db, config, stop):
    year = config.catalog_year
    key = f"verification:{year}"
    batch = db.get_setting(key, {})
    pending = {
        k: v
        for k, v in batch.get("decisions", {}).items()
        if v["status"] == "disputed" and "resolution" not in v
    }
    if not pending:
        return
    sources = db.rows("sources")
    run = batch["runId"]

    def current():
        job = db.get_setting(job_key(year), {})
        return (
            job.get("state") == "done"
            and job.get("runId") == run
            and policy_key(db.rows("sources")) == batch["policy"]
        )

    if policy_key(sources) != batch["policy"] or not current():
        return
    pages = results(db, year)
    for seed in discovery_inputs(db, year):
        decision = pending.get(seed.event_id)
        if not decision:
            continue
        if stop.is_set() or not current():
            return
        primary = pages.get(seed.edition_id, {})
        if (
            primary.get("runId") != run
            or primary.get("document", {}).get("id") != decision["documentId"]
        ):
            continue
        try:
            organizer = approved(primary["url"], sources).get("organizer")
            preferred = [
                url
                for url in [*PROFILES, *(s["url"] for s in sources)]
                if organizer and approved(url, sources).get("organizer") == organizer
            ]
            other = discover(
                seed, db, config, stop, primary=primary, preferred=preferred
            )
            if stop.is_set() or other["reason"] == "interrupted":
                return
            result = compare(
                db, seed, primary, {**other, "runId": run}, decision, sources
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
            result = {
                **decision,
                "resolution": dict(
                    state="review",
                    reasons=decision["reasons"],
                    checkedAt=stamp(),
                    message="Не удалось проверить дополнительный документ",
                ),
            }
        with db.connect() as conn:
            db.lock(conn, 20261211)
            latest = db.get_setting(key, {})
            if (
                stop.is_set()
                or not current()
                or latest.get("runId") != run
                or latest.get("policy") != batch["policy"]
                or latest["decisions"].get(seed.event_id) != decision
            ):
                return
            latest["decisions"][seed.event_id] = result
            db.setting(key, latest)

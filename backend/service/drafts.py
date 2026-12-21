"""Generate once per public card. Assemble fresh, read-only selections per user."""

import json
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

from fastapi import HTTPException

from backend.app.catalog import MSK, Entry, parse_time, verification

from .briefs import (
    PROMPT,
    DETAILED_PROMPT,
    refresh_request,
    QUESTIONS,
    Briefs,
    brief_notice,
    cached,
    description,
    fingerprint,
    grounded,
    plain,
    public_brief,
)
from .identity import digest, now, stamp
from .model_client import ModelClient, ModelError, model_identity
from .overview import event_block, message_parts


def generate_briefs(config, entries, db):
    at = now()
    if not entries or any(
        e.isDemo or verification(e, at)[0] != "verified" or parse_time(e.end) <= at
        for e in entries
    ):
        raise ValueError("Only verified current events can be summarized")
    facts = [
        dict(
            id=str(i),
            title=plain(e.title)[:200],
            topics=[plain(t)[:60] for t in e.topics[:10]],
            description=plain(e.description),
        )
        for i, e in enumerate(entries, 1)
    ]
    aliases = {fact["id"]: e.id for fact, e in zip(facts, entries)}
    schema = Briefs.model_json_schema()
    schema["properties"]["events"].update(minItems=len(entries), maxItems=len(entries))
    schema["$defs"]["Brief"]["properties"]["id"]["enum"] = list(aliases)
    client = ModelClient(config, db)
    detailed = any(len(f["description"]) >= 200 for f in facts)
    raw = client.complete(
        [
            {"role": "system", "content": DETAILED_PROMPT if detailed else PROMPT},
            {"role": "user", "content": json.dumps(facts, ensure_ascii=False)},
        ],
        schema,
        "briefs",
        min(4000, 650 * len(entries) + 200),
    )
    result = Briefs.model_validate_json(raw)
    by_id = {b.id: b for b in result.events}
    if len(result.events) != len(entries) or set(by_id) != set(aliases):
        raise ValueError("Mismatched entries")
    output = {}
    for fact in facts:
        item = by_id[fact["id"]]
        if grounded(item, fact["description"]):
            output[aliases[item.id]] = dict(
                text=item.summary.strip(),
                quote=item.quote.strip(),
                question=QUESTIONS[item.angle],
                model=client.last_usage.get("model", config.model_name),
            )
    return output


def compose_draft(config, overview, summaries, week=False):
    start = date.fromisoformat(overview["eventStart"])
    entries = overview["conferences"] + overview["events"]
    if week:
        end = min(start + timedelta(days=7), date(start.year + 1, 1, 1))
        entries = [
            e for e in entries if parse_time(e["start"]).astimezone(MSK).date() < end
        ]
        period = f"На неделю с {start:%d.%m.%Y} по {end - timedelta(days=1):%d.%m.%Y}."
    else:
        period = "Конференции на три месяца и ивенты на две недели."
        if overview.get("conferenceEnd"):
            conf_end = date.fromisoformat(overview["conferenceEnd"])
            event_end = date.fromisoformat(overview["eventEnd"])
            period = f"Конференции с {start:%d.%m.%Y} по {conf_end:%d.%m.%Y}, ивенты по {event_end:%d.%m.%Y}."
    entries.sort(key=lambda e: (parse_time(e["start"]), e["title"], e["id"]))
    blocks = [
        f"Коллеги, добрый день!\n\n{period}\nМероприятий в подборке: {len(entries)}."
        if entries
        else f"{period}\nПроверенных мероприятий на этот период пока нет."
    ]
    used = {}
    for i, e in enumerate(entries, 1):
        block = f"{i}. " + event_block(Entry.model_validate(e), parse_time(overview["asOf"]))
        if summaries.get(e["id"]):
            used[e["id"]] = summaries[e["id"]]
            block += "\n\n" + used[e["id"]]
            if e.get("aiQuestion"):
                block += "\nДля обсуждения в команде · " + e["aiQuestion"]
        blocks.append(block)
    if entries:
        host = urlsplit(config.public_url).hostname
        if host not in ("127.0.0.1", "localhost", "::1"):
            blocks.append(
                "Если планируете участвовать, отметьте «Пойду» в сервисе.\nПолная подборка и календарь — "
                + config.public_url
            )
        else:
            blocks.append(
                "Напишите в ответ, что вас заинтересовало и какие темы хотите обсудить."
            )
    return dict(
        parts=message_parts(blocks, datetime.combine(start, datetime.min.time())),
        model=config.model_name,
        asOf=overview["asOf"],
        briefs=used,
        reviewRequired=bool(used),
        count=len(entries),
        summaryCount=len(used),
        status="ready" if config.model_enabled else "disabled",
        start=start.isoformat(),
        end=(end - timedelta(days=1)).isoformat() if week else None,
    )


def draft_view(config, overview, db):
    # Rebuild from the current verified selection, even if a cached model response
    # arrived after a cancellation or a user changed their filters.
    at = parse_time(overview["asOf"])
    data = dict(overview)
    summaries = {}
    for group in ("conferences", "events"):
        data[group] = []
        for raw in overview[group]:
            entry = Entry.model_validate(raw)
            if (
                entry.isDemo
                or verification(entry, at)[0] != "verified"
                or parse_time(entry.end) <= at
            ):
                continue
            brief = public_brief(db, config, entry)
            data[group].append({**raw, **(brief or brief_notice(db, config, entry))})
            if brief:
                summaries[entry.id] = brief["aiDescription"]
    return {
        **data,
        "aiDraft": compose_draft(config, data, summaries),
        "aiWeek": compose_draft(config, data, summaries, week=True),
    }


def generate_draft(config, overview, db=None):
    """The manual endpoint reuses the same cache and never spends request quota."""
    if not config.model_enabled:
        raise HTTPException(503, "ИИ отключён. Доступна подборка по шаблону.")
    draft = draft_view(config, overview, db)["aiDraft"]
    if not draft["count"]:
        raise HTTPException(422, "В подборке нет проверенных мероприятий")
    return draft


class DigestWorker:
    def __init__(self, db, config, overview):
        self.db, self.config, self.overview = db, config, overview
        self.stop = None

    def run(self):
        if not self.config.model_enabled or (self.stop and self.stop.is_set()):
            return
        at = now()
        retry = self.db.get_setting("brief-retry:" + model_identity(self.config), {})
        if retry.get("after", "") > at.isoformat():
            return
        entries = sorted(
            (
                e
                for e in self.overview.planning.entries()
                if not e.isDemo
                and verification(e, at)[0] == "verified"
                and parse_time(e.end) > at
            ),
            key=lambda e: (parse_time(e.start), e.id),
        )
        pending = []
        for entry in entries:
            if self.stop and self.stop.is_set():
                return
            current = cached(self.db, self.config, entry)
            job = refresh_request(self.db, self.config, entry)
            requested = job.get("status") == "pending"
            if not requested and current and (
                current.get("status") != "retry" or current["retryAt"] > at.isoformat()
            ):
                continue
            key = "ai-summary:" + entry.id
            token = fingerprint(self.config, entry)
            try:
                source = description(self.db, entry)
            except (ValueError, TypeError, KeyError, RecursionError):
                source = ""
            content = digest(
                json.dumps(
                    [
                        DETAILED_PROMPT,
                        model_identity(self.config),
                        entry.title,
                        entry.topics,
                        source,
                    ],
                    ensure_ascii=False,
                )
            )
            previous = self.db.get_setting(key, {})
            same = previous.get("content") == content
            retrying = same and previous.get("status") == "retry"
            if requested:
                if not source:
                    self.db.setting("brief-refresh:" + entry.id, {**job, "status": "failed"})
                    continue
                pending = [(entry.model_copy(update={"description": source}), token, content, False, job)]
                break
            if same and not retrying:
                self.db.setting(key, {**previous, "fingerprint": token})
            elif not source:
                self.db.setting(
                    key, dict(status="no_source", fingerprint=token, content=content)
                )
            else:
                if retrying and same and previous["retryAt"] > at.isoformat():
                    self.db.setting(key, {**previous, "fingerprint": token})
                    continue
                if retrying and pending:
                    continue
                pending.append(
                    (
                        entry.model_copy(update={"description": source}),
                        token,
                        content,
                        retrying,
                        None,
                    )
                )
            if len(pending) == 3 or (pending and pending[-1][3]):
                break
        if not pending or (self.stop and self.stop.is_set()):
            return
        try:
            briefs = generate_briefs(self.config, [p[0] for p in pending], self.db)
        except ModelError as error:
            if error.code not in {"schema", "empty", "incomplete"}:
                # One provider outage must not exhaust the shared monthly allowance.
                self.db.setting(
                    "brief-retry:" + model_identity(self.config),
                    {"after": (now() + timedelta(hours=6)).isoformat()},
                )
                return
            briefs = {}
        except (ValueError, TypeError, KeyError, IndexError):
            # A malformed batch must not block unrelated cards that follow it.
            briefs = {}
        for entry, token, content, retrying, refresh in pending:
            brief = briefs.get(entry.id, {})
            if refresh:
                self.db.setting("brief-refresh:" + entry.id, {
                    **refresh, "status": "ready" if brief else "failed",
                })
                if not brief:
                    continue
            if not brief and not retrying:
                self.db.setting(
                    "ai-summary:" + entry.id,
                    dict(
                        content=content,
                        fingerprint=token,
                        status="retry",
                        retryAt=(now() + timedelta(hours=1)).isoformat(),
                    ),
                )
                continue
            self.db.setting(
                "ai-summary:" + entry.id,
                dict(
                    **brief,
                    content=content,
                    fingerprint=token,
                    status="ready" if brief else "rejected",
                    generatedAt=stamp(),
                ),
            )

"""Atomically apply verified editions without replacing event IDs or personal plans."""

from datetime import timedelta

from backend.app.catalog import Entry, parse_time, verification
from .discovery_jobs import job_key
from .event_changes import queue_event_change
from .identity import digest, identifier, now, stamp
from .registry import DiscoveryInput
from .verification import VERSION, approved, policy_key, protected


def revision(conn, entry):
    conn.execute(
        "INSERT INTO event_revisions(id,event_id,payload,observed_at) VALUES(?,?,?,?)",
        (identifier(), entry.id, entry.model_dump_json(), stamp()),
    )


def card_data(entry):
    # Snapshot hashes and check times can change without altering the event.
    return entry.model_dump(exclude={"checkedAt", "evidence"})


def save(db, conn, old, updated, *, at=None, skip_recipients=()):
    if old is not None and old.id != updated.id:
        raise ValueError("An event update must preserve the event ID")
    if old is not None and card_data(old) == card_data(updated):
        if old != updated:
            conn.execute(
                "UPDATE entries SET payload=? WHERE id=?",
                (updated.model_dump_json(), old.id),
            )
        return "unchanged"
    if old is not None and not conn.execute(
        "SELECT 1 FROM event_revisions WHERE event_id=? LIMIT 1", (old.id,)
    ).fetchone():
        revision(conn, old)
    db.put("entries", updated.id, updated.model_dump())
    revision(conn, updated)
    if old is not None:
        version = conn.execute("SELECT revision FROM entries WHERE id=?", (updated.id,)).fetchone()[0]
        queue_event_change(db, conn, old, updated, version, at or now(), skip_recipients=skip_recipients)
    return "changed"


def prepared_card(conn, old, decision, sources, at, year):
    fields = decision["fields"]
    if (
        decision["status"] == "cancelled"
        and fields["evidence"].get("status") != "EventCancelled"
    ):
        return None
    card = Entry(
        id=old.id,
        service="conference",
        topics=old.topics,
        eventType=old.eventType,
        **fields,
    )
    evidence = card.evidence
    if (
        old.isDemo
        or old.service != "conference"
        or evidence.get("verifiedBy") != VERSION
        or not approved(card.sourceUrl, sources).get("organizer")
        or not card.start
        or parse_time(card.start).year != year
        or verification(card, at)[0] != decision["status"]
        or not card.checkedAt
        or not card.end
        or parse_time(card.end) <= at
    ):
        return None
    checked = parse_time(card.checkedAt)
    if not -timedelta(minutes=5) <= at - checked <= timedelta(hours=72):
        return None
    if old.checkedAt and parse_time(old.checkedAt) > checked:
        return None
    doc_id = decision["documentId"]
    report = decision.get("resolution", {})
    if report:
        if report["state"] != "resolved" or report["primary"]["documentId"] != doc_id:
            return None
        doc_id = report["secondary"]["documentId"]
    if not conn.execute(
        "SELECT 1 FROM source_documents WHERE id=? AND url=? AND content_hash=?",
        (doc_id, card.sourceUrl, evidence["documentHash"]),
    ).fetchone():
        return None
    if (
        old.sourceOfficial
        and old.evidence.get("documentHash") == evidence["documentHash"]
        and old.evidence.get("description")
    ):
        card.description = old.description
        evidence["description"] = old.evidence["description"]
    evidence["editionId"] = decision["editionId"]
    evidence["documentId"] = doc_id
    return card


def run_updates(db, config, stop):
    year = config.catalog_year
    key = f"verification:{year}"
    batch = db.get_setting(key, {})
    if not batch or "publication" in batch or stop.is_set():
        return
    with db.connect() as conn:
        db.lock(conn, 20261211)
        job = db.get_setting(job_key(year), {})
        if (
            job.get("state") != "done"
            or job.get("runId") != batch["runId"]
            or db.get_setting(key) != batch
        ):
            return
        if db.postgres:
            conn.execute("SELECT id FROM sources FOR UPDATE")
        sources = db.rows("sources")
        if policy_key(sources) != batch["policy"]:
            return
        decisions = batch["decisions"]
        if any(
            d["status"] == "disputed" and "resolution" not in d
            for d in decisions.values()
        ):
            return
        counts = {"changed": 0, "unchanged": 0, "protected": 0, "held": 0}
        at = now()
        rows = conn.execute(
            "SELECT c.id,c.event_id,c.seed,e.payload FROM conference_editions c "
            "JOIN entries e ON e.id=c.event_id WHERE c.year=?",
            (year,),
        ).fetchall()
        for row in rows:
            decision = decisions.get(row["event_id"])
            if not decision or decision["status"] not in ("verified", "cancelled"):
                continue
            old = Entry.model_validate_json(row["payload"])
            if protected(old):
                counts["protected"] += 1
                continue
            seed = DiscoveryInput.model_validate_json(row["seed"])
            updated = None
            if (
                old.id == seed.event_id == row["event_id"]
                and decision["editionId"] == row["id"] == seed.edition_id
                and digest(seed.model_dump_json()) == decision.get("seedHash")
            ):
                updated = prepared_card(conn, old, decision, sources, at, year)
            if updated is None:
                counts["held"] += 1
                decision.update(
                    status="pending",
                    reasons=["Перед сохранением требуется повторная проверка выпуска"],
                )
                continue
            counts[save(db, conn, old, updated, at=at)] += 1
            decision["committed"] = True
        batch["publication"] = {**counts, "completedAt": stamp()}
        db.setting(key, batch)

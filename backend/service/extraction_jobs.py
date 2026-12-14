"""One bounded extraction pass per completed discovery. No writes to entries."""

import json
import logging
from pydantic import ValidationError

from .discovery_jobs import results, job_key
from .extraction import (
    VERSION,
    complete_enough,
    extract_chunk,
    prepare,
    requested_fields,
)
from .identity import digest, stamp
from .model_client import ModelClient, ModelError, model_identity
from .registry import discovery_inputs


def result_key(year, edition):
    return f"extraction:{year}:{edition}"


def current_results(db, year, announcements):
    prefix = result_key(year, "")
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT key,value FROM settings WHERE key LIKE ?", (prefix + "%",)
        ).fetchall()
    output = {}
    for row in rows:
        edition = row["key"][len(prefix) :]
        value = json.loads(row["value"])
        current = announcements.get(edition, {})
        if (
            current.get("runId") == value["runId"]
            and current.get("document", {}).get("id") == value["documentId"]
        ):
            output[edition] = value
    return output


def run_extraction(db, config, stop):
    year = config.catalog_year
    job = db.get_setting(job_key(year), {})
    if job.get("state") != "done":
        return
    run = job["runId"]
    progress_key = f"extraction-job:{year}"
    progress = db.get_setting(progress_key, {})
    if progress.get("runId") != run:
        progress = {"runId": run, "calls": 0, "errors": 0}
    elif progress.get("done"):
        return
    announcements = results(db, year)
    client = ModelClient(config, db)
    pending = []
    for seed in discovery_inputs(db, year):
        if stop.is_set():
            return
        a = announcements.get(seed.edition_id, {})
        if (
            a.get("runId") != run
            or a.get("status") != "candidate"
            or not a.get("document")
        ):
            continue
        doc = a["document"]
        key = result_key(year, seed.edition_id)
        previous = db.get_setting(key, {})
        record = dict(
            runId=run,
            documentId=doc["id"],
            version=VERSION,
            checkedAt=stamp(),
            lastAttempt=previous.get("lastAttempt", ""),
            facts=[],
            attempts=[],
            rejected=0,
            status="unavailable",
        )
        try:
            facts, windows = prepare(db, seed, a, config.model_text_chars)
        except (ValueError, KeyError, TypeError, RecursionError, OSError) as exc:
            logging.warning(
                "No usable snapshot for %s (%s)", seed.edition_id, type(exc).__name__
            )
            db.setting(key, record)
            continue
        record.update(facts=facts, status="review" if facts else "no_evidence")
        if windows and not complete_enough(facts):
            record["status"] = "queued" if config.model_enabled else "disabled"
            pending.append(
                (
                    previous.get("lastAttempt", ""),
                    bool(facts),
                    doc["kind"] != "pdf",
                    seed,
                    windows,
                    key,
                    record,
                )
            )
        db.setting(key, record)
    # Give each edition one chance before a second chunk. Process new work first.
    pending.sort(key=lambda item: item[:3])
    for index in range(2):
        for _, _, _, seed, windows, key, record in pending:
            if stop.is_set():
                return
            if (
                index >= len(windows)
                or complete_enough(record["facts"])
                or record["status"] == "error"
            ):
                continue
            window = windows[index]
            requested = requested_fields(record["facts"])
            cache = "evidence-cache:" + digest(
                json.dumps(
                    [
                        VERSION,
                        model_identity(config),
                        seed.edition_id,
                        seed.title,
                        requested,
                        window,
                    ],
                    ensure_ascii=False,
                )
            )
            response = db.get_setting(cache)
            if response is None:
                if (
                    not config.model_enabled
                    or progress["calls"] >= config.extraction_request_limit
                    or progress["errors"] >= 3
                ):
                    if record["status"] == "queued":
                        record.update(
                            status="deferred" if config.model_enabled else "disabled",
                        )
                        db.setting(key, record)
                    continue
                if db.get_setting(job_key(year), {}).get("runId") != run:
                    return
                progress["calls"] += 1
                db.setting(progress_key, progress)
                record["lastAttempt"] = stamp()
                try:
                    response = extract_chunk(client, seed, window, requested)
                except (ModelError, ValidationError) as exc:
                    progress["errors"] += 1
                    db.setting(progress_key, progress)
                    record["attempts"].append({"cached": False, **client.last_usage})
                    record.update(
                        status="error",
                        error="schema"
                        if isinstance(exc, ValidationError)
                        else "provider",
                    )
                    db.setting(key, record)
                    continue
                db.setting(cache, response)
                cached = False
            else:
                cached = True
            record["attempts"].append({"cached": cached, **response["usage"]})
            record["rejected"] += response["rejected"]
            record["facts"].extend(response["facts"])
            record["status"] = "review" if record["facts"] else "no_evidence"
            db.setting(key, record)
    db.setting(progress_key, {**progress, "done": True, "finishedAt": stamp()})

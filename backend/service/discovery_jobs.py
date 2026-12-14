"""One registry pass per schedule or team request. Only the elected worker runs it."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlsplit
import json
import logging

from .discovery import discover, clean_url
from .identity import now, stamp, identifier
from .registry import discovery_inputs
from .schedule import collection_due, next_collection


def job_key(year):
    return f"discovery:{year}"


def queue_discovery(db, year):
    # Caller holds the collection lock.
    key = job_key(year)
    if db.get_setting(key, {}).get("state") in {"queued", "running"}:
        return 0
    count = len(discovery_inputs(db, year))
    if count:
        db.setting(key, {"state": "queued", "total": count, "completed": 0, "found": 0})
    return count


def results(db, year):
    prefix = f"announcement:{year}:"
    with db.connect() as conn:
        # Navigation links are private worker state, not evidence for the UI.
        return {
            r["key"][len(prefix) :]: {
                k: v
                for k, v in json.loads(r["value"]).items()
                if k not in ("frontier", "frontierRoot")
            }
            for r in conn.execute(
                "SELECT key,value FROM settings WHERE key LIKE ?", (prefix + "%",)
            )
        }


def run_due(db, config, stop):
    year = config.catalog_year
    key = job_key(year)
    with db.connect() as conn:
        db.lock(conn, 20261211)
        job = db.get_setting(key, {})
        if job.get("state") not in {"queued", "running"}:
            if not job:
                db.setting(
                    key,
                    {
                        "state": "scheduled",
                        "nextRun": next_collection(
                            now(), config.collection_weekday, config.collection_hour
                        ).isoformat(),
                    },
                )
                return
            if not collection_due(job, now()):
                return
        seeds = discovery_inputs(db, year)
        run_id = job["runId"] if job.get("state") == "running" else identifier()
        previous = results(db, year)
        done = {
            s.edition_id
            for s in seeds
            if previous.get(s.edition_id, {}).get("runId") == run_id
        }
        job = {
            "state": "running",
            "total": len(seeds),
            "completed": len(done),
            "runId": run_id,
            "found": sum(previous[k]["status"] == "candidate" for k in done),
        }
        db.setting(key, job)

    groups = defaultdict(list)
    for seed in seeds:
        if seed.edition_id not in done:
            host = urlsplit(clean_url("", seed.website) or "").hostname
            groups[host].append(seed)

    def visit_host(batch):
        for seed in batch:
            if stop.is_set():
                break
            try:
                result = discover(seed, db, config, stop)
            except Exception:
                logging.warning("Discovery failed for edition %s", seed.edition_id)
                result = {
                    "status": "missing",
                    "reason": "processing_error",
                    "checkedAt": stamp(),
                    "editionId": seed.edition_id,
                }
            old = previous.get(seed.edition_id, {})
            if "document" not in result and (
                old.get("document") or old.get("lastDocument")
            ):
                result["lastDocument"] = old.get("document") or old["lastDocument"]
            if result["reason"] == "interrupted":
                break
            with db.connect() as conn:
                db.lock(conn, 20261211)
                progress = db.get_setting(key)
                if progress.get("runId") != run_id:
                    break
                db.setting(
                    f"announcement:{year}:{seed.edition_id}",
                    {**result, "runId": run_id},
                )
                progress["completed"] += 1
                progress["found"] += int(result["status"] == "candidate")
                db.setting(key, progress)

    if not db.postgres:
        for batch in groups.values():
            visit_host(batch)
    else:
        with ThreadPoolExecutor(max_workers=6) as pool:
            for future in as_completed(
                [pool.submit(visit_host, batch) for batch in groups.values()]
            ):
                future.result()
    with db.connect() as conn:
        db.lock(conn, 20261211)
        progress = db.get_setting(key)
        if progress.get("runId") == run_id and progress["completed"] == len(seeds):
            progress.update(
                state="done",
                finishedAt=stamp(),
                nextRun=next_collection(
                    now(), config.collection_weekday, config.collection_hour
                ).isoformat(),
            )
            db.setting(key, progress)

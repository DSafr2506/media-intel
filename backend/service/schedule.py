"""Weekly collection uses Moscow time, independent of host timezone."""

from datetime import datetime, time, timedelta
from backend.app.catalog import MSK


def next_collection(at, weekday=5, hour=9):
    local = at.astimezone(MSK)
    day = local.date() + timedelta(days=(weekday - local.weekday()) % 7)
    result = datetime.combine(day, time(hour), MSK)
    if result <= local:
        result += timedelta(days=7)
    return result


def collection_due(record, at):
    # Manual requests use UTC, weekly runs use Moscow time.
    value = record.get("nextRun")
    return not value or datetime.fromisoformat(value) <= at


def recover_collections(db, at, weekday=5, hour=9):
    """Called only after obtaining worker leadership, so no collection is active."""
    with db.connect() as conn:
        db.lock(conn, 20261211)
        for source in db.rows("sources"):
            if source.get("status") == "collecting":
                db.put(
                    "sources",
                    source["id"],
                    {
                        **source,
                        "status": "error",
                        "error": "Предыдущий сбор был прерван. Можно повторить вручную или дождаться расписания.",
                        "nextRun": next_collection(at, weekday, hour).isoformat(),
                    },
                )

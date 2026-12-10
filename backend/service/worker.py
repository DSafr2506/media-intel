"""One PostgreSQL-elected worker for collection and Telegram delivery."""

import asyncio
import signal
import threading
from datetime import timedelta
from sqlalchemy import text
from .config import Config
from .storage import Storage
from .identity import Identity, now, stamp
from .bot import TeamBot
from .collection import Collector
from .planning import Planning
from .overview import Overview
from .google_calendar import GoogleCalendar
from .drafts import DigestWorker
from .schedule import next_collection, recover_collections


async def run_worker(config):
    db = Storage(config.database_url.get_secret_value())
    db.ready()
    if not db.postgres:
        db.close()
        raise RuntimeError("The persistent worker requires PostgreSQL")
    leader = db.engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    if not leader.execute(text("SELECT pg_try_advisory_lock(20261212)")).scalar():
        leader.close()
        db.close()
        raise RuntimeError("Another Media Intel worker is already running")
    recover_collections(db, now(), config.collection_weekday, config.collection_hour)
    stop, thread_stop = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    for value in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(value, stop.set)
    bot = TeamBot(
        db,
        config.telegram_token.get_secret_value(),
        Identity(db, config),
        config.public_url,
    )
    collector = Collector(db, config, bot)
    collector.stop = thread_stop

    def collect_due():
        for record in db.rows("sources"):
            if thread_stop.is_set():
                break
            if not record.get("enabled", True) or record.get("nextRun", "") > stamp():
                continue
            record.update(
                lastAttempt=stamp(),
                status="collecting",
                nextRun=next_collection(
                    now(), config.collection_weekday, config.collection_hour
                ).isoformat(),
            )
            db.put("sources", record["id"], record)
            try:
                details = collector.run(record)
                update = {
                    **details,
                    "lastSuccess": stamp(),
                    "status": "ok" if details["count"] else "no_events",
                    "error": "",
                    "failures": 0,
                    "nextRun": next_collection(
                        now(), config.collection_weekday, config.collection_hour
                    ).isoformat(),
                }
            except Exception:
                attempts = min(record.get("failures", 0) + 1, 6)
                update = {
                    "status": "error",
                    "error": "Источник недоступен или формат не поддержан. Сохранены последние сведения.",
                    "failures": attempts,
                    "nextRun": next_collection(
                        now(), config.collection_weekday, config.collection_hour
                    ).isoformat(),
                }
            latest = next(
                (r for r in db.rows("sources") if r["id"] == record["id"]), record
            )
            db.put(
                "sources",
                record["id"],
                {**latest, **update, "lastAttempt": record["lastAttempt"]},
            )

    planning = Planning(db, Identity(db, config))
    google = GoogleCalendar(db, config, planning, Overview(db, planning))
    google.stop = thread_stop
    digests = DigestWorker(db, config, Overview(db, planning))
    digests.stop = thread_stop
    digest_task = None
    google_task = None
    collection_task = None
    try:
        while not stop.is_set():
            leader.execute(
                text("SELECT 1")
            )  # Lost leadership connection stops all new work.
            if collection_task is None or collection_task.done():
                if collection_task is not None:
                    collection_task.result()
                collection_task = asyncio.create_task(asyncio.to_thread(collect_due))
            if google_task is None or google_task.done():
                if google_task is not None:
                    google_task.result()
                google_task = asyncio.create_task(asyncio.to_thread(google.sync_due))
            if digest_task is None or digest_task.done():
                if digest_task is not None:
                    digest_task.result()
                digest_task = asyncio.create_task(asyncio.to_thread(digests.run))
            await bot.tick()
            db.setting("worker", {"lastSeen": stamp(), "bot": bot.status()})
            with db.connect() as conn:
                conn.execute(
                    "DELETE FROM source_documents WHERE observed_at<?",
                    ((now() - timedelta(days=30)).isoformat(),),
                )
                for table, field in (
                    ("sessions", "expires_at"),
                    ("pairings", "expires_at"),
                    ("login_attempts", "until_at"),
                ):
                    conn.execute(f"DELETE FROM {table} WHERE {field}<=?", (stamp(),))
            try:
                await asyncio.wait_for(stop.wait(), timeout=15)
            except asyncio.TimeoutError:
                pass
    finally:
        thread_stop.set()
        try:
            if collection_task:
                await collection_task
            if google_task:
                await google_task
            if digest_task:
                await digest_task
        finally:
            await bot.close()
            leader.close()
            db.close()


if __name__ == "__main__":
    asyncio.run(run_worker(Config.from_env()))

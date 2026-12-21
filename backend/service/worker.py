"""PostgreSQL-elected worker for the catalog graph, digests and Telegram."""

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
from .agent import build_agent
from .schedule import recover_collections


async def run_worker(config, *, telegram_only=False):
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
    if not telegram_only:
        recover_collections(
            db, now(), config.collection_weekday, config.collection_hour
        )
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
    if telegram_only:
        try:
            if not bot.token:
                raise RuntimeError("Telegram is not configured")
            while not stop.is_set():
                leader.execute(text("SELECT 1"))
                await bot.tick()
                db.setting(
                    "telegram-worker", {"lastSeen": stamp(), "bot": bot.status()}
                )
                try:
                    await asyncio.wait_for(stop.wait(), timeout=3)
                except asyncio.TimeoutError:
                    pass
        finally:
            await bot.close()
            leader.close()
            db.close()
        return
    collector = Collector(db, config, bot)
    collector.stop = thread_stop

    planning = Planning(db, Identity(db, config))
    google = GoogleCalendar(db, config, planning, Overview(db, planning))
    google.stop = thread_stop
    agent = build_agent(db, config, collector, google, thread_stop)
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
            if google_task is not None and google_task.done():
                google_task.result()
                google_task = None
            calendar_due = collection_task is not None
            if collection_task is None or collection_task.done():
                if collection_task is not None:
                    calendar_due = "calendar_status" not in collection_task.result()
                collection_task = asyncio.create_task(
                    asyncio.to_thread(agent.invoke, {"trigger": "catalog"})
                )
            if calendar_due and google_task is None:
                # Keep personal plans responsive during a slow website crawl.
                google_task = asyncio.create_task(
                    asyncio.to_thread(agent.invoke, {"trigger": "calendar"})
                )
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
            await asyncio.gather(
                *(task for task in (collection_task, google_task, digest_task) if task),
                return_exceptions=True,
            )
        finally:
            await bot.close()
            leader.close()
            db.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--telegram-only", action="store_true")
    asyncio.run(
        run_worker(Config.from_env(), telegram_only=parser.parse_args().telegram_only)
    )

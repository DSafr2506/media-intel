import asyncio
import hashlib
import json
import logging
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Literal
from urllib.parse import urlsplit
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from .catalog import Entry, MSK, current_time, public_entry, verification
from .collector import SourceSpec, collect, public_host
from .database import Database
from .registry import import_registry
from .config import ROOT, Settings
from .plans import weekly_plan
from .telegram import BotWorker

logging.getLogger("httpx").setLevel(logging.WARNING)
DEMO_NOW = datetime(2027, 5, 10, 9, tzinfo=MSK)


class PlanFilters(BaseModel):
    cities: list[Literal["moscow", "spb", "online"]] = Field(
        default_factory=lambda: ["moscow"], min_length=1, max_length=3
    )
    services: list[Literal["conference", "local"]] = Field(
        default_factory=lambda: ["conference", "local"], min_length=1, max_length=2
    )
    topics: list[str] = Field(default_factory=list, max_length=20)
    day: date | None = None
    dataset: Literal["demo", "live"] = "live"


class Schedule(BaseModel):
    hour: int = Field(default=9, ge=0, le=23)
    minute: int = Field(default=0, ge=0, le=59)


def demo_entries():
    path = ROOT / "frontend/src/data/local-events.json"
    return [Entry.model_validate(x) for x in json.loads(path.read_text())]


def create_app(db_path=None, bot_token=None, allowed=None, jobs=None, *, settings=None):
    config = settings or Settings.from_env()
    overrides = {}
    if db_path is not None:
        overrides["database_path"] = db_path
    if bot_token is not None:
        overrides["telegram_token"] = bot_token
    if allowed is not None:
        overrides["telegram_allowed"] = tuple(allowed)
    if jobs is not None:
        overrides["jobs_enabled"] = jobs
    # model_dump excludes secrets; restore only for validated reconstruction.
    values = {
        **config.model_dump(),
        "telegram_token": config.telegram_token,
        **overrides,
    }
    config = Settings.model_validate(values)
    db = bot = None
    collection_lock = asyncio.Lock()
    active_jobs = set()

    async def collect_sources():
        if collection_lock.locked():
            return
        async with collection_lock:
            for record in db.rows("sources"):
                if not record.get("enabled", True):
                    continue
                now = current_time()
                record["lastAttempt"] = now.isoformat()
                try:
                    source = SourceSpec.model_validate(record)
                    result = await asyncio.to_thread(collect, source, now)
                    old_entries = {
                        e["id"]: Entry.model_validate(e) for e in db.rows("entries")
                    }
                    for entry in result:
                        old = old_entries.get(entry.id)
                        db.put("entries", entry.id, entry.model_dump())
                        bot.queue_change(old, entry)
                    record.update(
                        lastSuccess=now.isoformat(),
                        count=len(result),
                        error="",
                        status="ok" if result else "no_structured_events",
                    )
                except Exception as exc:
                    # No credentials are accepted in source URLs. Bounded message, no traceback in UI.
                    record.update(error=str(exc)[:240], status="error")
                db.put("sources", record["id"], record)
                await asyncio.sleep(
                    5
                )  # Sequential polite collection; no concurrent jobs.

    scheduler = None

    async def scheduled_job(job):
        task = asyncio.current_task()
        active_jobs.add(task)
        try:
            await job()
        finally:
            active_jobs.discard(task)

    @asynccontextmanager
    async def lifespan(app):
        nonlocal db, bot, scheduler
        db = bot = scheduler = None
        app.state.ready = False
        try:
            db = Database(config.database_path)
            if db.get_setting("schedule") is None:
                value = Schedule(hour=config.weekly_hour, minute=config.weekly_minute)
                db.setting("schedule", value.model_dump())
            import_registry(db)
            bot = BotWorker(
                db,
                config.telegram_token.get_secret_value(),
                config.telegram_allowed,
                config.public_app_url,
            )
            app.state.db, app.state.bot = db, bot
            if config.jobs_enabled:
                scheduler = AsyncIOScheduler(timezone=MSK)
                scheduler.add_job(
                    scheduled_job,
                    "interval",
                    seconds=15,
                    args=[bot.tick],
                    max_instances=1,
                    coalesce=True,
                )
                scheduler.add_job(
                    scheduled_job,
                    "cron",
                    day_of_week="mon",
                    hour=1,
                    args=[collect_sources],
                    max_instances=1,
                    coalesce=True,
                )
                scheduler.add_job(
                    scheduled_job,
                    "cron",
                    hour=3,
                    args=[collect_sources],
                    max_instances=1,
                    coalesce=True,
                )
                scheduler.start()
            app.state.ready = True
            yield
        finally:
            app.state.ready = False
            if scheduler is not None and scheduler.running:
                scheduler.shutdown(wait=False)
                await asyncio.sleep(0)
            tasks = list(active_jobs)
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            if bot is not None:
                await bot.close()

    app = FastAPI(
        title="Media Intel — конференции, ивенты, Telegram", lifespan=lifespan
    )
    app.state.ready = False
    app.state.settings = config
    app.state.collect_sources = collect_sources

    @app.middleware("http")
    async def local_api_guard(request: Request, call_next):
        # This release is a single-user local service. Keep mutating API same-origin.
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if origin and urlsplit(origin).hostname not in {"127.0.0.1", "localhost"}:
                return JSONResponse(
                    {"detail": "Доступ разрешён только из локального интерфейса"}, 403
                )
            if request.headers.get("x-media-intel") != "local":
                return JSONResponse(
                    {"detail": "Отсутствует заголовок локального приложения"}, 403
                )
        return await call_next(request)

    @app.get("/api/health/live")
    def liveness():
        return {"ok": True}

    @app.get("/api/health")
    @app.get("/api/health/ready")
    def health():
        healthy = app.state.ready
        if healthy:
            try:
                db.check_ready()
            except Exception:
                # Probe responses must never expose paths, credentials or SQL.
                healthy = False
        running = bool(scheduler is not None and scheduler.running)
        healthy = healthy and (not config.jobs_enabled or running)
        return JSONResponse(
            {"ok": healthy, "mode": config.environment, "scheduler": running},
            status_code=200 if healthy else 503,
        )

    @app.get("/api/events")
    def events(dataset: Literal["demo", "live"] = "live"):
        now = DEMO_NOW if dataset == "demo" else current_time()
        entries = (
            demo_entries()
            if dataset == "demo"
            else [Entry.model_validate(x) for x in db.rows("entries")]
        )
        return {
            "entries": [public_entry(e, now) for e in entries],
            "asOf": now.isoformat(),
            "dataset": dataset,
        }

    @app.post("/api/weekly-plan")
    def preview(filters: PlanFilters):
        now = DEMO_NOW if filters.dataset == "demo" else current_time()
        entries = demo_entries() if filters.dataset == "demo" else bot.entries()
        return weekly_plan(
            entries,
            filters.model_dump(),
            filters.day or now.astimezone(MSK).date(),
            now,
        )

    @app.get("/api/telegram/status")
    def bot_status():
        return bot.status()

    @app.put("/api/telegram/schedule")
    def schedule(value: Schedule):
        db.setting("schedule", value.model_dump())
        return bot.status()

    @app.get("/api/sources")
    def sources():
        return {"sources": db.rows("sources")}

    @app.post("/api/sources")
    def add_source(source: SourceSpec, background: BackgroundTasks):
        try:
            public_host(source.url)
        except (ValueError, OSError):
            raise HTTPException(422, "Адрес должен вести на публичную HTTPS-страницу")
        if not source.official:
            raise HTTPException(
                422, "Для проверенной афиши подключайте первоисточник организатора"
            )
        key = hashlib.sha256(source.url.encode()).hexdigest()[:20]
        previous = next((s for s in db.rows("sources") if s["id"] == key), None)
        record = {
            **(previous or {}),
            **source.model_dump(),
            "id": key,
            "enabled": True,
            "status": "queued",
        }
        db.put("sources", key, record)
        background.add_task(collect_sources)
        return record

    @app.post("/api/sources/collect")
    async def run_collection():
        await collect_sources()
        return {"sources": db.rows("sources")}

    dist = ROOT / "frontend/dist"
    if dist.exists():
        app.mount(
            "/assets",
            StaticFiles(directory=dist / "assets", check_dir=False),
            name="assets",
        )

        @app.get("/")
        def index():
            return FileResponse(dist / "index.html")

    return app


app = create_app()

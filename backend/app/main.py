import asyncio
import hashlib
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from dotenv import load_dotenv
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from .catalog import Entry, MSK, current_time, public_entry, verification
from .collector import SourceSpec, collect, public_host
from .database import Database
from .plans import weekly_plan
from .telegram import BotWorker

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / 'backend/.env')
logging.getLogger('httpx').setLevel(logging.WARNING)
DEMO_NOW = datetime(2027, 5, 10, 9, tzinfo=MSK)


class PlanFilters(BaseModel):
    cities: list[Literal['moscow', 'spb', 'online']] = Field(default_factory=lambda: ['moscow'], min_length=1, max_length=3)
    services: list[Literal['conference', 'local']] = Field(default_factory=lambda: ['conference', 'local'], min_length=1, max_length=2)
    topics: list[str] = Field(default_factory=list, max_length=20)
    day: date | None = None
    dataset: Literal['demo', 'live'] = 'live'


class Schedule(BaseModel):
    hour: int = Field(default=9, ge=0, le=23)
    minute: int = Field(default=0, ge=0, le=59)


def demo_entries():
    path = ROOT / 'frontend/src/data/local-events.json'
    return [Entry.model_validate(x) for x in json.loads(path.read_text())]


def import_registry(db):
    source = json.loads((ROOT / 'frontend/src/data/registry.json').read_text())
    existing = {e['id'] for e in db.rows('entries')}
    months = {name: n for n, name in enumerate(['январь','февраль','март','апрель','май','июнь','июль','август','сентябрь','октябрь','ноябрь','декабрь'], 1)}
    import re
    for raw in source['editions']:
        if raw['id'] in existing:
            continue
        start = end = None
        match = re.fullmatch(r'(\d{1,2})(?:\s*[-–]\s*(\d{1,2}))?', raw['dateRaw'].strip())
        month = months.get(raw.get('month', '').lower())
        if match and month:
            try:
                start_date = datetime(int(raw['year']), month, int(match[1]), tzinfo=MSK)
                end_date = datetime(int(raw['year']), month, int(match[2] or match[1]), tzinfo=MSK) + timedelta(days=1)
                if end_date > start_date:
                    start, end = start_date.isoformat(), end_date.isoformat()
            except ValueError:
                pass
        city_raw = raw.get('city', '')
        city = {'москва': 'moscow', 'санкт-петербург': 'spb', 'онлайн': 'online'}.get(city_raw.lower(), 'other')
        e = Entry(id=raw['id'], service='conference', title=raw['title'], eventType='conference', city=city,
                  cityLabel=city_raw, start=start, end=end, allDay=True, sourceUrl=raw.get('website') or '',
                  status='pending', description=raw.get('description') or '', price=raw.get('priceRaw') or 'Стоимость уточняется')
        db.put('entries', e.id, e.model_dump())


def create_app(db_path=None, bot_token=None, allowed=None, jobs=True):
    db = Database(db_path or ROOT / 'backend/data/media-intel.sqlite3')
    token = os.getenv('TELEGRAM_BOT_TOKEN', '') if bot_token is None else bot_token
    allowed = allowed if allowed is not None else [x.strip() for x in os.getenv('TELEGRAM_ALLOWED_CHAT_IDS', '').split(',') if x.strip()]
    bot = BotWorker(db, token, allowed, os.getenv('PUBLIC_APP_URL', ''))
    if db.get_setting('schedule') is None:
        try:
            schedule = Schedule(hour=int(os.getenv('TELEGRAM_WEEKLY_HOUR', '9')), minute=int(os.getenv('TELEGRAM_WEEKLY_MINUTE', '0')))
        except ValueError:
            schedule = Schedule()
        db.setting('schedule', schedule.model_dump())
    import_registry(db)
    collection_lock = asyncio.Lock()

    async def collect_sources():
        if collection_lock.locked():
            return
        async with collection_lock:
            for record in db.rows('sources'):
                if not record.get('enabled', True):
                    continue
                now = current_time()
                record['lastAttempt'] = now.isoformat()
                try:
                    source = SourceSpec.model_validate(record)
                    result = await asyncio.to_thread(collect, source, now)
                    old_entries = {e['id']: Entry.model_validate(e) for e in db.rows('entries')}
                    for entry in result:
                        old = old_entries.get(entry.id)
                        db.put('entries', entry.id, entry.model_dump())
                        bot.queue_change(old, entry)
                    record.update(lastSuccess=now.isoformat(), count=len(result), error='', status='ok' if result else 'no_structured_events')
                except Exception as exc:
                    # No credentials are accepted in source URLs. Bounded message, no traceback in UI.
                    record.update(error=str(exc)[:240], status='error')
                db.put('sources', record['id'], record)
                await asyncio.sleep(5)  # Sequential polite collection; no concurrent jobs.

    scheduler = AsyncIOScheduler(timezone=MSK)

    @asynccontextmanager
    async def lifespan(app):
        if jobs:
            scheduler.add_job(bot.tick, 'interval', seconds=15, max_instances=1, coalesce=True)
            scheduler.add_job(collect_sources, 'cron', day_of_week='mon', hour=1, max_instances=1, coalesce=True)
            scheduler.add_job(collect_sources, 'cron', hour=3, max_instances=1, coalesce=True)
            scheduler.start()
        yield
        if jobs:
            scheduler.shutdown(wait=False)
        await bot.close()

    app = FastAPI(title='Media Intel — конференции, ивенты, Telegram', lifespan=lifespan)
    app.state.db, app.state.bot, app.state.collect_sources = db, bot, collect_sources

    @app.middleware('http')
    async def local_api_guard(request: Request, call_next):
        # This release is a single-user local service. Keep mutating API same-origin.
        if request.method not in {'GET', 'HEAD', 'OPTIONS'}:
            origin = request.headers.get('origin')
            if origin and urlsplit(origin).hostname not in {'127.0.0.1', 'localhost'}:
                from fastapi.responses import JSONResponse
                return JSONResponse({'detail': 'Доступ разрешён только из локального интерфейса'}, 403)
            if request.headers.get('x-media-intel') != 'local':
                from fastapi.responses import JSONResponse
                return JSONResponse({'detail': 'Отсутствует заголовок локального приложения'}, 403)
        return await call_next(request)

    @app.get('/api/health')
    def health():
        return {'ok': True, 'mode': 'local', 'scheduler': scheduler.running}

    @app.get('/api/events')
    def events(dataset: Literal['demo', 'live'] = 'live'):
        now = DEMO_NOW if dataset == 'demo' else current_time()
        entries = demo_entries() if dataset == 'demo' else [Entry.model_validate(x) for x in db.rows('entries')]
        return {'entries': [public_entry(e, now) for e in entries], 'asOf': now.isoformat(), 'dataset': dataset}

    @app.post('/api/weekly-plan')
    def preview(filters: PlanFilters):
        now = DEMO_NOW if filters.dataset == 'demo' else current_time()
        entries = demo_entries() if filters.dataset == 'demo' else bot.entries()
        return weekly_plan(entries, filters.model_dump(), filters.day or now.astimezone(MSK).date(), now)

    @app.get('/api/telegram/status')
    def bot_status():
        return bot.status()

    @app.put('/api/telegram/schedule')
    def schedule(value: Schedule):
        db.setting('schedule', value.model_dump())
        return bot.status()

    @app.get('/api/sources')
    def sources():
        return {'sources': db.rows('sources')}

    @app.post('/api/sources')
    def add_source(source: SourceSpec, background: BackgroundTasks):
        try:
            public_host(source.url)
        except (ValueError, OSError):
            raise HTTPException(422, 'Адрес должен вести на публичную HTTPS-страницу')
        if not source.official:
            raise HTTPException(422, 'Для проверенной афиши подключайте первоисточник организатора')
        key = hashlib.sha256(source.url.encode()).hexdigest()[:20]
        previous = next((s for s in db.rows('sources') if s['id'] == key), None)
        record = {**(previous or {}), **source.model_dump(), 'id': key, 'enabled': True, 'status': 'queued'}
        db.put('sources', key, record)
        background.add_task(collect_sources)
        return record

    @app.post('/api/sources/collect')
    async def run_collection():
        await collect_sources()
        return {'sources': db.rows('sources')}

    dist = ROOT / 'frontend/dist'
    if dist.exists():
        app.mount('/assets', StaticFiles(directory=dist / 'assets'), name='assets')

        @app.get('/')
        def index():
            return FileResponse(dist / 'index.html')
    return app


app = create_app()

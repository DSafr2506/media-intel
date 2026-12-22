import asyncio
import hashlib
import json
import logging
import secrets
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from fastapi import Header, Body, FastAPI, Request, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, HTMLResponse, FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
from backend.app.deadlines import deadline_info
from backend.app.catalog import Entry, public_entry
from backend.app.collector import SourceSpec, public_host
from backend.app.plans import weekly_plan
from .config import Config
from .contracts import MAX_BATCH_ROWS, MAX_FILE, ConflictReminders
from . import reminders, team_attendance, team_talks
from .event_decision import decide_event
from .import_queue import ImportQueue
from .internal_import import interval as internal_interval
from .updates import save as save_entry
from .imports import process as import_document
from .confirmations import annotate, confirmed, fingerprint
from .publications import publication
from .publication_edits import PostEditRequest, revise_choice
from .publication_options import (
    Options,
    Publication,
    Template,
    Record,
    library,
    mutate,
    periods,
)
from .briefs import public_brief, brief_notice, refresh_request, fingerprint as brief_fingerprint
from .drafts import generate_draft
from .extraction_jobs import current_results
from .verification import decisions_for, apply_decision
from .discovery_jobs import job_key, queue_discovery, results as discovery_results
from .storage import Storage
from .identity import Identity, digest, stamp, identifier, now
from .planning import Planning, PlanInput
from .overview import Overview, OverviewPreferences
from .calendar import calendar_feed, snapshot
from .models import MODEL_CANDIDATES
from .google_calendar import GoogleCalendar
from .google_busy import availability


class OAuthAccessFilter(logging.Filter):
    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) == 5:
            args = list(record.args)
            if str(args[2]).split("?")[0] == "/api/me/google/callback":
                args[2] = "/api/me/google/callback"
                record.args = tuple(args)
        return True


logging.getLogger("uvicorn.access").addFilter(OAuthAccessFilter())

ROOT = Path(__file__).resolve().parents[2]


class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128, repr=False)


class Join(Login):
    token: str = Field(max_length=128, repr=False)
    name: str = Field(min_length=1, max_length=100)


class Invite(BaseModel):
    role: Literal["member", "editor"] = "member"


class PasswordChange(BaseModel):
    token: str = Field(default="", max_length=128, repr=False)
    password: str = Field(min_length=12, max_length=128, repr=False)


class ReminderSettings(BaseModel):
    days: list[Literal[1, 3, 7, 14]] = Field(max_length=4)


class Subscription(BaseModel):
    cities: list[Literal["moscow", "spb", "online"]] = Field(min_length=1, max_length=3)
    services: list[Literal["conference", "local"]] = Field(min_length=1, max_length=2)
    topics: list[
        Literal[
            "ai",
            "recsys",
            "it",
            "startups",
            "marketing",
            "media",
            "business",
            "science",
        ]
    ] = Field(default_factory=list, max_length=8)
    active: bool = True


class SourceInput(SourceSpec):
    discover: bool = True
    organizer: str = Field(default="", max_length=300)
    eventZone: str = Field(default="", max_length=80)
    eventCity: str = Field(default="", max_length=120)
    eventCountry: str = Field(default="", max_length=120)


class CardRevision(BaseModel):
    revision: str = Field(max_length=128)


class InternalSchedule(CardRevision):
    start: str = Field(max_length=32)
    end: str = Field(default="", max_length=32)
    zone: str = Field(max_length=80)


class Confirmation(CardRevision):
    confirmed: bool


class Review(BaseModel):
    revision: str = Field(max_length=128)
    confirmed: Literal[True]
    start: str | None
    end: str | None
    address: str = Field(max_length=1000)
    status: Literal["active", "cancelled", "pending", "disputed"]
    evidence: dict[Literal["date", "location", "status"], str]


class FeedOptions(BaseModel):
    mode: Literal["plan", "overview"] = "plan"


class GoogleOptions(FeedOptions):
    target: Literal["app", "primary"] = "primary"


class Pair(BaseModel):
    token: str = Field(max_length=128, repr=False)
    name: str = Field(default="Mac", min_length=1, max_length=100)


class DeviceResult(BaseModel):
    id: str = Field(max_length=128)
    revision: str = Field(max_length=128)
    status: Literal["applied", "removed", "conflict", "error"]
    externalId: str = Field(default="", max_length=1000)
    overlap: bool = False


class Acknowledge(BaseModel):
    results: list[DeviceResult] = Field(max_length=500)


def revision(entry):
    return hashlib.sha256(
        json.dumps(entry, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def create_service(config=None):
    config = config or Config.from_env()

    @asynccontextmanager
    async def lifespan(app):
        db = Storage(config.database_url.get_secret_value())
        try:
            db.ready()
            if config.environment == "production" and db.get_setting(
                "test_seed", False
            ):
                raise RuntimeError("Test-seeded databases cannot be used in production")
            if (
                config.environment == "production"
                and not (ROOT / "frontend/dist/assets").is_dir()
            ):
                raise RuntimeError("Build the frontend before starting production")
            app.state.db = db
            app.state.config = config
            app.state.identity = Identity(db, config)
            app.state.planning = Planning(db, app.state.identity)
            app.state.overview = Overview(db, app.state.planning)
            app.state.google = GoogleCalendar(
                db, config, app.state.planning, app.state.overview
            )
            queue = app.state.import_queue = ImportQueue(app)

            async def cleanup():
                while True:
                    await asyncio.sleep(60)
                    try:
                        await asyncio.to_thread(queue.cleanup)
                    except Exception:
                        logging.getLogger("media_intel").error("Import cleanup failed, retrying in one minute")

            await asyncio.to_thread(queue.cleanup)
            task = asyncio.create_task(cleanup())
            alerts = asyncio.create_task(reminders.run(db, app.state.google))
            try:
                yield
            finally:
                task.cancel()
                alerts.cancel()
                await asyncio.gather(task, alerts, return_exceptions=True)
                await asyncio.to_thread(queue.pool.shutdown)
        finally:
            db.close()

    app = FastAPI(title="Media Intel", lifespan=lifespan, docs_url=None, redoc_url=None)
    host = urlsplit(config.public_url).hostname
    hosts = (
        [host]
        if config.environment == "production"
        else [host, "127.0.0.1", "localhost", "testserver"]
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)

    @app.middleware("http")
    async def security(request, call_next):
        request_id = identifier()
        allowed = {config.public_url.rstrip("/")}
        if config.environment != "production":
            allowed.update(
                {"http://127.0.0.1:5173", "http://localhost:5173", "http://testserver"}
            )
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and origin not in allowed:
                return JSONResponse({"detail": "Недопустимый источник запроса"}, 403)
            limit = MAX_FILE if request.url.path.startswith('/api/imports/') else 262144
            length, chunks = 0, []
            async for chunk in request.stream():
                length += len(chunk)
                if length > limit:
                    return JSONResponse({"detail": "Слишком большой запрос"}, 413)
                chunks.append(chunk)
            request._body = b"".join(chunks)
        try:
            response = await call_next(request)
        except Exception as exc:
            logging.getLogger("media_intel").error(
                "request_failed id=%s type=%s", request_id, type(exc).__name__
            )
            response = JSONResponse(
                {
                    "detail": "Внутренняя ошибка. Повторите запрос позже.",
                    "requestId": request_id,
                },
                500,
            )
        response.headers.update(
            {
                "X-Request-ID": request_id,
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store",
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'",
            }
        )
        if config.environment == "production":
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return JSONResponse(
            {
                "detail": [
                    {"loc": e["loc"], "msg": e["msg"], "type": e["type"]}
                    for e in exc.errors()
                ]
            },
            422,
        )

    def user(request):
        return app.state.identity.require(request)

    def editor(request):
        actor = user(request)
        if actor["role"] not in ("admin", "editor"):
            raise HTTPException(403, "Нужны права редактора")
        return actor

    def admin(request):
        actor = user(request)
        if actor["role"] != "admin":
            raise HTTPException(403, "Нужны права администратора")
        return actor

    def device(request):
        header = request.headers.get("authorization", "")
        if not header.startswith("Bearer "):
            raise HTTPException(401, "Подключите устройство заново")
        with app.state.db.connect() as conn:
            row = conn.execute(
                "SELECT d.* FROM devices d JOIN users u ON u.id=d.user_id WHERE d.id=? AND u.active=1",
                (digest(header[7:]),),
            ).fetchone()
            if not row:
                raise HTTPException(401, "Устройство отключено")
            conn.execute(
                "UPDATE devices SET last_seen=? WHERE id=?", (stamp(), row["id"])
            )
        return row

    @app.get("/api/system")
    def system():
        return {
            "mode": "team",
            "version": "1.0",
            "calendarDownload": (
                ROOT / "apps/mac-calendar/dist/MediaIntelCalendar.zip"
            ).is_file(),
        }

    @app.get("/api/health/live")
    def live():
        return {"ok": True}

    @app.get("/api/health/ready")
    def ready():
        try:
            app.state.db.ready()
            worker = app.state.db.get_setting("worker", {})
            fresh = (
                worker.get("lastSeen", "") > (now() - timedelta(seconds=90)).isoformat()
            )
            ok = config.environment != "production" or fresh
            return JSONResponse({"ok": ok, "worker": fresh}, 200 if ok else 503)
        except Exception:
            return JSONResponse({"ok": False}, 503)

    @app.post("/api/auth/login")
    def login(value: Login, request: Request, response: Response):
        token, csrf, actor = app.state.identity.login(
            value.email,
            value.password,
            request.client.host if request.client else "unknown",
        )
        response.set_cookie(
            "media_session",
            token,
            max_age=config.session_hours * 3600,
            httponly=True,
            secure=config.environment == "production",
            samesite="lax",
            path="/",
        )
        return {**actor, "csrf": csrf}

    @app.post("/api/auth/join", status_code=201)
    def join(value: Join):
        app.state.identity.accept(value.token, value.email, value.password, value.name)
        return {"ok": True}

    @app.post("/api/auth/reset")
    def reset(value: PasswordChange):
        with app.state.db.connect() as conn:
            app.state.db.lock(conn)
            target = app.state.identity.consume_pairing(value.token, "password", conn)
            conn.execute(
                "UPDATE users SET password=? WHERE id=?",
                (app.state.identity.hasher.hash(value.password), target),
            )
            conn.execute("DELETE FROM sessions WHERE user_id=?", (target,))
            app.state.identity.audit(target, "password.reset", target)
        return {"ok": True}

    @app.get("/api/auth/me")
    def me(request: Request):
        return user(request)

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response):
        user(request)
        with app.state.db.connect() as conn:
            conn.execute(
                "DELETE FROM sessions WHERE id=?",
                (digest(request.cookies.get("media_session", "")),),
            )
        response.delete_cookie("media_session", path="/")
        return {"ok": True}

    def card_brief(entry, actor):
        info = public_brief(app.state.db, config, entry) or brief_notice(app.state.db, config, entry)
        if actor["role"] in ("editor", "admin") and (
            info.get("aiDescription") or info.get("aiStatus") == "rejected"
        ):
            info["aiRefresh"] = refresh_request(app.state.db, config, entry).get("status", "available")
        return info

    @app.get("/api/imports/options")
    def import_options(request: Request):
        editor(request)
        fallback = config.openrouter_fallback()
        return {"aiEnabled":config.model_enabled, "model":config.model_name,
                "provider":urlsplit(config.model_url).hostname, "year":config.catalog_year,
                "fallback": {"provider": urlsplit(fallback.model_url).hostname, "model": fallback.model_name}
                if fallback else None}

    @app.post("/api/imports/batches", status_code=201)
    def create_batch(request: Request, idempotency_key: str = Header(min_length=1,max_length=128),
                     allow_external_ai: bool = Body(False, embed=True, alias="allowExternalAi", strict=True),
                     mode: Literal["conference", "internal", "program"] = Body("conference"),
                     staff_names: str = Body("", alias="staffNames", max_length=5000)):
        return app.state.import_queue.create(editor(request)["id"], idempotency_key, allow_external_ai, mode, staff_names)

    @app.post("/api/imports/batches/{batch_id}/files", status_code=202)
    def upload_file(request: Request, batch_id: str, x_filename: str = Header(max_length=3000),
                    data: bytes = Body(media_type="application/octet-stream")):
        return app.state.import_queue.upload(editor(request)["id"], batch_id, x_filename, data)

    @app.post("/api/imports/batches/{batch_id}/process", status_code=202)
    def start_batch(request: Request, batch_id: str):
        return app.state.import_queue.seal(editor(request)["id"], batch_id)

    @app.get("/api/imports/batches/{batch_id}")
    def batch_status(request: Request, batch_id: str):
        return app.state.import_queue.status(editor(request)["id"], batch_id)

    @app.delete("/api/imports/batches/{batch_id}")
    def cancel_batch(request: Request, batch_id: str):
        return app.state.import_queue.cancel(editor(request)["id"], batch_id)

    @app.get("/api/imports/batches/{batch_id}/preview")
    def preview_batch(request: Request, batch_id: str):
        return app.state.import_queue.review(editor(request), batch_id)

    @app.post("/api/imports/batches/{batch_id}/apply")
    def apply_batch(request: Request, batch_id: str, if_match: str = Header(max_length=64),
                    selection: list[int] = Body(min_length=1, max_length=MAX_BATCH_ROWS)):
        return app.state.import_queue.review(editor(request), batch_id, if_match, selection)

    @app.post("/api/imports/{kind}/preview")
    def preview_import(kind: str, request: Request, data: bytes = Body(media_type="application/octet-stream")):
        return import_document(app, editor(request), data, kind)

    @app.post("/api/imports/{kind}/apply")
    def apply_import(kind: str, request: Request, data: bytes = Body(media_type="application/octet-stream")):
        return import_document(
            app, editor(request), data, kind,
            request.headers.get("if-match", ""), request.headers.get("x-selected-rows", "")
        )

    @app.get("/api/events")
    def events(request: Request):
        actor = user(request)
        registry = {}
        confirmations = app.state.db.get_setting("event-confirmations", {})
        decisions = decisions_for(app.state.db, config.catalog_year)
        announcements = discovery_results(app.state.db, config.catalog_year)
        extractions = (
            current_results(app.state.db, config.catalog_year, announcements)
            if actor["role"] in ("editor", "admin")
            else {}
        )
        with app.state.db.connect() as conn:
            for row in conn.execute(
                "SELECT id,series_id,event_id,seed FROM conference_editions WHERE year=?",
                (config.catalog_year,),
            ):
                seed = json.loads(row["seed"])
                date = seed["dateRaw"].strip()
                registry[row["event_id"]] = {
                    "seriesId": row["series_id"],
                    "registryCountry": seed.get("country", ""),
                    "editionId": row["id"],
                    "announcement": announcements.get(row["id"]),
                    "extraction": extractions.get(row["id"]),
                    "resolution": decisions.get(row["event_id"], {}).get("resolution")
                    if actor["role"] in ("editor", "admin")
                    else None,
                    "verificationIssues": decisions.get(row["event_id"], {}).get(
                        "reasons", []
                    ),
                    "fieldChecks": decisions.get(row["event_id"], {}).get("fieldChecks"),
                    "registryDate": (
                        f"{seed['month']} {seed['year']} · {date}"
                        if date and date.casefold() != "tbd"
                        else None
                    ),
                }
        at = now()
        attendance = app.state.db.get_setting(team_attendance.KEY, {})
        talks = app.state.db.get_setting(team_talks.KEY, {})
        with app.state.db.connect() as conn:
            team = team_attendance.members(conn)
        google_sync = app.state.google.plan_sync_status(actor["id"])
        return {
            "teamMembers": [{"id": uid, "name": name} for uid, name in team.items()]
            if actor["role"] in ("editor", "admin") else [],
            "publicationPeriods": periods(at, config.catalog_year),
            "entries": [
                {
                    **public_entry(e, at),
                    "deadline": deadline_info(e, at),
                    **registry.get(e.id, {}),
                    **card_brief(e, actor),
                    "revision": revision(e.model_dump()),
                    "manualConfirmation": confirmed(e, confirmations),
                    "teamAttendance": team_attendance.view(attendance.get(e.id, {}), team, actor["id"]),
                    "teamTalks": team_talks.view(talks.get(e.id, {}), team, actor["id"], e.id, google_sync),
                    "googlePlanSync": google_sync.get(e.id),
                    "eventDecision": decide_event(e, at),
                }
                for e in app.state.planning.entries(include_undated=True)
            ],
            "asOf": stamp(),
        }

    @app.put("/api/events/{event_id}/internal-schedule")
    def update_internal_schedule(event_id: str, value: InternalSchedule, request: Request):
        actor = editor(request)
        db = app.state.db
        with db.connect() as conn:
            db.lock(conn, 20261211)
            entry = current_card(event_id, value)
            if not entry.isInternal or entry.status == "cancelled":
                raise HTTPException(404, "Внутреннее мероприятие недоступно.")
            try:
                start, end, all_day, zone, _ = internal_interval(value.model_dump(), config.catalog_year)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            save_entry(db, conn, entry, entry.model_copy(update={
                "start": start.isoformat(), "end": end.isoformat(), "allDay": all_day, "eventZone": zone,
            }))
            app.state.identity.audit(actor["id"], "internal.reschedule", event_id)
            return {"ok": True}

    @app.put("/api/events/{event_id}/internal-cancellation")
    def cancel_internal_event(event_id: str, value: CardRevision, request: Request):
        actor = editor(request)
        db = app.state.db
        with db.connect() as conn:
            db.lock(conn, 20261211)
            entry = current_card(event_id, value)
            if not entry.isInternal:
                raise HTTPException(404, "Внутреннее мероприятие недоступно.")
            if entry.status != "cancelled":
                save_entry(db, conn, entry, entry.model_copy(update={"status": "cancelled"}))
                app.state.identity.audit(actor["id"], "internal.cancel", event_id)
            return {"ok": True}

    @app.put("/api/events/{event_id}/team-attendance")
    def update_team_attendance(event_id: str, value: team_attendance.AttendanceInput, request: Request):
        return team_attendance.update(app.state.planning, event_id, editor(request), value)

    @app.put("/api/events/{event_id}/team-talks")
    def update_team_talks(event_id: str, value: team_talks.TalksInput, request: Request):
        return team_talks.update(app.state.planning, event_id, editor(request), value)

    def prepare_post(uid, choice):
        confirmations = app.state.db.get_setting("event-confirmations", {})
        return publication(
            config,
            app.state.db,
            [
                annotate(e, confirmations)
                for e in app.state.planning.entries(include_undated=True)
            ],
            choice,
            now(),
            library(app.state.db, uid)["published"],
        )

    @app.post("/api/me/publication")
    def channel_publication(value: Publication, request: Request):
        return prepare_post(user(request)["id"], value)

    @app.post("/api/me/publication/edit")
    def edit_publication(value: PostEditRequest, request: Request):
        uid = user(request)["id"]
        if prepare_post(uid, value.choice)["signature"] != value.signature:
            raise HTTPException(409, "Карточки изменились. Сформируйте публикацию заново.")
        choice = revise_choice(config, app.state.db, value)
        return {**prepare_post(uid, choice), "choice": choice}

    @app.post("/api/me/publication/selection")
    def publication_selection(value: Options, request: Request):
        return prepare_post(user(request)["id"], value)

    @app.get("/api/me/publication")
    def publication_library(request: Request):
        return library(app.state.db, user(request)["id"])

    @app.post("/api/me/publication/templates")
    def save_template(value: Template, request: Request):
        return mutate(app.state.db, user(request)["id"], template=value)

    @app.delete("/api/me/publication/templates/{template_id}")
    def delete_template(template_id: str, request: Request):
        return mutate(app.state.db, user(request)["id"], remove=template_id)

    @app.post("/api/me/publication/history")
    def post_history(value: Record, request: Request):
        uid = user(request)["id"]
        result = prepare_post(uid, value.choice)
        if result["signature"] != value.signature:
            raise HTTPException(
                409, "Карточки изменились. Сформируйте публикацию заново."
            )
        return mutate(
            app.state.db,
            uid,
            record={**value.model_dump(mode="json"), "parts": result["parts"]},
        )

    @app.get("/api/events/{event_id}/history")
    def history(event_id: str, request: Request):
        user(request)
        with app.state.db.connect() as conn:
            return {
                "revisions": [
                    {"entry": json.loads(r["payload"]), "observedAt": r["observed_at"]}
                    for r in conn.execute(
                        "SELECT payload,observed_at FROM event_revisions WHERE event_id=? ORDER BY observed_at DESC LIMIT 50",
                        (event_id,),
                    )
                ]
            }

    def current_card(event_id, value):
        entry = next(
            (
                e
                for e in app.state.planning.entries(include_undated=True)
                if e.id == event_id
            ),
            None,
        )
        if entry is None:
            raise HTTPException(404, "Мероприятие не найдено")
        if revision(entry.model_dump()) != value.revision:
            raise HTTPException(409, "Карточка изменилась. Обновите данные.")
        return entry

    @app.post("/api/events/{event_id}/brief", status_code=202)
    def refresh_brief(event_id: str, value: CardRevision, request: Request):
        actor = editor(request)
        db = app.state.db
        with db.connect() as conn:
            db.lock(conn, 20261211)
            entry = current_card(event_id, value)
            if not card_brief(entry, actor).get("aiRefresh"):
                raise HTTPException(409, "Для этой карточки повторная генерация недоступна.")
            job = refresh_request(db, config, entry)
            if job.get("status") == "pending":
                return {"status": "pending"}
            if job.get("after", "") > stamp():
                raise HTTPException(429, "Обновлять справку можно раз в час.")
            db.setting("brief-refresh:" + event_id, {
                "status": "pending", "fingerprint": brief_fingerprint(config, entry),
                "after": (now() + timedelta(hours=1)).isoformat(),
            })
            app.state.identity.audit(actor["id"], "event.refresh_brief", event_id)
            return {"status": "pending"}

    @app.put("/api/events/{event_id}/confirmation")
    def confirm_event(event_id: str, value: Confirmation, request: Request):
        actor = editor(request)
        with app.state.db.connect() as conn:
            app.state.db.lock(conn, 20261211)
            entry = current_card(event_id, value)
            records = app.state.db.get_setting("event-confirmations", {})
            if value.confirmed:
                records[event_id] = dict(
                    fingerprint=fingerprint(entry),
                    userId=actor["id"],
                    name=actor["name"],
                    at=stamp(),
                )
            else:
                records.pop(event_id, None)
            app.state.db.setting("event-confirmations", records)
            app.state.identity.audit(
                actor["id"],
                "event.confirm" if value.confirmed else "event.unconfirm",
                event_id,
            )
            return {"ok": True}

    @app.put("/api/events/{event_id}/review")
    def review(event_id: str, value: Review, request: Request):
        actor = editor(request)
        if any(len(v) > 2000 for v in value.evidence.values()):
            raise HTTPException(422, "Цитата слишком длинная")
        with app.state.db.connect() as conn:
            app.state.db.lock(conn, 20261211)
            row = conn.execute(
                "SELECT payload FROM entries WHERE id=?", (event_id,)
            ).fetchone()
            if not row:
                raise HTTPException(404, "Мероприятие не найдено")
            original = Entry.model_validate_json(row["payload"])
            projected = apply_decision(
                original, decisions_for(app.state.db, config.catalog_year).get(event_id)
            )
            if revision(projected.model_dump()) != value.revision:
                raise HTTPException(409, "Карточка изменилась. Обновите данные.")
            if not original.sourceOfficial:
                raise HTTPException(
                    422, "Сначала подключите подтверждённый первоисточник"
                )
            try:
                entry = Entry.model_validate(
                    {
                        **original.model_dump(),
                        **value.model_dump(exclude={"revision", "confirmed"}),
                        "checkedAt": stamp(),
                        "evidence": {
                            **original.evidence,
                            **value.evidence,
                            "reviewedDocumentHash": original.evidence.get(
                                "documentHash", ""
                            ),
                        },
                    }
                )
            except ValueError:
                raise HTTPException(
                    422, "Проверьте даты, часовой пояс и порядок начала/окончания"
                )
            save_entry(app.state.db, conn, original, entry)
            app.state.identity.audit(actor["id"], "event.review", entry.id)
        return public_entry(entry)

    @app.get("/api/me/state")
    def state(request: Request):
        uid = user(request)["id"]
        personal = app.state.planning.state(uid)
        return {
            **personal,
            "planReminders": reminders.inbox(app.state.db, uid, conflicts=personal["conflicts"], year=config.catalog_year),
            "reminderDays": app.state.db.get_setting("registration-days:" + uid, [14, 7, 3, 1]),
        }

    @app.put("/api/me/plan-reminders")
    def plan_reminders(value: ConflictReminders, request: Request):
        return reminders.configure(app.state.db, user(request)["id"], value)

    @app.post("/api/me/plan-reminders/{reminder_id}")
    def reminder_action(reminder_id: str, value: reminders.ReminderAction, request: Request):
        return reminders.respond(app.state.db, user(request)["id"], reminder_id, value.action)

    @app.put("/api/me/registration-reminders")
    def reminder_settings(value: ReminderSettings, request: Request):
        uid = user(request)["id"]
        days = sorted(set(value.days), reverse=True)
        app.state.db.setting("registration-days:" + uid, days)
        return {"reminderDays": days}

    @app.put("/api/me/plans/{event_id}")
    def plan(event_id: str, value: PlanInput, request: Request):
        uid = user(request)["id"]
        # Never hold the planning transaction open while calling Google.
        check = availability(app.state.google, uid, event_id) if value.decision == "going" else None
        result = app.state.planning.put(uid, event_id, value, check)
        if check:
            result["googleCheck"] = check["status"]
        return result

    @app.get("/api/me/google/busy")
    def google_busy(request: Request):
        uid = user(request)["id"]
        check = availability(app.state.google, uid)
        reminders.inbox(app.state.db, uid, checked=check, year=config.catalog_year)
        return check

    @app.get("/api/me/google")
    def google_status(request: Request):
        return app.state.google.status(user(request)["id"])

    @app.post("/api/me/google/connect")
    def google_connect(value: GoogleOptions, request: Request):
        return app.state.google.start(user(request), value.mode, value.target)

    @app.get("/api/me/google/callback")
    def google_callback(
        request: Request, state: str = "", code: str = "", error: str = ""
    ):
        actor = user(request)
        app.state.google.callback(actor, state, code, denied=bool(error))
        return RedirectResponse(
            "/?google=" + ("denied" if error else "connected"), status_code=303
        )

    @app.delete("/api/me/google")
    def google_disconnect(request: Request):
        uid = user(request)["id"]
        app.state.google.disconnect(uid)
        reminders.inbox(app.state.db, uid, checked={"status":"inactive", "conflicts":[]}, year=config.catalog_year)
        return {"ok": True}

    @app.post("/api/me/overview/draft")
    def overview_draft(request: Request):
        actor = user(request)
        return generate_draft(
            config, app.state.overview.preview(actor["id"]), app.state.db
        )

    def overview_response(preview):
        return {
            **{key: value for key, value in preview.items() if key not in {"parts", "text"}},
            "discovery": app.state.db.get_setting(job_key(config.catalog_year)),
        }

    @app.get("/api/me/overview")
    def overview(request: Request):
        return overview_response(app.state.overview.preview(user(request)["id"]))

    @app.put("/api/me/overview/preferences")
    def overview_preferences(value: OverviewPreferences, request: Request):
        actor = user(request)
        result = app.state.overview.save(actor["id"], value)
        app.state.identity.audit(actor["id"], "overview.preferences", actor["id"])
        return overview_response(result)

    def remove_feed(user_id, mode):
        with app.state.db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM feeds WHERE user_id=?", (user_id,)
            ).fetchall()
            for row in rows:
                if app.state.db.get_setting("feed-mode:" + row["id"], "plan") == mode:
                    conn.execute("DELETE FROM feeds WHERE id=?", (row["id"],))
                    conn.execute(
                        "DELETE FROM settings WHERE key=?", ("feed-mode:" + row["id"],)
                    )

    @app.post("/api/me/feed")
    def feed_create(request: Request, value: FeedOptions | None = None):
        actor = user(request)
        mode = value.mode if value else "plan"
        token = secrets.token_urlsafe(32)
        with app.state.db.connect() as conn:
            app.state.db.lock(conn, 20261218)
            remove_feed(actor["id"], mode)
            conn.execute(
                "INSERT INTO feeds(id,user_id,created_at) VALUES(?,?,?)",
                (digest(token), actor["id"], stamp()),
            )
            app.state.db.setting("feed-mode:" + digest(token), mode)
        return {"url": config.public_url + "/calendar/" + token + ".ics", "mode": mode}

    @app.delete("/api/me/feed")
    def feed_delete(request: Request, mode: Literal["plan", "overview"] = "plan"):
        actor = user(request)
        with app.state.db.connect() as conn:
            app.state.db.lock(conn, 20261218)
            remove_feed(actor["id"], mode)
        return {"ok": True}

    @app.get("/calendar/{token}.ics")
    def feed(token: str, request: Request):
        with app.state.db.connect() as conn:
            row = conn.execute(
                "SELECT f.user_id FROM feeds f JOIN users u ON u.id=f.user_id WHERE f.id=? AND u.active=1",
                (digest(token),),
            ).fetchone()
        if not row:
            raise HTTPException(404, "Подписка недоступна")
        mode = app.state.db.get_setting("feed-mode:" + digest(token), "plan")
        if mode == "overview":
            body = calendar_feed(
                app.state.overview.calendar_entries(row["user_id"]),
                title="Media Intel · Обзор",
            )
        else:
            body = calendar_feed(app.state.planning.calendar_entries(row["user_id"]))
        etag = '"' + hashlib.sha256(body.encode()).hexdigest() + '"'
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return Response(
            body, media_type="text/calendar; charset=utf-8", headers={"ETag": etag}
        )

    @app.post("/api/me/collection")
    def collect_all(request: Request):
        actor = user(request)
        with app.state.db.connect() as conn:
            app.state.db.lock(conn, 20261211)
            if app.state.db.get_setting("manual-collection-until", "") > stamp():
                raise HTTPException(
                    429,
                    "Обновление уже запрошено. Повторный запуск доступен через 5 минут",
                )
            count = queue_discovery(app.state.db, config.catalog_year)
            for source in app.state.db.rows("sources"):
                if source.get("enabled", True) and source.get("status") not in (
                    "collecting",
                    "queued",
                ):
                    app.state.db.put(
                        "sources",
                        source["id"],
                        {**source, "status": "queued", "nextRun": stamp()},
                    )
                    count += 1
            if count:
                app.state.db.setting(
                    "manual-collection-until",
                    (now() + timedelta(minutes=5)).isoformat(),
                )
                app.state.identity.audit(actor["id"], "collection.manual", str(count))
        return {
            "queued": count,
            "message": "Сбор поставлен в очередь"
            if count
            else "Нет свободных включённых источников: сбор уже идёт или источники не подключены",
        }

    @app.get("/api/sources")
    def sources(request: Request):
        editor(request)
        return {"sources": app.state.db.rows("sources")}

    @app.post("/api/sources", status_code=201)
    def source_create(value: SourceInput, request: Request):
        actor = admin(request)
        if value.eventZone:
            from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

            try:
                ZoneInfo(value.eventZone)
            except (ValueError, ZoneInfoNotFoundError):
                raise HTTPException(
                    422, "Укажите часовой пояс IANA, например Europe/Madrid"
                )
        if not value.official:
            raise HTTPException(422, "Подтвердите первоисточник организатора")
        try:
            public_host(value.url)
        except (ValueError, OSError):
            raise HTTPException(422, "Нужна публичная HTTPS-страница")
        key = digest(value.url)[:20]
        previous = next((r for r in app.state.db.rows("sources") if r["id"] == key), {})
        app.state.db.put(
            "sources",
            key,
            {
                **previous,
                **value.model_dump(),
                "id": key,
                "enabled": True,
                "status": "queued",
                "nextRun": stamp(),
            },
        )
        app.state.identity.audit(actor["id"], "source.add", key)
        return {"ok": True}

    @app.post("/api/sources/{source_id}/{action}")
    def source_action(
        source_id: str, action: Literal["collect", "disable"], request: Request
    ):
        actor = admin(request)
        row = next(
            (r for r in app.state.db.rows("sources") if r["id"] == source_id), None
        )
        if not row:
            raise HTTPException(404, "Источник не найден")
        row.update(
            {"nextRun": stamp(), "status": "queued"}
            if action == "collect"
            else {"enabled": False, "status": "disabled"}
        )
        app.state.db.put("sources", source_id, row)
        app.state.identity.audit(actor["id"], "source." + action, source_id)
        return {"ok": True}

    @app.post("/api/me/telegram/link")
    def telegram_pair(request: Request):
        actor = user(request)
        heartbeat = max(
            (app.state.db.get_setting(k, {}) for k in ("telegram-worker", "worker")),
            key=lambda h: h.get("lastSeen", ""),
        )
        status = heartbeat.get("bot", {}) if heartbeat.get("lastSeen","") > (now()-timedelta(seconds=90)).isoformat() else {}
        username = status.get("username", "")
        if not config.telegram_token.get_secret_value() or not username:
            raise HTTPException(
                503, "Бот ещё не готов. Проверьте запуск фонового обработчика."
            )
        token = app.state.identity.pairing(actor["id"], "telegram")
        return {"url": f"https://t.me/{username}?start={token}"}

    @app.put("/api/me/telegram")
    def subscription(value: Subscription, request: Request):
        actor = user(request)
        with app.state.db.connect() as conn:
            row = conn.execute(
                "SELECT chat_id FROM telegram_links WHERE user_id=?", (actor["id"],)
            ).fetchone()
            if not row:
                raise HTTPException(409, "Сначала подключите Telegram")
            app.state.db.put(
                "subscribers",
                row["chat_id"],
                {"chatId": row["chat_id"], **value.model_dump()},
            )
        return app.state.planning.state(actor["id"])

    @app.delete("/api/me/telegram")
    def telegram_unlink(request: Request):
        actor = user(request)
        with app.state.db.connect() as conn:
            row = conn.execute(
                "SELECT chat_id FROM telegram_links WHERE user_id=?", (actor["id"],)
            ).fetchone()
            if row:
                conn.execute(
                    "DELETE FROM subscribers WHERE chat_id=?", (row["chat_id"],)
                )
            conn.execute("DELETE FROM telegram_links WHERE user_id=?", (actor["id"],))
            conn.execute("DELETE FROM pairings WHERE user_id=? AND kind='telegram'", (actor["id"],))
            conn.execute("UPDATE notification_preferences SET channels=?,revision=revision+1 WHERE user_id=?", ('["in_app"]',actor["id"]))
            conn.execute("DELETE FROM settings WHERE key=?", ("bot-link:"+actor["id"],))
        return {"ok": True}

    @app.post("/api/me/device/link")
    def device_link(request: Request):
        return {
            "token": app.state.identity.pairing(user(request)["id"], "device"),
            "expiresIn": 600,
        }

    @app.delete("/api/me/device")
    def device_unlink(request: Request):
        with app.state.db.connect() as conn:
            conn.execute("DELETE FROM devices WHERE user_id=?", (user(request)["id"],))
        return {"ok": True}

    @app.post("/api/device/pair")
    def device_pair(value: Pair):
        token = secrets.token_urlsafe(32)
        with app.state.db.connect() as conn:
            app.state.db.lock(conn)
            user_id = app.state.identity.consume_pairing(value.token, "device", conn)
            conn.execute("DELETE FROM devices WHERE user_id=?", (user_id,))
            conn.execute(
                "INSERT INTO devices(id,user_id,name,created_at) VALUES(?,?,?,?)",
                (digest(token), user_id, value.name, stamp()),
            )
        return {"token": token}

    @app.get("/api/device/snapshot")
    def device_snapshot(request: Request):
        actor = device(request)
        return {
            "entries": snapshot(app.state.planning.calendar_entries(actor["user_id"])),
            "asOf": stamp(),
        }

    @app.post("/api/device/ack")
    def device_ack(value: Acknowledge, request: Request):
        actor = device(request)
        expected = {
            e["id"]: e["revision"]
            for e in snapshot(app.state.planning.calendar_entries(actor["user_id"]))
        }
        valid = [
            r.model_dump() for r in value.results if expected.get(r.id) == r.revision
        ]
        app.state.db.setting(
            "device-result:" + actor["user_id"], {"results": valid, "asOf": stamp()}
        )
        return {"ok": True, "accepted": len(valid)}

    @app.get("/api/admin/users")
    def users(request: Request):
        admin(request)
        with app.state.db.connect() as conn:
            return {
                "users": [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id,email,name,role,active FROM users ORDER BY created_at"
                    )
                ]
            }

    @app.post("/api/admin/invites")
    def invite(value: Invite, request: Request):
        token = app.state.identity.invite(admin(request), value.role)
        return {"url": config.public_url + "/#join=" + token}

    @app.post("/api/admin/users/{user_id}/reset")
    def reset_link(user_id: str, request: Request):
        actor = admin(request)
        with app.state.db.connect() as conn:
            if not conn.execute(
                "SELECT id FROM users WHERE id=? AND active=1", (user_id,)
            ).fetchone():
                raise HTTPException(404, "Аккаунт не найден")
        token = app.state.identity.pairing(user_id, "password")
        app.state.identity.audit(actor["id"], "password.reset-link", user_id)
        return {"url": config.public_url + "/#reset=" + token}

    @app.delete("/api/admin/users/{user_id}")
    def disable_user(user_id: str, request: Request):
        actor = admin(request)
        if actor["id"] == user_id:
            raise HTTPException(409, "Нельзя отключить собственный аккаунт")
        with app.state.db.connect() as conn:
            app.state.db.lock(conn)
            app.state.db.lock(conn, 20261221)
            conn.execute(
                "DELETE FROM settings WHERE key IN (?,?,?,?)",
                ("google:" + user_id, "google-oauth:" + user_id, "registration-days:" + user_id, "plan-inbox:" + user_id),
            )
            conn.execute("UPDATE users SET active=0 WHERE id=?", (user_id,))
            conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            conn.execute("DELETE FROM devices WHERE user_id=?", (user_id,))
            conn.execute("DELETE FROM feeds WHERE user_id=?", (user_id,))
            conn.execute("DELETE FROM pairings WHERE user_id=?", (user_id,))
            linked = conn.execute(
                "SELECT chat_id FROM telegram_links WHERE user_id=?", (user_id,)
            ).fetchone()
            if linked:
                conn.execute(
                    "DELETE FROM subscribers WHERE chat_id=?", (linked["chat_id"],)
                )
            conn.execute("DELETE FROM telegram_links WHERE user_id=?", (user_id,))
            app.state.identity.audit(actor["id"], "user.disable", user_id)
        return {"ok": True}

    @app.post("/api/admin/users/{user_id}/enable")
    def enable_user(user_id: str, request: Request):
        actor = admin(request)
        with app.state.db.connect() as conn:
            app.state.db.lock(conn)
            target = conn.execute(
                "SELECT active FROM users WHERE id=?", (user_id,)
            ).fetchone()
            if not target:
                raise HTTPException(404, "Аккаунт не найден")
            if (
                not target["active"]
                and conn.execute(
                    "SELECT COUNT(*) n FROM users WHERE active=1"
                ).fetchone()["n"]
                >= 10
            ):
                raise HTTPException(409, "Достигнут лимит 10 участников")
            conn.execute("UPDATE users SET active=1 WHERE id=?", (user_id,))
            app.state.identity.audit(actor["id"], "user.enable", user_id)
        return {"ok": True}

    @app.get("/api/admin/status")
    def status(request: Request):
        admin(request)
        from .model_client import model_usage

        return {
            "modelProvider": config.model_provider,
            "modelUsage": model_usage(app.state.db, config),
            "worker": app.state.db.get_setting("worker", {}),
            "models": MODEL_CANDIDATES,
            "modelEnabled": config.model_enabled,
            "modelName": config.model_name,
        }

    @app.post("/api/me/weekly-plan")
    def weekly(request: Request):
        actor = user(request)
        state = app.state.planning.state(actor["id"])
        settings = state["telegram"] or {
            "cities": ["moscow"],
            "services": ["conference", "local"],
            "topics": [],
        }
        from backend.app.catalog import MSK

        return weekly_plan(
            app.state.planning.entries(),
            settings,
            now().astimezone(MSK).date(),
            now(),
            config.public_url,
        )

    @app.get("/downloads/internal-event-template.docx")
    def download_internal_template():
        path = ROOT / "frontend/dist/internal-event-template.docx"
        if not path.is_file():
            path = ROOT / "frontend/public/internal-event-template.docx"
        return FileResponse(
            path,
            filename="Шаблон внутреннего мероприятия.docx",
        )

    @app.get("/downloads/MediaIntelCalendar.zip")
    def download_calendar():
        path = ROOT / "apps/mac-calendar/dist/MediaIntelCalendar.zip"
        if not path.is_file():
            raise HTTPException(404, "Сборка помощника пока не опубликована")
        return FileResponse(
            path, media_type="application/zip", filename="MediaIntelCalendar.zip"
        )

    dist = ROOT / "frontend/dist"
    if dist.exists():
        app.mount(
            "/assets",
            StaticFiles(directory=dist / "assets", check_dir=False),
            name="assets",
        )

        @app.get("/{asset_name}")
        def pwa_file(asset_name: str):
            files = {
                "manifest.webmanifest": "application/manifest+json",
                "sw.js": "text/javascript",
                "offline.html": "text/html",
                "offline.css": "text/css",
                "apple-touch-icon.png": "image/png",
                "icon-192.png": "image/png",
                "icon-512.png": "image/png",
            }
            if asset_name not in files or not (dist / asset_name).is_file():
                raise HTTPException(404)
            return FileResponse(dist / asset_name, media_type=files[asset_name])

        @app.get("/", response_class=HTMLResponse)
        def index():
            return (
                (dist / "index.html")
                .read_text()
                .replace(
                    '<html lang="ru">',
                    '<html lang="ru" data-mode="team" data-environment="'
                    + config.environment
                    + '">',
                )
                .replace(
                    "<title>AI Event Intelligence · демо</title>",
                    "<title>Media Intel — мероприятия команды</title>",
                )
            )

    return app


app = create_service()

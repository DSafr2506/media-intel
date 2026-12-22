"""User-authorized calendar sync; only app-owned events are modified."""

import base64
import hashlib
import json
import secrets
from datetime import timedelta
from urllib.parse import urlencode, quote
import httpx
from cryptography.fernet import Fernet
from fastapi import HTTPException
from .identity import now, stamp, digest
from .team_attendance import LABELS
from sqlalchemy import text

SCOPE = "https://www.googleapis.com/auth/calendar.app.created"
PRIMARY_SCOPE = "https://www.googleapis.com/auth/calendar.events.owned"
API = "https://www.googleapis.com/calendar/v3"


def event_body(entry):
    all_day = entry.get("allDay", False)

    def date(value):
        return {"date": value[:10]} if all_day else {"dateTime": value}

    team_status = entry.get("teamStatus")
    label = LABELS.get(team_status)
    if entry.get("talkEvent"):
        description = "Мероприятие — " + entry["talkEvent"] + "\nПродолжительность ориентировочная."
    elif entry.get("isInternal"):
        description = "Внутреннее мероприятие"
    else:
        description = "Источник: " + entry["sourceUrl"]
    body = {
        "summary": f"{label} — {entry['title']}" if label else entry["title"],
        "location": entry.get("address", ""),
        "description": description,
        "start": date(entry["start"]),
        "end": date(entry["end"]),
        "transparency": "transparent" if entry.get("transparent") else "opaque",
        "status": "confirmed",
    }
    if team_status in ("attending", "review"):
        body["colorId"] = "10" if team_status == "attending" else "5"
    return body


def managed_body(entry, user_id):
    return {
        **event_body(entry),
        "extendedProperties": {"private": {"mediaIntelOwner": digest(user_id)}},
    }



class GoogleCalendar:
    def __init__(self, db, config, planning, overview):
        self.db, self.config, self.planning, self.overview = (
            db,
            config,
            planning,
            overview,
        )

    def client(self):
        return httpx.Client(timeout=20, trust_env=False)

    @property
    def enabled(self):
        return bool(self.config.google_client_id)

    def cipher(self):
        return Fernet(self.config.google_token_key.get_secret_value().encode())

    def read(self, user_id):
        value = self.db.get_setting("google:" + user_id)
        return json.loads(self.cipher().decrypt(value.encode())) if value else None

    def save(self, user_id, value):
        self.db.setting(
            "google:" + user_id,
            self.cipher().encrypt(json.dumps(value).encode()).decode(),
        )

    def status(self, user_id):
        value = self.read(user_id) if self.enabled else None
        return {
            "available": self.enabled,
            "connected": bool(value),
            "target": value.get("target", "app") if value else "primary",
            "mode": value.get("mode", "overview") if value else "overview",
            "lastSync": value.get("lastSync") if value else None,
            "error": value.get("error", "") if value else "",
            "needsReconnect": value.get("needsReconnect", False) if value else False,
        }

    def plan_sync_status(self, user_id):
        value = self.read(user_id) if self.enabled else None
        if not value or value.get("mode") != "plan":
            return {}
        held = set()
        remote = value.get("events", {})
        statuses = {}
        for entry in self.planning.google_plan_entries(user_id, held):
            if entry.get("cancelled"):
                continue
            fingerprint = digest(json.dumps(managed_body(entry, user_id), sort_keys=True))
            statuses[entry["id"]] = (
                "error" if value.get("error") or value.get("needsReconnect")
                else "synced" if remote.get(entry["id"], {}).get("hash") == fingerprint
                else "pending"
            )
        return {**statuses, **dict.fromkeys(held, "held")}

    def start(self, actor, mode, target="app"):
        if target == "primary" and mode != "plan":
            raise HTTPException(
                422, "В основной календарь добавляются личные и согласованные события"
            )
        if not self.enabled:
            raise HTTPException(503, "Администратор ещё не настроил подключение Google")
        if self.read(actor["id"]):
            raise HTTPException(409, "Сначала отключите прежнее подключение Google")
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        value = {
            "state": digest(state),
            "session": digest(actor["csrf"]),
            "verifier": verifier,
            "expires": (now() + timedelta(minutes=10)).isoformat(),
            "mode": mode,
            "target": target,
        }
        self.db.setting(
            "google-oauth:" + actor["id"],
            self.cipher().encrypt(json.dumps(value).encode()).decode(),
        )
        return {
            "url": "https://accounts.google.com/o/oauth2/v2/auth?"
            + urlencode(
                {
                    "client_id": self.config.google_client_id,
                    "redirect_uri": self.callback_url,
                    "response_type": "code",
                    "scope": PRIMARY_SCOPE if target == "primary" else SCOPE,
                    "state": state,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "access_type": "offline",
                    "prompt": "consent select_account",
                }
            )
        }

    @property
    def callback_url(self):
        return self.config.public_url + "/api/me/google/callback"

    def callback(self, actor, state, code, denied=False):
        if not self.enabled:
            raise HTTPException(503, "Google не настроен")
        with self.db.connect() as conn:
            self.db.lock(conn, 20261220)
            encrypted = self.db.get_setting("google-oauth:" + actor["id"])
            if not encrypted:
                raise HTTPException(400, "Подключение истекло. Начните заново")
            value = json.loads(self.cipher().decrypt(encrypted.encode()))
            if (
                not secrets.compare_digest(value["state"], digest(state))
                or value["session"] != digest(actor["csrf"])
                or value["expires"] <= stamp()
            ):
                raise HTTPException(400, "Подключение недействительно. Начните заново")
            conn.execute(
                "DELETE FROM settings WHERE key=?", ("google-oauth:" + actor["id"],)
            )
        if denied:
            return False
        with self.client() as client:
            response = client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "client_id": self.config.google_client_id,
                    "client_secret": self.config.google_client_secret.get_secret_value(),
                    "code": code,
                    "code_verifier": value["verifier"],
                    "grant_type": "authorization_code",
                    "redirect_uri": self.callback_url,
                },
            )
            if response.status_code != 200:
                raise HTTPException(
                    502, "Google не подтвердил подключение. Повторите вход"
                )
            token = response.json()
        required_scope = PRIMARY_SCOPE if value.get("target") == "primary" else SCOPE
        if required_scope not in token.get("scope", "").split() or not token.get(
            "refresh_token"
        ):
            raise HTTPException(
                400,
                "Не выдан доступ к календарю или фоновому обновлению. Повторите подключение",
            )
        with self.db.connect() as conn:
            self.db.lock(conn, 20261221)
            old = self.read(actor["id"])
            if old:
                raise HTTPException(409, "Сначала отключите прежнее подключение Google")
            self.save(
                actor["id"],
                {
                    "refresh": token["refresh_token"],
                    "mode": value["mode"],
                    "target": value.get("target", "app"),
                    "events": {},
                    **self.restore_ledger(actor["id"], value.get("target", "app")),
                },
            )
        return True

    def restore_ledger(self, user_id, target):
        encrypted = self.db.get_setting("google-ledger:" + user_id + ":" + target)
        if not encrypted:
            return {}
        ledger = json.loads(self.cipher().decrypt(encrypted.encode()))
        if target == "primary":
            return {"events": ledger.get("events", {}), "calendar": "primary"}
        return {
            "events": ledger.get("events", {}),
            "restoreCalendar": ledger.get("calendar"),
        }

    def disconnect(self, user_id):
        with self.db.connect() as conn:
            self.db.lock(conn, 20261221)
            value = self.read(user_id) if self.enabled else None
            if value and value.get("calendar"):
                ledger = {
                    "calendar": value["calendar"],
                    "events": value.get("events", {}),
                }
                self.db.setting(
                    "google-ledger:" + user_id + ":" + value.get("target", "app"),
                    self.cipher().encrypt(json.dumps(ledger).encode()).decode(),
                )
            conn.execute(
                "DELETE FROM settings WHERE key IN (?,?)",
                ("google:" + user_id, "google-oauth:" + user_id),
            )
        if value:
            try:
                with self.client() as client:
                    client.post(
                        "https://oauth2.googleapis.com/revoke",
                        data={"token": value["refresh"]},
                    )
            except httpx.HTTPError:
                pass  # Local credentials are already removed; user can also revoke in Google.

    def check_owned(self, client, path, remote_id, headers, user_id):
        response = client.get(path + "/" + remote_id, headers=headers)
        if response.status_code in (404, 410):
            return
        response.raise_for_status()
        marker = (
            response.json()
            .get("extendedProperties", {})
            .get("private", {})
            .get("mediaIntelOwner")
        )
        if marker != digest(user_id):
            raise ValueError("Refusing to modify an event without ownership proof")

    def sync_due(self):
        if not self.enabled:
            return
        with self.db.connect() as conn:
            users = [
                r["id"] for r in conn.execute("SELECT id FROM users WHERE active=1")
            ]
        for user_id in users:
            if getattr(self, "stop", None) is not None and self.stop.is_set():
                break
            self.sync(user_id)

    def sync(self, user_id):
        if self.db.postgres:
            with self.db.engine.connect().execution_options(
                isolation_level="AUTOCOMMIT"
            ) as lock:
                if not lock.execute(
                    text("SELECT pg_try_advisory_lock(20261221)")
                ).scalar():
                    return
                try:
                    self._sync(user_id)
                finally:
                    lock.execute(text("SELECT pg_advisory_unlock(20261221)"))
        else:
            self._sync(user_id)  # SQLite is an isolated test adapter.

    def _sync(self, user_id):
        value = self.read(user_id)
        with self.db.connect() as conn:
            active = conn.execute(
                "SELECT active FROM users WHERE id=?", (user_id,)
            ).fetchone()
        if (
            not value
            or not active
            or not active["active"]
            or value.get("needsReconnect")
            or value.get("nextSync", "") > stamp()
        ):
            return
        try:
            with self.client() as client:
                response = client.post(
                    "https://oauth2.googleapis.com/token",
                    data={
                        "client_id": self.config.google_client_id,
                        "client_secret": self.config.google_client_secret.get_secret_value(),
                        "grant_type": "refresh_token",
                        "refresh_token": value["refresh"],
                    },
                )
                if response.status_code == 400:
                    value["needsReconnect"] = True
                response.raise_for_status()
                access = response.json()["access_token"]
                headers = {"Authorization": "Bearer " + access}
                primary = value.get("target") == "primary"
                if primary:
                    value["calendar"] = "primary"
                    value["mode"] = "plan"
                if not primary and value.get("restoreCalendar"):
                    response = client.get(
                        API + "/calendars/" + quote(value["restoreCalendar"], safe=""),
                        headers=headers,
                    )
                    if response.status_code == 200:
                        value["calendar"] = value["restoreCalendar"]
                    elif response.status_code in (403, 404, 410):
                        value["events"] = {}
                    else:
                        response.raise_for_status()
                    value.pop("restoreCalendar", None)
                    self.save(user_id, value)
                if not value.get("calendar"):
                    if value.get("creating"):
                        value["needsReconnect"] = True
                        raise ValueError("Calendar creation needs review")
                    # Persist before non-idempotent create, including after process interruption.
                    value["creating"] = True
                    self.save(user_id, value)
                    response = client.post(
                        API + "/calendars",
                        headers=headers,
                        json={"summary": "Media Intel", "timeZone": "Europe/Moscow"},
                    )
                    response.raise_for_status()
                    value["calendar"] = response.json()["id"]
                    value.pop("creating", None)
                    self.save(user_id, value)
                path = (
                    API + "/calendars/" + quote(value["calendar"], safe="") + "/events"
                )
                held = set()
                entries = (
                    self.overview.calendar_entries(user_id, held=held)
                    if value["mode"] == "overview"
                    else self.planning.google_plan_entries(user_id, held)
                )
                desired = {e["id"]: e for e in entries if not e.get("cancelled")}
                for entry_id in set(value["events"]) - set(desired) - held:
                    if getattr(self, "stop", None) is not None and self.stop.is_set():
                        return
                    if primary:
                        self.check_owned(
                            client,
                            path,
                            value["events"][entry_id]["id"],
                            headers,
                            user_id,
                        )
                    response = client.delete(
                        path + "/" + value["events"][entry_id]["id"], headers=headers
                    )
                    if response.status_code not in (204, 404, 410):
                        response.raise_for_status()
                    del value["events"][entry_id]
                for entry_id, entry in desired.items():
                    if getattr(self, "stop", None) is not None and self.stop.is_set():
                        return
                    body = managed_body(entry, user_id)
                    fingerprint = digest(json.dumps(body, sort_keys=True))
                    previous = value["events"].get(entry_id)
                    if previous and previous["hash"] == fingerprint:
                        continue
                    remote_id = previous["id"] if previous else secrets.token_hex(24)
                    value["events"][entry_id] = {"id": remote_id, "hash": ""}
                    self.save(user_id, value)
                    if primary:
                        self.check_owned(client, path, remote_id, headers, user_id)
                    response = client.put(
                        path + "/" + remote_id, headers=headers, json=body
                    )
                    if response.status_code == 410:
                        remote_id = secrets.token_hex(24)
                        value["events"][entry_id] = {"id": remote_id, "hash": ""}
                        self.save(user_id, value)
                    if response.status_code in (404, 410):
                        response = client.post(
                            path, headers=headers, json={**body, "id": remote_id}
                        )
                        if response.status_code == 409:
                            if primary:
                                self.check_owned(client, path, remote_id, headers, user_id)
                            response = client.put(
                                path + "/" + remote_id, headers=headers, json=body
                            )
                    response.raise_for_status()
                    value["events"][entry_id] = {"id": remote_id, "hash": fingerprint}
            value.update(
                lastSync=stamp(),
                error="",
                nextSync=(now() + timedelta(minutes=2)).isoformat(),
            )
        except (httpx.HTTPError, ValueError, KeyError):
            if value.get("creating"):
                value["needsReconnect"] = True
            value.update(
                error="Синхронизация недоступна. При отзыве доступа подключите Google заново.",
                nextSync=(now() + timedelta(minutes=5)).isoformat(),
            )
        self.save(user_id, value)

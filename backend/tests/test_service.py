import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from backend.service.storage import Storage
from backend.service.cli import migrate
from backend.service.config import Config
from backend.service.identity import Identity
from backend.service.api import create_service
from backend.service.calendar import calendar_feed
from backend.app.catalog import Entry

PASSWORD = "a-strong-test-password-2026"


@pytest.fixture(
    params=["sqlite"] + (["postgres"] if os.getenv("SERVICE_TEST_DATABASE_URL") else [])
)
def service(request, tmp_path):
    schema = None
    if request.param == "postgres":
        url = os.environ["SERVICE_TEST_DATABASE_URL"]
        schema = "test_" + secrets.token_hex(8)
        engine = create_engine(url)
        with engine.begin() as conn:
            conn.execute(text("CREATE SCHEMA " + schema))
        url += ("&" if "?" in url else "?") + "options=-csearch_path%3D" + schema
    else:
        url = "sqlite:///" + str(tmp_path / "service.db")
    db = Storage(url)
    migrate(db)
    migrate(db)
    config = Config(
        environment="test",
        database_url=url,
        public_url="http://testserver",
        catalog_year=datetime.now(timezone.utc).year,
    )
    identity = Identity(db, config)
    admin_id = identity.create_admin("admin@example.org", PASSWORD, "Admin")
    entry = Entry(
        id="real",
        title="Проверенный митап",
        service="local",
        eventType="meetup",
        city="moscow",
        address="Москва, улица 1",
        start="2027-01-15T10:00:00+03:00",
        end="2027-01-15T12:00:00+03:00",
        sourceUrl="https://example.org/event",
        registrationUrl="https://example.org/register",
        sourceOfficial=True,
        checkedAt=datetime.now(timezone.utc).isoformat(),
        evidence={
            "date": "15 января 10:00–12:00",
            "location": "Москва, улица 1",
            "status": "Регистрация открыта",
        },
        status="active",
    )
    db.put("entries", entry.id, entry.model_dump())
    app = create_service(config)
    with TestClient(app) as client:
        response = client.post(
            "/api/auth/login", json={"email": "admin@example.org", "password": PASSWORD}
        )
        assert response.status_code == 200, response.text
        client.headers["X-CSRF-Token"] = response.json()["csrf"]
        yield client, db, identity, admin_id, config
    db.close()
    if schema:
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA " + schema + " CASCADE"))
        engine.dispose()


def member_client(client, db, identity, config):
    admin = {"id": "test-admin", "role": "admin"}
    token = identity.invite(admin, "member")
    identity.accept(token, "member@example.org", PASSWORD, "Member")
    other = TestClient(create_service(config))
    return other


def test_unauthenticated_access_and_csrf(service):
    client, db, identity, _, config = service
    assert client.get("/api/events").status_code == 200
    assert (
        client.put("/api/me/plans/real", json={"decision": "invalid"}).status_code
        == 422
    )
    csrf = client.headers.pop("X-CSRF-Token")
    assert (
        client.put("/api/me/plans/real", json={"decision": "going"}).status_code == 403
    )
    client.headers["X-CSRF-Token"] = csrf
    assert (
        client.post(
            "/api/me/feed", headers={"Origin": "https://evil.example"}
        ).status_code
        == 403
    )
    client.cookies.clear()
    assert client.get("/api/events").status_code == 401
    assert client.get("/api/admin/users").status_code == 401


def test_invite_private_data_roles_and_revision_conflicts(service):
    client, db, identity, _, config = service
    assert (
        client.put(
            "/api/me/plans/real",
            json={"decision": "going", "note": "PRIVATE", "revision": 0},
        ).status_code
        == 200
    )
    assert (
        client.put(
            "/api/me/plans/real", json={"decision": "none", "revision": 0}
        ).status_code
        == 409
    )
    with member_client(client, db, identity, config) as other:
        response = other.post(
            "/api/auth/login",
            json={"email": "member@example.org", "password": PASSWORD},
        )
        other.headers["X-CSRF-Token"] = response.json()["csrf"]
        assert "PRIVATE" not in other.get("/api/me/state").text
        assert other.get("/api/admin/users").status_code == 403
        assert (
            other.post(
                "/api/sources", json={"url": "https://example.org", "official": True}
            ).status_code
            == 403
        )
        assert (
            other.put(
                "/api/me/plans/real",
                json={"decision": "saved", "note": "OWN", "visibility": "team"},
            ).status_code
            == 200
        )
        state = client.get("/api/me/state").json()
        assert state["plans"][0]["note"] == "PRIVATE"
        assert state["teamNotes"][0]["note"] == "OWN"
        assert other.post("/api/auth/logout").status_code == 200
        assert other.get("/api/events").status_code == 401


def test_feed_rotation_revocation_utf8_and_no_personal_notes(service):
    client, db, identity, _, config = service
    client.put("/api/me/plans/real", json={"decision": "going", "note": "NEVER EXPORT"})
    url = client.post("/api/me/feed").json()["url"]
    response = client.get(url)
    assert response.status_code == 200
    assert "BEGIN:VCALENDAR" in response.text and "NEVER EXPORT" not in response.text
    assert "UID:real@media-intel" in response.text
    assert (
        client.get(url, headers={"If-None-Match": response.headers["etag"]}).status_code
        == 304
    )
    client.put("/api/me/plans/real", json={"decision": "none", "revision": 1})
    assert "STATUS:CANCELLED" in client.get(url).text
    client.post("/api/me/feed")
    assert client.get(url).status_code == 404
    client.delete("/api/me/feed")
    assert client.get(url).status_code == 404


def test_user_disable_revokes_sessions_feeds_devices_and_telegram(service):
    client, db, identity, _, config = service
    with member_client(client, db, identity, config) as other:
        login = other.post(
            "/api/auth/login",
            json={"email": "member@example.org", "password": PASSWORD},
        ).json()
        other.headers["X-CSRF-Token"] = login["csrf"]
        feed = other.post("/api/me/feed").json()["url"]
        pair = other.post("/api/me/device/link").json()["token"]
        device = other.post(
            "/api/device/pair", json={"token": pair, "name": "Mac"}
        ).json()["token"]
        assert other.post("/api/device/pair", json={"token": pair}).status_code == 400
        assert (
            other.get(
                "/api/device/snapshot", headers={"Authorization": "Bearer " + device}
            ).status_code
            == 200
        )
        client.delete("/api/admin/users/" + login["id"])
        assert other.get("/api/me/state").status_code == 401
        assert (
            other.get(
                "/api/device/snapshot", headers={"Authorization": "Bearer " + device}
            ).status_code
            == 401
        )
        assert other.get(feed).status_code == 404
        assert (
            client.post("/api/admin/users/" + login["id"] + "/enable").status_code
            == 200
        )
        assert (
            other.get("/api/me/state").status_code == 401
        )  # old session remains revoked
        assert (
            other.post(
                "/api/auth/login",
                json={"email": "member@example.org", "password": PASSWORD},
            ).status_code
            == 200
        )


def test_single_active_device_and_ack_validation(service):
    client, db, identity, _, config = service
    client.put("/api/me/plans/real", json={"decision": "going"})

    def pair():
        code = client.post("/api/me/device/link").json()["token"]
        return client.post("/api/device/pair", json={"token": code}).json()["token"]

    first, second = pair(), pair()
    assert (
        client.get(
            "/api/device/snapshot", headers={"Authorization": "Bearer " + first}
        ).status_code
        == 401
    )
    headers = {"Authorization": "Bearer " + second}
    event = client.get("/api/device/snapshot", headers=headers).json()["entries"][0]
    result = client.post(
        "/api/device/ack",
        headers=headers,
        json={
            "results": [
                {"id": "real", "revision": "wrong", "status": "applied"},
                {"id": "real", "revision": event["revision"], "status": "applied"},
            ]
        },
    )
    assert result.json()["accepted"] == 1
    assert "note" not in event


def test_password_reset_one_use_and_rate_limit(service):
    client, db, identity, admin_id, config = service
    token = (
        client.post(f"/api/admin/users/{admin_id}/reset").json()["url"].split("=")[-1]
    )
    assert (
        client.post(
            "/api/auth/reset", json={"token": token, "password": PASSWORD + "new"}
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/auth/reset", json={"token": token, "password": PASSWORD}
        ).status_code
        == 400
    )
    assert client.get("/api/me/state").status_code == 401
    for _ in range(8):
        response = client.post(
            "/api/auth/login", json={"email": "absent@example.org", "password": "wrong"}
        )
        assert response.status_code == 401
    assert (
        client.post(
            "/api/auth/login", json={"email": "absent@example.org", "password": "wrong"}
        ).status_code
        == 429
    )
    bad = client.post(
        "/api/auth/login", json={"email": "a", "password": "secret" * 100}
    )
    assert "secretsecret" not in bad.text


def test_ten_user_limit_is_transactional(service):
    client, db, identity, admin_id, config = service
    tokens = [
        identity.invite({"id": admin_id, "role": "admin"}, "member") for _ in range(10)
    ]
    for index in range(8):
        identity.accept(tokens[index], f"m{index}@example.org", PASSWORD, "Member")

    def accept(index):
        try:
            identity.accept(tokens[index], f"m{index}@example.org", PASSWORD, "Member")
            return 201
        except Exception as exc:
            return getattr(exc, "status_code", 500)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(accept, [8, 9]))
    assert sorted(results) == [201, 409]
    with db.connect() as conn:
        assert (
            conn.execute("SELECT COUNT(*) n FROM users WHERE active=1").fetchone()["n"]
            == 10
        )


def test_unknown_migration_and_transaction_rollback(service):
    client, db, identity, _, config = service
    with pytest.raises(RuntimeError):
        with db.connect() as conn:
            db.setting("rollback", True)
            raise RuntimeError("interrupted")
    assert db.get_setting("rollback") is None
    with db.connect() as conn:
        conn.execute("UPDATE alembic_version SET version_num='future'")
    assert client.get("/api/health/ready").status_code == 503


def test_ical_folding_and_escaping():
    event = {
        "id": "x",
        "title": "я" * 150 + "\nBAD:header",
        "address": "a,b;c",
        "start": "2027-01-01T10:00:00+03:00",
        "end": "2027-01-01T11:00:00+03:00",
        "allDay": False,
        "sourceUrl": "https://example.org",
        "checkedAt": "2026-12-09T10:00:00+00:00",
        "planUpdatedAt": "2026-12-09T10:00:00+00:00",
        "cancelled": False,
    }
    body = calendar_feed([event])
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))
    assert "\r\nBAD:" not in body
    assert "LOCATION:a\\,b\\;c" in body


def test_overview_live_catalog_preferences_and_independent_feeds(service):
    from datetime import timedelta

    client, db, identity, admin_id, config = service
    item = Entry.model_validate(db.rows("entries")[0])
    at = datetime.now(timezone.utc)
    start = at + timedelta(days=1)
    item = item.model_copy(
        update={
            "start": start.isoformat(),
            "end": (start + timedelta(hours=2)).isoformat(),
            "checkedAt": at.isoformat(),
        }
    )
    db.put("entries", item.id, item.model_dump())
    assert client.get("/api/me/overview").json()["eventCount"] == 1
    assert (
        client.put(
            "/api/me/plans/real",
            json={"decision": "going", "note": "PRIVATE SECRET", "revision": 0},
        ).status_code
        == 200
    )
    plan = client.post("/api/me/feed").json()["url"]
    overview = client.post("/api/me/feed", json={"mode": "overview"}).json()["url"]
    response = client.get(overview)
    assert response.status_code == 200
    assert "TRANSP:TRANSPARENT" in response.text
    assert "PRIVATE SECRET" not in response.text
    assert "TRANSP:OPAQUE" in client.get(plan).text
    new = item.model_copy(
        update={"id": "automatic", "title": "Новый ивент без личного решения"}
    )
    db.put("entries", new.id, new.model_dump())
    assert "automatic@media-intel" in client.get(overview).text
    assert "automatic@media-intel" not in client.get(plan).text
    digest = client.get("/api/me/overview").json()
    assert digest["eventCount"] == 2 and "PRIVATE SECRET" not in str(digest)
    prefs = {"cities": ["spb"], "topics": [], "revision": 0}
    assert (
        client.put("/api/me/overview/preferences", json=prefs).json()["eventCount"] == 0
    )
    assert client.put("/api/me/overview/preferences", json=prefs).status_code == 409
    assert "BEGIN:VEVENT" not in client.get(overview).text
    assert (
        client.put(
            "/api/me/overview/preferences", json={"cities": [], "revision": 1}
        ).status_code
        == 422
    )
    with member_client(client, db, identity, config) as other:
        auth = other.post(
            "/api/auth/login",
            json={"email": "member@example.org", "password": PASSWORD},
        ).json()
        other.headers["X-CSRF-Token"] = auth["csrf"]
        assert other.get("/api/me/overview").json()["preferences"]["cities"] == [
            "moscow",
            "spb",
        ]
        other.delete("/api/me/feed?mode=overview")
        assert client.get(overview).status_code == 200
    replacement = client.post("/api/me/feed", json={"mode": "overview"}).json()["url"]
    assert client.get(overview).status_code == 404
    assert client.get(plan).status_code == 200
    assert client.delete("/api/me/feed?mode=overview").status_code == 200
    assert client.get(replacement).status_code == 404
    assert client.get(plan).status_code == 200
    client.cookies.clear()
    assert client.get("/api/me/overview").status_code == 401


def test_ai_draft_requires_auth_csrf_and_enabled_runtime(service):
    client, *_ = service
    assert client.post("/api/me/overview/draft", json={}).status_code == 503
    client.headers.pop("X-CSRF-Token")
    assert client.post("/api/me/overview/draft", json={}).status_code == 403
    client.cookies.clear()
    assert client.post("/api/me/overview/draft", json={}).status_code == 401


def test_manual_collection_queues_enabled_sources_once(service):
    client, db, *_ = service
    for id, status, enabled in [
        ("one", "ok", True),
        ("busy", "collecting", True),
        ("off", "ok", False),
    ]:
        db.put(
            "sources",
            id,
            {
                "id": id,
                "url": "https://example.org/" + id,
                "status": status,
                "enabled": enabled,
                "nextRun": "2099-01-01",
            },
        )
    response = client.post("/api/me/collection", json={})
    assert response.status_code == 200 and response.json()["queued"] == 1
    rows = {s["id"]: s for s in db.rows("sources")}
    assert rows["one"]["status"] == "queued"
    assert rows["busy"]["status"] == "collecting" and rows["off"]["status"] == "ok"
    assert client.post("/api/me/collection", json={}).status_code == 429


def test_registry_preserves_plan_and_pending_card(service):
    from backend.app.registry import load_registry, registry_entry
    from backend.service.registry import seed_registry, discovery_inputs
    from backend.service.planning import Planning, PlanInput

    client, db, identity, admin_id, config = service
    source = load_registry()
    source["editions"] = source["editions"][:1]
    entry = registry_entry(source["editions"][0])
    db.put("entries", entry.id, entry.model_dump())
    planning = Planning(db, identity)
    before = planning.put(admin_id, entry.id, PlanInput(decision="going", note="private"))
    assert seed_registry(db, source)["created"] == 0
    assert seed_registry(db, source)["created"] == 0
    seed, = discovery_inputs(db, 2027)
    assert seed.event_id == entry.id
    assert "private" not in seed.model_dump_json()
    assert planning.state(admin_id)["plans"] == before["plans"]
    assert planning.calendar_entries(admin_id) == []


def test_manual_refresh_includes_registry_and_returns_discovery(service, monkeypatch):
    import threading
    from backend.app.registry import load_registry
    from backend.service.registry import seed_registry
    from backend.service.discovery_jobs import run_due

    client, db, _, _, config = service
    source = load_registry()
    source["editions"] = source["editions"][:1]
    raw = source["editions"][0]
    raw["year"] = config.catalog_year
    seed_registry(db, source)
    monkeypatch.setattr(
        "backend.service.discovery_jobs.discover",
        lambda seed, *args: {
            "editionId": seed.edition_id,
            "url": seed.website,
            "reason": "title_year",
            "status": "candidate",
        },
    )
    assert client.post("/api/me/collection", json={}).json()["queued"] == 1
    assert client.post("/api/me/collection", json={}).status_code == 429
    run_due(db, config, threading.Event())
    job = client.get("/api/me/overview").json()["discovery"]
    assert job["completed"] == job["found"] == 1
    entries = client.get("/api/events").json()["entries"]
    card = next(e for e in entries if e.get("editionId"))
    assert card["announcement"]["url"] == raw["website"]
    assert card["verificationStatus"] == "pending"


def test_brief_refresh_permissions_and_cooldown(service, monkeypatch):
    client, db, identity, _, config = service
    path = "/api/events/real/brief"
    original = next(row for row in db.rows("entries") if row["id"] == "real")
    db.put("entries", "real", {**original,
        "start": f"{config.catalog_year}-12-30T10:00:00+03:00",
        "end": f"{config.catalog_year}-12-30T12:00:00+03:00"})
    body = {"revision": next(e["revision"] for e in client.get("/api/events").json()["entries"] if e["id"] == "real")}
    with member_client(client, db, identity, config) as member:
        login = member.post("/api/auth/login", json={"email": "member@example.org", "password": PASSWORD})
        member.headers["X-CSRF-Token"] = login.json()["csrf"]
        assert member.post(path, json=body).status_code == 403
    assert client.post(path, json={"revision": "old"}).status_code == 409
    assert client.post(path, json=body).status_code == 409
    monkeypatch.setattr("backend.service.api.public_brief", lambda *args: {"aiDescription": "Текст"})
    assert client.post(path, json=body).status_code == 202
    job = db.get_setting("brief-refresh:real")
    assert client.post(path, json=body).status_code == 202
    assert job == db.get_setting("brief-refresh:real")
    db.setting("brief-refresh:real", {**job, "status": "ready"})
    assert client.post(path, json=body).status_code == 429


def test_registration_preferences(service):
    client, db, identity, _, config = service
    path = "/api/me/registration-reminders"
    assert client.get("/api/me/state").json()["reminderDays"] == [14, 7, 3, 1]
    assert client.put(path, json={"days": [8]}).status_code == 422
    assert client.put(path, json={"days": [1, 7, 1]}).json()["reminderDays"] == [7, 1]
    with member_client(client, db, identity, config) as member:
        member.post("/api/auth/login", json={"email": "member@example.org", "password": PASSWORD})
        assert member.get("/api/me/state").json()["reminderDays"] == [14, 7, 3, 1]
    assert client.put(path, json={"days": []}).status_code == 200
    assert client.get("/api/me/state").json()["reminderDays"] == []

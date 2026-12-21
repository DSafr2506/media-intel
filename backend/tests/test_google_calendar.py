import json
from datetime import timedelta
from urllib.parse import urlsplit, parse_qs
import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr, ValidationError
from backend.tests.test_service import service as service_fixture  # noqa: F401
from backend.service.config import Config
from backend.service.google_calendar import (
    GoogleCalendar,
    SCOPE,
    PRIMARY_SCOPE,
    event_body,
)
from backend.service.identity import now


@pytest.fixture
def google(service_fixture):  # noqa: F811
    client, db, _, uid, config = service_fixture
    gateway, calls, remote = mock_google(client, db, config)
    return client, db, uid, gateway, calls, remote


def mock_google(client, db, config):
    config = config.model_copy(
        update={
            "google_client_id": "client-id",
            "google_client_secret": SecretStr("client-secret"),
            "google_token_key": SecretStr(Fernet.generate_key().decode()),
        }
    )
    gateway = GoogleCalendar(
        db, config, client.app.state.planning, client.app.state.overview
    )
    client.app.state.google = gateway
    calls, remote = [], {}

    def handle(request):
        calls.append(request)
        if request.url.path.endswith("/token"):
            return httpx.Response(
                200,
                json={
                    "access_token": "ACCESS",
                    "refresh_token": "REFRESH",
                    "scope": SCOPE + " " + PRIMARY_SCOPE,
                },
            )
        if request.url.path.endswith("/revoke"):
            return httpx.Response(200)
        if request.url.path.endswith("/calendars"):
            return httpx.Response(200, json={"id": "app-calendar"})
        if request.method == "GET" and request.url.path.endswith(
            "/calendars/app-calendar"
        ):
            return httpx.Response(200, json={"id": "app-calendar"})
        key = request.url.path.split("/")[-1]
        if request.method == "GET":
            return (
                httpx.Response(200, json=remote[key])
                if key in remote
                else httpx.Response(404)
            )
        if request.method == "DELETE":
            remote.pop(key, None)
            return httpx.Response(204)
        if request.method == "PUT" and key not in remote:
            return httpx.Response(404)
        body = json.loads(request.content)
        remote[body.get("id", key)] = body
        return httpx.Response(200, json=body)

    gateway.client = lambda: httpx.Client(transport=httpx.MockTransport(handle))
    return gateway, calls, remote


def connect(client):
    response = client.post(
        "/api/me/google/connect", json={"mode": "plan", "target": "app"}
    )
    assert response.status_code == 200
    query = parse_qs(urlsplit(response.json()["url"]).query)
    assert query["scope"] == [SCOPE]
    assert query["code_challenge_method"] == ["S256"]
    return query["state"][0]


def due(gateway, uid):
    value = gateway.read(uid)
    value.pop("nextSync", None)
    gateway.save(uid, value)
    gateway.sync(uid)


def test_oauth_encrypted_bound_single_use_and_no_email_access(google):
    client, db, uid, gateway, calls, remote = google
    state = connect(client)
    assert (
        client.get(
            "/api/me/google/callback", params={"state": "wrong", "code": "code"}
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/api/me/google/callback",
            params={"state": state, "code": "code"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    assert (
        client.get(
            "/api/me/google/callback", params={"state": state, "code": "code"}
        ).status_code
        == 400
    )
    encrypted = db.get_setting("google:" + uid)
    assert "REFRESH" not in encrypted and "client-secret" not in encrypted
    status = client.get("/api/me/google").json()
    assert status["connected"] and "refresh" not in str(status)
    assert not any("gmail" in str(r.url) for r in calls)
    client.delete("/api/me/google")
    assert gateway.read(uid) is None
    assert not client.get("/api/me/google").json()["connected"]


def test_sync_upsert_no_duplicates_updates_removals_and_privacy(google, monkeypatch):
    client, db, uid, gateway, calls, remote = google
    state = connect(client)
    client.get(
        "/api/me/google/callback",
        params={"state": state, "code": "code"},
        follow_redirects=False,
    )
    client.put(
        "/api/me/plans/real",
        json={"decision": "going", "revision": 0, "note": "PRIVATE NOTE"},
    )
    gateway.sync(uid)
    assert len(remote) == 1
    assert "PRIVATE NOTE" not in str(remote)
    assert gateway.status(uid)["lastSync"]
    def writes():
        return len(
            [r for r in calls if r.method in ("PUT", "POST") and "/events" in r.url.path]
        )
    previous = writes()
    due(gateway, uid)
    assert writes() == previous
    item = db.rows("entries")[0]
    item["title"] = "Updated event"
    db.put("entries", item["id"], item)
    due(gateway, uid)
    assert (
        len(remote) == 1 and next(iter(remote.values()))["summary"] == "Updated event"
    )
    monkeypatch.setattr(
        "backend.service.planning.decisions_for",
        lambda *_: {"real": {"status": "disputed", "reasons": ["Проверка дат"]}},
    )
    due(gateway, uid)
    assert len(remote) == 1
    client.put("/api/me/plans/real", json={"decision": "none", "revision": 1})
    due(gateway, uid)
    assert remote == {}
    assert all("/calendars/primary" not in r.url.path for r in calls)


def test_expired_state_session_binding_and_denial(google):
    client, db, uid, gateway, *_ = google
    state = connect(client)
    key = "google-oauth:" + uid
    value = json.loads(gateway.cipher().decrypt(db.get_setting(key).encode()))
    original = dict(value)
    value["session"] = "other-session"
    db.setting(key, gateway.cipher().encrypt(json.dumps(value).encode()).decode())
    assert (
        client.get(
            "/api/me/google/callback", params={"state": state, "code": "code"}
        ).status_code
        == 400
    )
    value = {**original, "expires": (now() - timedelta(minutes=1)).isoformat()}
    db.setting(key, gateway.cipher().encrypt(json.dumps(value).encode()).decode())
    assert (
        client.get(
            "/api/me/google/callback", params={"state": state, "code": "code"}
        ).status_code
        == 400
    )
    state = connect(client)
    assert (
        client.get(
            "/api/me/google/callback",
            params={"state": state, "error": "access_denied"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    assert gateway.read(uid) is None


def test_refresh_revocation_and_uncertain_create_are_not_retried(google):
    client, db, uid, gateway, *_ = google
    gateway.save(uid, {"refresh": "REFRESH", "mode": "plan", "events": {}})

    def fail(request):
        return httpx.Response(400, json={"error": "invalid_grant"})

    gateway.client = lambda: httpx.Client(transport=httpx.MockTransport(fail))
    gateway.sync(uid)
    assert gateway.status(uid)["needsReconnect"]
    value = gateway.read(uid)
    value.update(needsReconnect=False, creating=True)
    value.pop("nextSync", None)
    gateway.save(uid, value)
    calls = []

    def token_only(request):
        calls.append(request)
        return httpx.Response(200, json={"access_token": "ACCESS"})

    gateway.client = lambda: httpx.Client(transport=httpx.MockTransport(token_only))
    gateway.sync(uid)
    assert gateway.status(uid)["needsReconnect"]
    assert len(calls) == 1  # no second calendar created after uncertain result


def test_google_config_and_all_day_events():
    with pytest.raises(ValidationError):
        Config(google_client_id="missing-secrets")
    key = Fernet.generate_key().decode()
    config = Config(
        google_client_id="id", google_client_secret="secret", google_token_key=key
    )
    assert "secret" not in repr(config) and key not in repr(config)
    body = event_body(
        {
            "title": "Event",
            "allDay": True,
            "start": "2027-01-15T00:00:00+03:00",
            "end": "2027-01-17T00:00:00+03:00",
            "sourceUrl": "https://example.org",
            "transparent": True,
        }
    )
    assert body["start"] == {"date": "2027-01-15"} and body["end"] == {
        "date": "2027-01-17"
    }
    assert body["transparency"] == "transparent" and "attendees" not in body


def test_disabled_integration_authentication_and_csrf(service_fixture):  # noqa: F811
    client, db, _, uid, _ = service_fixture
    assert client.get("/api/me/google").json()["available"] is False
    assert (
        client.post(
            "/api/me/google/connect", json={"mode": "plan", "target": "app"}
        ).status_code
        == 503
    )
    assert client.get("/api/me/google/callback").status_code == 503
    csrf = client.headers.pop("X-CSRF-Token")
    assert (
        client.post(
            "/api/me/google/connect", json={"mode": "plan", "target": "app"}
        ).status_code
        == 403
    )
    client.headers["X-CSRF-Token"] = csrf
    client.cookies.clear()
    assert client.get("/api/me/google").status_code == 401


def test_disabled_user_stops_sync_and_other_user_cannot_disconnect(google):
    client, db, uid, gateway, calls, _ = google
    gateway.save(uid, {"refresh": "REFRESH", "mode": "plan", "events": {}})
    gateway.disconnect("another-user")
    assert gateway.read(uid)["refresh"] == "REFRESH"
    with db.connect() as conn:
        conn.execute("UPDATE users SET active=0 WHERE id=?", (uid,))
    gateway.sync(uid)
    assert calls == []


def test_callback_access_log_redacts_authorization_code():
    import logging
    from backend.service.api import OAuthAccessFilter

    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("local", "GET", "/api/me/google/callback?code=SECRET&state=STATE", "1.1", 303),
        None,
    )
    OAuthAccessFilter().filter(record)
    assert "SECRET" not in record.getMessage() and "STATE" not in record.getMessage()


def test_primary_calendar_only_going_and_preserves_personal_events(google):
    client, db, uid, gateway, calls, remote = google
    remote["personal"] = {"summary": "Личная встреча"}
    response = client.post(
        "/api/me/google/connect", json={"mode": "plan", "target": "primary"}
    )
    query = parse_qs(urlsplit(response.json()["url"]).query)
    assert query["scope"] == [PRIMARY_SCOPE]
    result = client.get(
        "/api/me/google/callback",
        params={"state": query["state"][0], "code": "code"},
        follow_redirects=False,
    )
    assert result.status_code == 303
    client.put("/api/me/plans/real", json={"decision": "saved", "revision": 0})
    gateway.sync(uid)
    assert set(remote) == {"personal"}
    client.put(
        "/api/me/plans/real",
        json={"decision": "going", "revision": 1, "note": "PRIVATE"},
    )
    due(gateway, uid)
    assert len(remote) == 2
    assert not any(r.url.path.endswith("/calendars") for r in calls)
    assert all(
        "/calendars/primary/" in r.url.path for r in calls if "/events" in r.url.path
    )
    event_id = next(k for k in remote if k != "personal")
    assert "PRIVATE" not in str(remote[event_id])
    due(gateway, uid)
    assert len(remote) == 2
    client.put("/api/me/plans/real", json={"decision": "none", "revision": 2})
    due(gateway, uid)
    assert remote == {"personal": {"summary": "Личная встреча"}}


def test_primary_never_overwrites_unmarked_event(google):
    client, db, uid, gateway, calls, remote = google
    gateway.save(
        uid,
        {
            "refresh": "REFRESH",
            "target": "primary",
            "mode": "plan",
            "events": {"real": {"id": "personal", "hash": ""}},
        },
    )
    remote["personal"] = {"summary": "Личная встреча"}
    client.put("/api/me/plans/real", json={"decision": "going", "revision": 0})
    gateway.sync(uid)
    assert remote["personal"] == {"summary": "Личная встреча"}
    assert not any(r.method in ("PUT", "DELETE") for r in calls)
    assert gateway.status(uid)["error"]


def test_primary_rejects_overview_and_insufficient_scope(google):
    client, db, uid, gateway, calls, remote = google
    assert (
        client.post(
            "/api/me/google/connect", json={"mode": "overview", "target": "primary"}
        ).status_code
        == 422
    )
    state = parse_qs(
        urlsplit(
            client.post(
                "/api/me/google/connect", json={"mode": "plan", "target": "primary"}
            ).json()["url"]
        ).query
    )["state"][0]
    gateway.client = lambda: httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200, json={"refresh_token": "REFRESH", "scope": SCOPE}
            )
        )
    )
    assert (
        client.get(
            "/api/me/google/callback", params={"state": state, "code": "code"}
        ).status_code
        == 400
    )
    assert gateway.read(uid) is None


def test_primary_reconnect_restores_ids_without_duplicates(google):
    client, db, uid, gateway, calls, remote = google
    client.put("/api/me/plans/real", json={"decision": "going", "revision": 0})
    gateway.save(
        uid, {"refresh": "REFRESH", "target": "primary", "mode": "plan", "events": {}}
    )
    gateway.sync(uid)
    assert len(remote) == 1
    old_ids = set(remote)
    gateway.disconnect(uid)
    assert gateway.read(uid) is None
    ledger = db.get_setting("google-ledger:" + uid + ":primary")
    assert "REFRESH" not in ledger and "ACCESS" not in ledger
    r = client.post(
        "/api/me/google/connect", json={"target": "primary", "mode": "plan"}
    )
    state = parse_qs(urlsplit(r.json()["url"]).query)["state"][0]
    assert (
        client.get(
            "/api/me/google/callback",
            params={"state": state, "code": "new"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    gateway.sync(uid)
    assert set(remote) == old_ids
    client.put("/api/me/plans/real", json={"decision": "none", "revision": 1})
    due(gateway, uid)
    assert remote == {}


def test_secondary_calendar_reconnect_reuses_existing_calendar(google):
    client, db, uid, gateway, calls, remote = google
    client.put("/api/me/plans/real", json={"decision": "going", "revision": 0})
    gateway.save(
        uid, {"refresh": "REFRESH", "target": "app", "mode": "plan", "events": {}}
    )
    gateway.sync(uid)
    before_ids = set(remote)
    before_creates = sum(
        r.method == "POST" and r.url.path.endswith("/calendars") for r in calls
    )
    gateway.disconnect(uid)
    state = connect(client)
    assert (
        client.get(
            "/api/me/google/callback",
            params={"state": state, "code": "new"},
            follow_redirects=False,
        ).status_code
        == 303
    )
    gateway.sync(uid)
    assert set(remote) == before_ids
    assert (
        sum(r.method == "POST" and r.url.path.endswith("/calendars") for r in calls)
        == before_creates
    )


def test_secondary_restore_does_not_use_calendar_without_access(google):
    client, db, uid, gateway, calls, remote = google
    gateway.save(
        uid,
        {
            "refresh": "REFRESH",
            "target": "app",
            "mode": "plan",
            "events": {"old": {"id": "old-id", "hash": "old"}},
            "restoreCalendar": "unavailable-calendar",
        },
    )
    gateway.sync(uid)
    assert gateway.read(uid)["calendar"] == "app-calendar"
    assert gateway.read(uid)["events"] == {}
    assert not any("unavailable-calendar/events" in str(r.url) for r in calls)


def test_primary_busy_private_flow(google):
    from backend.service.identity import digest

    client, db, uid, gateway, calls, remote = google
    gateway.save(
        uid,
        {
            "target": "primary",
            "mode": "plan",
            "refresh": "REFRESH",
            "events": {"real": {"id": "mine"}},
        },
    )
    start = "2027-01-15T08:30:00Z"
    fail = False

    def handle(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "TOKEN"})
        assert request.method == "GET" and request.url.path.endswith("/primary/events")
        assert "summary" not in request.url.params["fields"]
        assert request.url.params["singleEvents"] == "true"
        if fail:
            return httpx.Response(503)
        if "pageToken" not in request.url.params:
            return httpx.Response(
                200,
                json={
                    "nextPageToken": "more",
                    "items": [
                        {"id": "mine"},
                        {"transparency": "transparent"},
                        {"status": "cancelled"},
                        {
                            "extendedProperties": {
                                "private": {"mediaIntelOwner": digest(uid)}
                            }
                        },
                        {"attendees": [{"self": True, "responseStatus": "declined"}]},
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "secret",
                        "summary": "SECRET",
                        "start": {"dateTime": start},
                        "end": {"dateTime": "2027-01-15T10:00:00Z"},
                    }
                ]
            },
        )

    gateway.client = lambda: httpx.Client(transport=httpx.MockTransport(handle))

    def put(**args):
        return client.put("/api/me/plans/real", json={"decision": "going", **args})

    first = put()
    assert first.status_code == 409 and "SECRET" not in first.text
    prompt = first.json()["detail"]
    assert prompt["conflicts"][0]["durationMinutes"] == 30
    assert put(resolution="replace", conflictToken=prompt["token"]).status_code == 409
    assert put(resolution="keep", conflictToken=prompt["token"]).status_code == 200

    def check():
        return client.get("/api/me/google/busy").json()

    assert check()["conflicts"][0]["status"] == "accepted"
    start = "2027-01-15T08:00:00Z"
    assert check()["conflicts"][0]["status"] == "open"
    assert (
        put(revision=1, resolution="keep", conflictToken=prompt["token"]).status_code
        == 409
    )
    start = "2027-01-15T09:00:00Z"
    assert check()["conflicts"] == []
    fail = True
    assert check()["status"] == "unavailable"
    gateway.save(uid, {"target": "app", "refresh": "REFRESH"})
    assert check()["status"] == "inactive"


def test_google_all_day_in_calendar_zone(google):
    client, db, uid, gateway, _, _ = google
    gateway.save(uid, {"target": "primary", "mode": "plan", "refresh": "REFRESH"})

    def handle(request):
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "TOKEN"})
        return httpx.Response(
            200,
            json={
                "timeZone": "America/Los_Angeles",
                "items": [
                    {"start": {"date": "2027-01-15"}, "end": {"date": "2027-01-16"}}
                ],
            },
        )

    gateway.client = lambda: httpx.Client(transport=httpx.MockTransport(handle))

    def prompt():
        response = client.put("/api/me/plans/real", json={"decision": "going"})
        assert response.status_code == 409
        return response.json()["detail"]["conflicts"][0]

    assert prompt()["durationMinutes"] == 60
    entry = db.rows("entries")[0]
    db.put("entries", "real", {**entry, "allDay": True})
    assert prompt()["certainty"] == "potential"

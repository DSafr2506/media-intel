from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor

import pytest
from backend.app.catalog import Entry
from backend.service import reminders
from backend.service.conflicts import schedule_key
from backend.tests.test_service import service as service_fixture  # noqa: F401

START = datetime(2027, 1, 15, 7, tzinfo=timezone.utc)
AT = START - timedelta(hours=2)


@pytest.fixture
def plan(service_fixture, monkeypatch):  # noqa: F811
    client, db, _, uid, _ = service_fixture
    monkeypatch.setattr(reminders, "now", lambda: AT)
    event = db.rows("entries")[0]
    db.put("entries", event["id"], {**event, "checkedAt": AT.isoformat()})
    assert (
        client.put(
            "/api/me/plans/real", json={"decision": "going", "note": "PRIVATE"}
        ).status_code
        == 200
    )
    return client, db, uid, db.rows("entries")[0]


def test_dedup_snooze_and_next_lead(plan):
    client, db, uid, _ = plan

    def read():
        return client.get("/api/me/state").json()["planReminders"]["items"]

    with ThreadPoolExecutor(max_workers=3) as pool:
        copies = list(pool.map(lambda _: reminders.inbox(db, uid)["items"], range(3)))
    assert copies[0] == copies[1] == copies[2] == read()
    (first,) = read()
    assert first["minutesBefore"] == 1440 and "PRIVATE" not in str(first)
    path = "/api/me/plan-reminders/" + first["id"]
    assert client.post(path, json={"action": "snooze"}).status_code == 200
    assert not read()
    assert reminders.inbox(db, uid, at=AT + timedelta(minutes=10))["items"] == [first]
    assert client.post(path, json={"action": "dismiss"}).status_code == 200
    assert not read()
    (last,) = reminders.inbox(db, uid, at=START - timedelta(hours=1))["items"]
    assert last["minutesBefore"] == 60 and first["id"] != last["id"]
    assert not reminders.inbox(db, uid, at=START)["items"]


def test_settings_and_changes(plan):
    client, db, uid, event = plan

    def items():
        return reminders.inbox(db, uid)["items"]

    path = "/api/me/plan-reminders"
    assert (
        client.put(
            path, json={"channels": ["telegram"], "minutesBefore": [60]}
        ).status_code
        == 422
    )
    for minutes in [[], [15], [60], [180]]:
        assert (
            client.put(
                path, json={"channels": ["in_app"], "minutesBefore": minutes}
            ).status_code
            == 200
        )
        assert bool(items()) == (minutes == [180])
    (original,) = items()
    db.put(
        "entries",
        "real",
        {**event, "start": (START + timedelta(minutes=15)).isoformat()},
    )
    assert items()[0]["id"] != original["id"]
    db.put("entries", "real", {**event, "status": "cancelled"})
    assert not items()
    db.put("entries", "real", event)
    assert (
        client.put(
            "/api/me/plans/real", json={"decision": "saved", "revision": 1}
        ).status_code
        == 200
    )
    assert not items()


def test_conflict_after_move_and_accept(plan):
    client, db, uid, event = plan
    other = {
        **event,
        "id": "second",
        "start": (START + timedelta(days=2)).isoformat(),
        "end": (START + timedelta(days=3)).isoformat(),
    }
    db.put("entries", "second", other)
    path = "/api/me/plans/second"
    assert client.put(path, json={"decision": "going"}).status_code == 200
    (initial,) = reminders.inbox(db, uid)["items"]
    reminders.respond(db, uid, initial["id"], "dismiss")
    db.put("entries", "second", {**event, "id": "second"})
    a, b = reminders.inbox(db, uid)["items"]
    assert a["otherIds"] == ["second"] and b["otherIds"] == ["real"]
    value = {"decision": "going", "revision": 1}
    token = client.put(path, json=value).json()["detail"]["token"]
    assert (
        client.put(
            path, json={**value, "resolution": "keep", "conflictToken": token}
        ).status_code
        == 200
    )
    assert all(not x["otherIds"] for x in reminders.inbox(db, uid)["items"])


def test_google_private_and_worker(plan, monkeypatch):
    client, db, uid, event = plan
    c = {
        "eventA": "real",
        "schedule": schedule_key(Entry.model_validate(event)),
        "conflictId": "test",
        "status": "open",
        "otherTitle": "SECRET",
    }
    monkeypatch.setattr(
        reminders,
        "availability",
        lambda *_, **kw: {"conflicts": [c], "status": "checked"},
    )
    result = reminders.tick(db, None, uid)
    assert result["items"][0]["google"] and "SECRET" not in str(
        db.get_setting("plan-inbox:" + uid)
    )
    assert reminders.inbox(db, uid) == result
    c["status"] = "accepted"
    assert not reminders.tick(db, None, uid)["items"][0]["google"]
    assert (
        client.post(
            "/api/me/plan-reminders/missing", json={"action": "dismiss"}
        ).status_code
        == 404
    )


def test_all_day_local_morning():
    event = Entry(
        id="a",
        service="local",
        city="other",
        title="Test",
        eventType="meetup",
        allDay=True,
        eventZone="Asia/Tokyo",
        start="2027-01-15T00:00:00+09:00",
        end="2027-01-16T00:00:00+09:00",
    )
    morning = datetime(2027, 1, 14, 0, tzinfo=timezone.utc)
    assert reminders.window(event, [1440, 60], morning - timedelta(seconds=1)) is None
    assert reminders.window(event, [1440, 60], morning) == 1440
    assert reminders.window(event, [60], morning + timedelta(hours=14)) is None

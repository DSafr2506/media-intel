import pytest
from backend.app.catalog import Entry
from backend.service.conflicts import compare
from backend.tests.test_service import service  # noqa: F401


def event(name, start, end, **kwargs):
    return Entry(
        id=name,
        title=name,
        service="local",
        city="moscow",
        eventType="meetup",
        start="2027-01-15T" + start if start else None,
        end="2027-01-15T" + end if end else None,
        **kwargs,
    )


@pytest.mark.parametrize(
    "start,end,kind,minutes",
    [
        ("07:00Z", "09:00Z", "full_overlap", 120),
        ("11:00+03:00", "13:00+03:00", "partial_overlap", 60),
        ("07:15Z", "08:00Z", "nested", 45),
        ("09:00Z", "10:00Z", None, None),
        ("11:00Z", None, "same_day", None),
        (None, None, None, None),
    ],
)
def test_intervals(start, end, kind, minutes):
    a = event("a", "10:00+03:00", "12:00+03:00")
    b = event("b", start, end)
    c = compare(b, a, "me")
    if not kind:
        assert c is None
    else:
        assert c["type"] == kind and c["durationMinutes"] == minutes
        assert c["eventA"] == "a" and c["eventB"] == "b"


def test_days_and_travel():
    a = event("a", "00:00+03:00", "12:00+03:00", address="A")
    b = event("b", "12:30+03:00", "13:00+03:00", address="B")
    assert compare(a, b, "me")["type"] == "travel"
    b.attendanceMode = "online"
    assert compare(a, b, "me") is None
    b.allDay = True
    b.end = "2027-01-17T00:00+03:00"
    assert compare(a, b, "me")["certainty"] == "potential"
    a.start = "2027-01-16T21:00Z"
    a.end = "2027-01-16T22:00Z"
    assert compare(a, b, "me") is None
    a.start = "2027-01-16T20:00Z"
    assert compare(a, b, "me")["type"] == "same_day"
    a.status = "cancelled"
    assert compare(a, b, "me") is None


def test_private_resolution(service):  # noqa: F811
    client, db, _, uid, _ = service

    def put(key, revision=0, **fields):
        return client.put(
            "/api/me/plans/" + key,
            json={"decision": "going", "revision": revision, **fields},
        )

    b = event("b", "08:00Z", "10:00Z")
    db.put("entries", "b", b.model_dump())
    assert put("real", note="PRIVATE").status_code == 200
    prompt = put("b")
    assert prompt.status_code == 409 and "PRIVATE" not in prompt.text
    token = prompt.json()["detail"]["token"]
    assert put("b", resolution="replace", conflictToken="old").status_code == 409
    assert put("real", 1, note="PRIVATE").status_code == 200
    changed = put("b", resolution="replace", conflictToken=token)
    assert changed.status_code == 409
    token = changed.json()["detail"]["token"]
    kept = put("b", resolution="keep", conflictToken=token).json()
    assert kept["conflicts"][0]["status"] == "accepted"
    assert put("b", 1, note="edit").status_code == 200
    b.start = "2027-01-15T08:30Z"
    db.put("entries", "b", b.model_dump())
    assert client.get("/api/me/state").json()["conflicts"][0]["status"] == "open"
    fresh = put("b", 2, resolution="replace", conflictToken=token)
    assert fresh.status_code == 409
    token = fresh.json()["detail"]["token"]
    assert put("b", 1, resolution="replace", conflictToken=token).status_code == 409
    assert len(client.get("/api/me/state").json()["conflicts"]) == 1
    updated = put("b", 2, resolution="replace", conflictToken=token).json()
    assert updated["conflicts"] == []
    old = next(p for p in updated["plans"] if p["event_id"] == "real")
    assert old["decision"] == "none" and old["note"] == "PRIVATE"
    assert put("real", old["revision"]).status_code == 409

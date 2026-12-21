import json
from datetime import datetime, timedelta, timezone
from threading import Event
from types import SimpleNamespace

import pytest

from backend.app.catalog import verification
from backend.app.registry import load_registry
from backend.service.cli import migrate
from backend.service.discovery_jobs import job_key
from backend.service.documents import snapshot
from backend.service.extraction import prepare
from backend.service.planning import Planning
from backend.service.registry import seed_registry, discovery_inputs
from backend.service.storage import Storage
from backend.service.updates import run_updates
from backend.service.verification import (
    assess,
    decisions_for,
    local_span,
    run_verification,
)

URL = "https://example.org/forum"
SOURCE = dict(url=URL, service="conference", official=True, organizer="Company")
AT = datetime(2026, 12, 14, tzinfo=timezone.utc)
BANNER = "Test Forum 2027 Moscow, 23-24-25 June 2027"


@pytest.fixture
def store():
    db = Storage("sqlite://")
    migrate(db)
    src = load_registry()
    raw = src["editions"][0]
    raw.update(title="Test Forum 2027", website=URL, city="Москва", country="Россия")
    src["editions"] = [raw]
    seed_registry(db, src)
    yield db, discovery_inputs(db, 2027)[0]
    db.close()


def page(store, banner=BANNER, url=URL, **updates):
    db, seed = store
    obj = dict(
        name="Test Forum 2027",
        startDate="2027-06-23",
        endDate="2027-06-25",
        eventAttendanceMode="OfflineEventAttendanceMode",
        eventStatus="EventScheduled",
        organizer={"name": "Company"},
        location={
            "name": "Hall",
            "address": {
                "addressLocality": "Moscow",
                "addressCountry": "RU",
                "streetAddress": "Street 1",
            },
        },
    )
    obj["@type"] = "Event"
    obj.update(updates)
    html = f'<script type="application/ld+json">{json.dumps(obj)}</script><h1>{banner}</h1>'
    doc = snapshot(db, url, html.encode(), "html")
    doc["observedAt"] = AT.isoformat()
    a = dict(
        url=url, status="candidate", runId="run", document=doc, checkedAt=AT.isoformat()
    )
    facts, _ = prepare(db, seed, a, 3400)
    return a, dict(runId="run", documentId=doc["id"], facts=facts)


@pytest.mark.parametrize(
    "changes,status",
    [
        ({}, "verified"),
        (dict(organizer=None), "pending"),
        (dict(organizer={"name": "Other"}), "disputed"),
        (dict(eventAttendanceMode=None), "pending"),
        (dict(name="Test Forum Workshop 2027"), "pending"),
        (dict(startDate="2026-06-23"), "pending"),
        (dict(endDate="2027-06-26"), "disputed"),
        (dict(eventStatus="EventPostponed"), "disputed"),
        (dict(eventStatus="EventCancelled"), "disputed"),
        (dict(eventStatus="EventRescheduled"), "disputed"),
        (
            dict(
                eventStatus="EventCancelled",
                banner="Test Forum 2027 cancelled? Moscow, 23-25 June 2027",
            ),
            "disputed",
        ),
        (
            dict(
                eventStatus="EventCancelled",
                banner="Test Forum 2027 cancelled. Moscow, 23-25 June 2027. Event postponed",
            ),
            "disputed",
        ),
        (
            dict(banner="Test Forum 2027 registration deadline 23-25 June 2027"),
            "pending",
        ),
        (dict(banner=BANNER + " Event cancelled"), "disputed"),
    ],
)
def test_evidence(store, changes, status):
    decision = assess(*store, *page(store, **changes), [SOURCE], AT)
    assert decision["status"] == status, decision
    if status == "verified":
        assert decision["fields"]["end"] == "2027-06-26T00:00:00+03:00"
    else:
        assert decision["reasons"] and "fields" not in decision


def test_replay(store):
    a, record = page(store)
    for sources in (
        [],
        [dict(SOURCE, enabled=False)],
        [dict(SOURCE, url=URL + "/other")],
    ):
        assert assess(*store, a, record, sources, AT)["status"] == "pending"
    assert (
        assess(*store, a, record, [SOURCE], AT + timedelta(hours=73))["status"]
        == "pending"
    )
    assert (
        assess(*store, a, dict(record, runId="old"), [SOURCE], AT)["status"]
        == "pending"
    )
    record["facts"].append(
        dict(method="model", field="city", value="Paris", quote="Paris")
    )
    assert any(
        "Цитата" in x for x in assess(*store, a, record, [SOURCE], AT)["reasons"]
    )
    with pytest.raises(ValueError):
        assess(*store, dict(a, url="https://other.example.org/"), record, [SOURCE], AT)


@pytest.mark.parametrize(
    "start", ["2027-03-28T02:30", "2027-10-31T02:30", "2027-06-01T10:00+03:00"]
)
def test_unreliable_local_time(start):
    with pytest.raises(ValueError):
        local_span(start, "2027-11-02T12:00", "Europe/Madrid")


def test_projection(store, monkeypatch):
    db, seed = store
    config = SimpleNamespace(catalog_year=2027)
    for module in ("verification", "planning", "updates"):
        monkeypatch.setattr("backend.service." + module + ".now", lambda: AT)
    original = db.rows("entries")
    a, record = page(store)
    db.put("sources", "source", SOURCE)
    db.setting("announcement:2027:" + seed.edition_id, a)
    db.setting(job_key(2027), dict(state="done", runId="run"))
    db.setting("extraction-job:2027", dict(done=True, runId="run"))
    db.setting("extraction:2027:" + seed.edition_id, record)
    planning = Planning(db, SimpleNamespace(config=config))
    run_verification(db, config, Event())
    assert db.rows("entries") == original
    assert not planning.entries()
    for _ in range(2):
        run_verification(db, config, Event())
        run_updates(db, config, Event())
        (entry,) = planning.entries()
        assert entry.id == seed.event_id and verification(entry, AT)[0] == "verified"
    assert db.rows("entries")[0]["status"] == "active"
    db.put("sources", "source", dict(SOURCE, enabled=False))
    (held,) = planning.entries()
    assert held.status == "pending" and held.start == entry.start
    run_verification(db, config, Event())
    assert decisions_for(db, 2027)[seed.event_id]["status"] == "pending"


@pytest.mark.parametrize(
    "case",
    [
        "confirmed",
        "untrusted",
        "repeated",
        "negated",
        "different",
        "cancelled",
        "copy",
        "stale",
        "new_run",
        "stop",
        "missing",
    ],
)
def test_resolution(store, monkeypatch, case):
    from backend.service.resolution import run_resolution

    db, seed = store
    config = SimpleNamespace(catalog_year=2027)
    for module in ("verification", "resolution"):
        monkeypatch.setattr("backend.service." + module + ".now", lambda: AT)
    db.put("sources", "source", SOURCE)
    other_url = URL + "/update"
    if case != "untrusted":
        db.put("sources", "second", dict(SOURCE, url=other_url))
    primary, record = page(store, BANNER + " Moscow, 12-14 July 2027")
    db.setting("announcement:2027:" + seed.edition_id, primary)
    db.setting(job_key(2027), dict(state="done", runId="run"))
    db.setting("extraction-job:2027", dict(done=True, runId="run"))
    db.setting("extraction:2027:" + seed.edition_id, record)
    stop = Event()
    run_verification(db, config, stop)
    assert decisions_for(db, 2027)[seed.event_id]["status"] == "disputed"
    options = {}
    if case == "cancelled":
        options["eventStatus"] = "EventCancelled"
    if case == "different":
        options["startDate"] = "2027-06-24"
    banner = "Test Forum 2027 confirmed dates: 23-25 June 2027"
    if case == "negated":
        banner = banner.replace("confirmed", "unconfirmed")
    if case == "repeated":
        banner = BANNER
    if case == "different":
        banner = banner.replace("23-25", "24-25")
    other, _ = page(store, banner, url=other_url, **options)
    if case == "copy":
        other = primary
    if case == "stale":
        other["document"]["observedAt"] = (AT - timedelta(days=5)).isoformat()
    calls = []

    def lookup(*args, **kwargs):
        calls.append(kwargs["primary"]["url"])
        if case == "new_run":
            db.setting(job_key(2027), dict(state="done", runId="next"))
        if case == "stop":
            stop.set()
        if case == "missing":
            return dict(reason="robots_denied", status="missing")
        return dict(other, reason="json_ld")

    monkeypatch.setattr("backend.service.resolution.discover", lookup)
    original = db.rows("entries")
    run_resolution(db, config, stop)
    run_resolution(db, config, stop)
    assert calls == [URL]
    assert db.rows("entries") == original
    decision = db.get_setting("verification:2027")["decisions"][seed.event_id]
    if case in ("stop", "new_run"):
        assert "resolution" not in decision
        return
    report = decision["resolution"]
    assert report["primary"]["documentId"] == primary["document"]["id"]
    if case == "confirmed":
        assert report["state"] == "resolved" and decision["status"] == "verified", (
            report
        )
        assert decision["fields"]["sourceUrl"] == other_url
        monkeypatch.setattr("backend.service.updates.now", lambda: AT)
        run_updates(db, config, stop)
        assert db.rows("entries")[0]["sourceUrl"] == other_url
    else:
        assert report["state"] == "review" and decision["status"] == "disputed"
    if case == "different":
        assert "start" in report["differences"]


def stage(store, monkeypatch, run, **changes):
    db, seed = store
    config = SimpleNamespace(catalog_year=2027)
    for module in ("verification", "planning", "updates"):
        monkeypatch.setattr("backend.service." + module + ".now", lambda: AT)
    monkeypatch.setattr("backend.app.catalog.current_time", lambda: AT)
    a, record = page(store, **changes)
    db.put("sources", "source", SOURCE)
    db.setting("announcement:2027:" + seed.edition_id, dict(a, runId=run))
    db.setting(job_key(2027), dict(state="done", runId=run))
    db.setting("extraction-job:2027", dict(done=True, runId=run))
    db.setting("extraction:2027:" + seed.edition_id, dict(record, runId=run))
    run_verification(db, config, Event())
    return config


def test_publish_move_and_cancel_keeps_plan(store, monkeypatch):
    from backend.service.identity import Identity
    from backend.service.planning import PlanInput

    db, seed = store
    config = stage(store, monkeypatch, "initial")
    identity = Identity(db, config)
    user = identity.create_admin(
        "test@example.org", "strong-test-password-2027", "Admin"
    )
    with db.connect() as conn:
        conn.execute("INSERT INTO telegram_links(user_id,chat_id) VALUES(?,?)", (user, "42"))
    db.put("subscribers", "42", {"chatId": "42", "active": True})
    planning = Planning(db, identity)
    plan = planning.put(
        user, seed.event_id, PlanInput(decision="going", note="only me")
    )["plans"]
    link = {"events": {seed.event_id: {"id": "stable-external-id"}}}
    db.setting("google:" + user, link)
    run_updates(db, config, Event())
    (original,) = planning.calendar_entries(user)
    assert original["start"].startswith("2027-06-23")
    stage(store, monkeypatch, "refresh", banner=BANNER + " Updated content")
    run_updates(db, config, Event())
    (repeated,) = planning.calendar_entries(user)
    assert original["calendarSequence"] == repeated["calendarSequence"]
    assert original["evidence"]["documentHash"] != repeated["evidence"]["documentHash"]
    stage(
        store,
        monkeypatch,
        "moved",
        banner="Test Forum 2027 rescheduled. Moscow, 24-25 June 2027",
        eventStatus="https://schema.org/EventRescheduled",
        startDate="2027-06-24",
    )
    run_updates(db, config, Event())
    (moved,) = planning.calendar_entries(user)
    assert moved["id"] == seed.event_id and moved["start"].startswith("2027-06-24")
    assert moved["calendarSequence"] > original["calendarSequence"]
    stage(
        store,
        monkeypatch,
        "cancelled",
        banner="Test Forum 2027 cancelled. Moscow, 24-25 June 2027",
        eventStatus="https://schema.org/EventCancelled",
        startDate="2027-06-24",
    )
    run_updates(db, config, Event())
    (cancelled,) = planning.calendar_entries(user)
    assert cancelled["cancelled"] and cancelled["id"] == seed.event_id
    assert cancelled["calendarSequence"] > moved["calendarSequence"]
    stage(store, monkeypatch, "stale_banner")
    run_updates(db, config, Event())
    assert planning.calendar_entries(user) == [cancelled]
    assert planning.state(user)["plans"] == plan
    assert db.get_setting("google:" + user) == link
    assert len(db.rows("entries")) == 1
    with db.connect() as conn:
        notices = [r[0] for r in conn.execute("SELECT payload FROM outbox WHERE id LIKE 'change:%'")]
        assert len(notices) == 2
        assert sum("Мероприятие перенесено" in json.loads(x)["text"] for x in notices) == 1
        assert sum("Мероприятие отменено" in json.loads(x)["text"] for x in notices) == 1
        versions = conn.execute(
            "SELECT payload FROM event_revisions ORDER BY observed_at"
        ).fetchall()
        assert len(versions) == 4 and "only me" not in str([row[0] for row in versions])


@pytest.mark.parametrize(
    "reason", ["new_run", "source", "seed", "manual", "stop", "snapshot", "missing"]
)
def test_hold_does_not_replace_card(store, monkeypatch, reason):
    db, seed = store
    config = stage(store, monkeypatch, "first")
    run_updates(db, config, Event())
    stage(
        store,
        monkeypatch,
        "second",
        startDate="2027-06-24",
        banner="Test Forum 2027 Moscow, 24-25 June 2027",
    )
    stop = Event()
    if reason == "new_run":
        db.setting(job_key(2027), dict(state="done", runId="other"))
    if reason == "source":
        db.put("sources", "source", dict(SOURCE, enabled=False))
    if reason == "manual":
        entry = db.rows("entries")[0]
        entry["evidence"]["reviewedDocumentHash"] = entry["evidence"]["documentHash"]
        db.put("entries", seed.event_id, entry)
    if reason == "stop":
        stop.set()
    if reason == "missing":
        stage(store, monkeypatch, "third", organizer=None)
    with db.connect() as conn:
        if reason == "seed":
            seed.title = "Changed"
            conn.execute(
                "UPDATE conference_editions SET seed=?", (seed.model_dump_json(),)
            )
        if reason == "snapshot":
            conn.execute("DELETE FROM source_documents")
    before = db.rows("entries")
    run_updates(db, config, stop)
    assert db.rows("entries") == before
    assert before[0]["start"].startswith("2027-06-23")


def test_update_rollback_and_retry(store, monkeypatch):
    db, seed = store
    config = stage(store, monkeypatch, "first")
    before = db.rows("entries")
    original = db.setting

    def fail(key, value):
        if key == "verification:2027":
            raise RuntimeError("interrupted")
        original(key, value)

    with monkeypatch.context() as m:
        m.setattr(db, "setting", fail)
        with pytest.raises(RuntimeError):
            run_updates(db, config, Event())
    assert db.rows("entries") == before
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM event_revisions").fetchone()[0] == 0
    run_updates(db, config, Event())
    assert db.rows("entries")[0]["status"] == "active"


def test_legacy_collector_cannot_publish_registered_edition(store, monkeypatch):
    from backend.service.collection import Collector
    from backend.service.config import Config
    from backend.service.documents import read_snapshot

    db, seed = store
    original = db.rows("entries")
    primary, _ = page(store, eventStatus="https://schema.org/EventScheduled", url=URL)
    html = read_snapshot(db, primary["document"]["id"]).decode()
    monkeypatch.setattr("backend.service.collection.current_time", lambda: AT)
    monkeypatch.setattr(
        "backend.service.collection.fetch_page",
        lambda url, **kw: ("" if url.endswith("robots.txt") else html, url),
    )
    collector = Collector(db, Config(catalog_year=2027), None)
    result = collector.run(dict(SOURCE, discover=False))
    assert result["count"] == 1
    assert db.rows("entries") == original


@pytest.mark.parametrize(
    "change,expected",
    [
        ("valid", "verified"),
        ("archive", "verified"),
        ("disabled", "pending"),
        ("conflict", "pending"),
        ("cancelled", "pending"),
        ("mode", "pending"),
        ("registration", "pending"),
        ("wrong_owner", "disputed"),
        ("stale", "pending"),
        ("missing_field", "pending"),
        ("other_city", "disputed"),
        ("other_title", "pending"),
    ],
)
def test_reviewed_layout_proof(store, change, expected):
    from backend.tests.test_organizers import PAGE

    db, seed = store
    url = "https://itm-ai.ru/"
    seed = seed.model_copy(
        update={
            "website": url,
            "title": "ITM-AI 2027" if change != "other_title" else "ИИ 2027",
            "city": "Москва" if change != "other_city" else "Алматы",
        }
    )
    body = (
        PAGE
        + ' Очное с трансляцией Заочное участие ООО "КОНСЭФ" <a href="/registration/">Регистрация</a>'
    )
    if change == "archive":
        body += " Архив ИТМ ИИ 2026"
    if change == "conflict":
        body += " 13-14 февраля 2027"
    if change == "cancelled":
        body += " Конференция отменена"
    if change == "mode":
        body = body.replace("Очное с трансляцией", "Программа")
    if change == "registration":
        body = body.replace("/registration/", "https://elsewhere.org/")
    doc = snapshot(db, url, body.encode(), "html")
    doc["observedAt"] = (AT - timedelta(days=4 if change == "stale" else 0)).isoformat()
    announcement = dict(
        url=url, status="candidate", document=doc, checkedAt=AT.isoformat(), runId="run"
    )
    facts, _ = prepare(db, seed, announcement, 3400)
    if change == "missing_field":
        facts = facts[:-1]
    record = dict(documentId=doc["id"], runId="run", facts=facts)
    source = dict(
        url=url, enabled=change != "disabled", official=True, service="conference"
    )
    if change == "wrong_owner":
        source["organizer"] = "Another company"
    decision = assess(db, seed, announcement, record, [source], AT)
    assert decision["status"] == expected, decision
    if expected == "verified":
        fields = decision["fields"]
        assert fields["attendanceMode"] == "hybrid" and fields["allDay"]
        assert fields["end"].startswith("2027-02-13")
        assert fields["registrationUrl"] == url + "registration/"
        assert fields["evidence"]["organizerReference"] == url + "vizitors/"


@pytest.mark.parametrize("extra,expected", [
    ("Регистрация участников до 15 июня 2027", "2027-06-15"),
    ("Registration deadline: June 15, 2027 at 17:00 UTC", "2027-06-15T17:00:00+00:00"),
    ("Регистрация до 15.06.2027 в 17:00 МСК", "2027-06-15T17:00:00+03:00"),
    ("Early bird registration closes 10 June 2027", None),
    ("Speaker registration deadline: June 15, 2027", None),
    ("Окончание регистрации докладчиков 15 июня 2027", None),
    ("Регистрация до 31 февраля 2027", None),
    ("Регистрация до 15 июня", None),
    ("Регистрация до 10 июля 2027", None),
    ("Регистрация до 10 июня 2027. Регистрация до 15 июня 2027", None),
])
def test_registration_deadline_verified_separately(store, extra, expected):
    decision = assess(*store, *page(store, banner=BANNER + ". " + extra), [SOURCE], AT)
    assert decision["status"] == "verified", decision
    fields = decision["fields"]
    assert fields["registrationDeadline"] == expected
    if expected:
        assert fields["evidence"]["registrationDeadline"] in extra
    if extra.count("Регистрация до") == 2:
        assert "deadlineConflict" in fields["evidence"]


def test_deadline_from_matching_json_description(store):
    data = page(store, description="<p>Registration closes on June 21, 2027.</p>")
    decision = assess(*store, *data, [SOURCE], AT)
    assert decision["fields"]["registrationDeadline"] == "2027-06-21"
    assert decision["fields"]["description"] == "Registration closes on June 21, 2027."


def test_registration_deadline_from_same_site_and_independent_fields(store):
    a, record = page(store, description="<p>Организаторы обсуждают развитие цифровой инфраструктуры и облачные сервисы.</p>")
    # Keep the real snapshot and attach links before running extraction again.
    from backend.service.documents import read_snapshot

    links = (
        '<base href="/forum/"><a href="register">Регистрация</a>'
        '<a href="/speaker-registration">Регистрация докладчиков</a>'
        '<a href="https://other.example/registration">Регистрация</a>'
    )
    db, seed = store
    html = read_snapshot(db, a["document"]["id"]) + links.encode()
    a["document"] = snapshot(db, a["url"], html, "html")
    a["document"]["observedAt"] = AT.isoformat()
    record["documentId"] = a["document"]["id"]
    record["facts"], _ = prepare(db, seed, a, 3400)
    seen = []

    def loader(db, source_url, url):
        seen.append(url)
        return url, "Test Forum 2027. Registration closes on June 21, 2027."

    result = assess(*store, a, record, [SOURCE], AT, registration_loader=loader)
    assert seen == ["https://example.org/forum/register"]
    assert result["fields"]["registrationDeadline"] == "2027-06-21"
    assert result["fields"]["evidence"]["registrationDeadlineSource"] == seen[0]
    assert all(value["status"] == "confirmed" for value in result["fieldChecks"].values())

    def blocked(*_):
        class Response:
            status = 403

            def getheader(self, _):
                return None

        from backend.app.collector import SourceHTTPError

        raise SourceHTTPError(Response())

    decision = assess(*store, a, record, [SOURCE], AT, registration_loader=blocked)
    checks = decision["fieldChecks"]
    assert checks["registrationDeadline"]["status"] == "unavailable"
    assert "403" in checks["registrationDeadline"]["reason"]
    assert checks["date"]["status"] == checks["city"]["status"] == checks["description"]["status"] == "confirmed"


def test_date_only_range_unlocks_last_attendee_tier_on_registration_page(store):
    a, record = page(store, banner="Test Forum 2027. Moscow, Russia from 23–25 June 2027.")
    from backend.service.documents import read_snapshot

    db, seed = store
    html = read_snapshot(db, a["document"]["id"]) + b'<a href="/register">Register</a>'
    a["document"] = snapshot(db, a["url"], html, "html")
    a["document"]["observedAt"] = AT.isoformat()
    record["documentId"] = a["document"]["id"]
    record["facts"], _ = prepare(db, seed, a, 3400)

    def loader(*_):
        return "https://example.org/register", (
            "Test Forum 2027. The registration deadline is 23:59 Central European Time on the respective date. "
            "Early Bird May 5–May 31, 2027 Standard Jun 1–Jun 18, 2027 Late Jun 19–Jun 25, 2027. "
            "The registration deadline is 11:59 PM MDT/MST on the respective date. "
            "Late Jun 19–Jun 25, 2027. Pass Types."
        )

    result = assess(*store, a, record, [SOURCE], AT, registration_loader=loader)
    checks = result["fieldChecks"]
    assert checks["date"]["value"] == {"start": "2027-06-23", "end": "2027-06-25"}
    assert checks["registrationDeadline"]["value"] == "2027-06-25"
    assert checks["registrationDeadline"]["source"] == "https://example.org/register"
    assert "23:59" not in checks["registrationDeadline"]["value"]


@pytest.mark.parametrize(
    "text,status",
    [
        ("Test Forum 2027. Early Bird May 5–May 31, 2027. Late Jun 19–Jun 25, 2027.", "missing"),
        ("Test Forum 2027. Speaker registration deadline: June 25, 2027.", "missing"),
        (
            "Test Forum 2027. The registration deadline is 23:59 Central European Time on the respective date. "
            "Late Jun 19–Jun 24, 2027. Late Jun 19–Jun 25, 2027.",
            "conflict",
        ),
    ],
)
def test_registration_tiers_require_policy_and_one_common_closing_date(store, text, status):
    from backend.service.conference_fields import AnnouncementPage, deadline_result

    db, seed = store
    page = AnnouncementPage()
    page.feed('<a href="/registration">Registration</a>')
    span = dict(status="confirmed", value={"start": "2027-06-23", "end": "2027-06-25"})
    assert deadline_result(
        db, seed, page, URL, [], span, (), "Europe/Moscow", lambda *_: (URL, text)
    )["status"] == status


@pytest.mark.parametrize(
    "label,start,end",
    [
        ("3rd & 4th of June, 2027", "2027-06-03", "2027-06-04"),
        ("21 и 22 июня 2027", "2027-06-21", "2027-06-22"),
        ("30 August to 3 September 2027", "2027-08-30", "2027-09-03"),
    ],
)
def test_visible_date_range_formats(store, label, start, end):
    a, record = page(store, banner=f"Test Forum 2027 {label}", startDate=start, endDate=end)
    result = assess(*store, a, record, [SOURCE], AT)
    assert result["status"] == "verified", result
    assert result["fieldChecks"]["date"]["value"] == {"start": start, "end": end}

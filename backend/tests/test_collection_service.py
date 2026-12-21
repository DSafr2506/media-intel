import json
from datetime import datetime, timezone
import pytest
from backend.service.cli import migrate
from backend.service.storage import Storage
from backend.service.config import Config
from backend.service.collection import Collector, Links
from backend.service.models import ModelGateway
from backend.app.catalog import Entry, verification
from backend.app.collector import SourceSpec
from backend.app.telegram import NotificationQueue


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    fixed = datetime(2026, 12, 10, tzinfo=timezone.utc)
    monkeypatch.setattr("backend.service.collection.current_time", lambda: fixed)
    monkeypatch.setattr("backend.app.catalog.current_time", lambda: fixed)
    storage = Storage("sqlite:///" + str(tmp_path / "catalog.db"))
    migrate(storage)
    yield storage
    storage.close()


def html(start="2026-12-20T10:00:00+03:00", status="EventScheduled"):
    event = {
        "@type": "Event",
        "@id": "official-event",
        "name": "AI Meetup",
        "startDate": start,
        "endDate": "2026-12-20T13:00:00+03:00",
        "eventStatus": "https://schema.org/" + status,
        "url": "https://example.org/event",
        "location": {
            "@type": "Place",
            "address": {"addressLocality": "Москва", "streetAddress": "Улица 1"},
        },
    }
    return '<script type="application/ld+json">' + json.dumps(event) + "</script>"


def test_automatic_discovery_and_verified_publication(catalog, monkeypatch):
    def fetch(url, *, guard):
        guard(url)
        if url.endswith("robots.txt"):
            return "User-agent: *\nAllow: /", url
        return (
            '<a href="/event">Event</a>'
            if url == "https://example.org/events"
            else html()
        ), url

    monkeypatch.setattr("backend.service.collection.fetch_page", fetch)
    collector = Collector(
        catalog, Config(catalog_year=2026), NotificationQueue(catalog)
    )
    result = collector.run({"url": "https://example.org/events", "official": True})
    assert result["count"] == 1
    entry = Entry.model_validate(catalog.rows("entries")[0])
    assert verification(entry)[0] == "verified"
    collector.run({"url": "https://example.org/events", "official": True})
    assert len(catalog.rows("entries")) == 1
    with catalog.connect() as conn:
        assert (
            conn.execute("SELECT COUNT(*) n FROM event_revisions").fetchone()["n"] == 1
        )
        assert (
            conn.execute("SELECT COUNT(*) n FROM source_documents").fetchone()["n"] == 2
        )


def test_event_change_and_notification_commit_together(catalog, monkeypatch):
    active = {"start": "2026-12-20T10:00:00+03:00"}
    monkeypatch.setattr(
        "backend.service.collection.fetch_page",
        lambda url, *, guard: (
            "User-agent: *\nAllow: /"
            if url.endswith("robots.txt")
            else html(**active),
            url,
        ),
    )
    queue = NotificationQueue(catalog, allowed=["42"])
    catalog.put(
        "subscribers",
        "42",
        {
            "chatId": "42",
            "active": True,
            "cities": ["moscow"],
            "services": ["local"],
            "topics": [],
        },
    )
    collector = Collector(catalog, Config(catalog_year=2026), queue)
    source = {"url": "https://example.org/event", "official": True, "discover": False}
    collector.run(source)
    before = catalog.rows("entries")[0]
    active.update(start="2026-12-20T11:00:00+03:00", status="EventRescheduled")

    def fail(db, conn, old, updated, version, at, **_):
        queued_states.append(verification(updated, at)[0])
        raise RuntimeError("outbox unavailable")

    queued_states = []
    monkeypatch.setattr("backend.service.updates.queue_event_change", fail)
    with pytest.raises(ValueError):
        collector.run(source)
    assert catalog.rows("entries")[0] == before
    assert queued_states == ["verified"]
    with catalog.connect() as conn:
        assert conn.execute("SELECT COUNT(*) n FROM outbox").fetchone()["n"] == 0


def test_untrusted_domain_and_tracking_links():
    parser = Links("https://example.org/events")
    parser.feed(
        '<a href="https://evil.example/x">x</a><a href="/event?id=3&utm_source=a">a</a><a href="/event?id=3&utm_source=b">b</a>'
    )
    assert parser.links == {"https://example.org/event?id=3"}


def test_model_candidates_never_self_verify_and_quotes_must_exist(monkeypatch):
    class Response:
        content = b"{}"
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "events": [
                                        {
                                            "title": "AI Meetup",
                                            "start": "2026-12-20T10:00:00+03:00",
                                            "end": "2026-12-20T12:00:00+03:00",
                                            "city": "moscow",
                                            "address": "Улица 1",
                                            "dateQuote": "15 января",
                                            "locationQuote": "Улица 1",
                                            "statusQuote": "Регистрация открыта",
                                            "status": "active",
                                        }
                                    ]
                                }
                            )
                        }
                    }
                ]
            }

    monkeypatch.setattr("httpx.Client.post", lambda *args, **kwargs: Response())
    gateway = ModelGateway(
        Config(
            model_enabled=True,
            model_provider="local",
            model_url="http://127.0.0.1:8080/v1",
            model_name="qwen3-4b",
        )
    )
    source = SourceSpec(url="https://example.org/event", official=True)
    now = datetime.now(timezone.utc)
    entries = gateway.extract(
        "<p>AI Meetup. 15 января. Улица 1. Регистрация открыта</p>", source, now
    )
    assert entries[0].status == "pending"
    assert verification(entries[0])[0] == "pending"
    assert gateway.extract("<p>Ничего не объявлено</p>", source, now) == []


def test_legacy_import_preserves_offsets_and_sent_queue(catalog, tmp_path):
    from backend.app.database import Database
    from backend.service.cli import import_legacy

    source = tmp_path / "legacy.db"
    old = Database(source)
    old.setting("telegram_offset", 123)
    old.put("subscribers", "42", {"chatId": "42", "active": True})
    with old.connect() as conn:
        conn.execute(
            "INSERT INTO outbox(id,chat_id,payload,status,message_id,created_at) VALUES(?,?,?,?,?,?)",
            ("weekly:old", "42", "{}", "sent", 99, "2026-12-09"),
        )
    report = import_legacy(catalog, source)
    assert report["outbox"] == 1
    assert catalog.get_setting("telegram_offset") == 123
    with catalog.connect() as conn:
        assert (
            conn.execute("SELECT status,message_id FROM outbox").fetchone()[
                "message_id"
            ]
            == 99
        )
    with pytest.raises(ValueError):
        import_legacy(catalog, source)


def test_structured_editions_keep_descriptions_and_distinct_year_ids():
    from backend.app.collector import extract

    def parsed(year):
        page = html(f"{year}-12-20T10:00:00+03:00")
        payload = json.loads(page.split(">", 1)[1].rsplit("<", 1)[0])
        payload["endDate"] = f"{year}-12-20T13:00:00+03:00"
        payload["description"] = "Практические доклады о машинном обучении."
        return extract(
            '<script type="application/ld+json">' + json.dumps(payload) + "</script>",
            SourceSpec(url="https://example.org/event", official=True),
            datetime.now(timezone.utc),
        )[0]

    first, second = parsed(2027), parsed(2028)
    assert first.id != second.id
    assert first.description == "Практические доклады о машинном обучении."


def test_deadline_changes_keep_local_event_identity(catalog, monkeypatch):
    source = {"url": "https://example.org/event", "official": True}
    collector = Collector(catalog, Config(catalog_year=2026), NotificationQueue(catalog))
    for day in (15, 17):
        def fetch(url, *, guard):
            if url.endswith("robots.txt"):
                return "User-agent: *\nAllow: /", url
            return html() + f"<p>AI Meetup. Регистрация до {day} декабря 2026</p>", url
        monkeypatch.setattr("backend.service.collection.fetch_page", fetch)
        collector.run(source)
        item, = catalog.rows("entries")
        assert item["registrationDeadline"] == f"2026-12-{day}"
    with catalog.connect() as conn:
        assert conn.execute("SELECT COUNT(*) n FROM event_revisions").fetchone()["n"] == 2

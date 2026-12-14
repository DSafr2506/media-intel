from datetime import timedelta
from threading import Event
from unittest.mock import Mock

from backend.app.registry import load_registry
from backend.service.agent import build_agent
from backend.service.collection import Collector
from backend.service.config import Config
from backend.service.discovery_jobs import job_key, queue_discovery
from backend.service.documents import read_snapshot
from backend.service.identity import Identity
from backend.service.planning import PlanInput, Planning
from backend.service.registry import discovery_inputs, seed_registry
from backend.service.schedule import collection_due
from backend.tests.test_discovery import network
from backend.tests.test_google_calendar import google, service_fixture  # noqa: F401
from backend.tests.test_verification import AT, SOURCE, URL, page, store  # noqa: F401


def trace(graph, trigger="catalog"):
    return [
        name
        for step in graph.stream({"trigger": trigger}, stream_mode="updates")
        for name in step
    ]


def source_page(db, seed, monkeypatch, **changes):
    announcement, _ = page((db, seed), **changes)
    html = read_snapshot(db, announcement["document"]["id"]).decode()
    db.put("sources", "source", dict(SOURCE, id="source", status="queued"))
    monkeypatch.setattr(
        "backend.service.collection.fetch_page",
        lambda url, **kw: (
            "User-agent: *\nAllow: /" if url.endswith("/robots.txt") else html,
            url,
        ),
    )
    calls = network(
        monkeypatch, {"forum": html, "robots.txt": "User-agent: *\nAllow: /"}
    )
    for module in (
        "verification",
        "planning",
        "updates",
        "discovery_jobs",
        "agent",
        "identity",
    ):
        monkeypatch.setattr("backend.service." + module + ".now", lambda: AT)
    monkeypatch.setattr("backend.app.catalog.current_time", lambda: AT)
    monkeypatch.setattr("backend.service.collection.current_time", lambda: AT)
    assert queue_discovery(db, 2027) == 1
    return calls


def test_catalog_to_primary_calendar(google, monkeypatch):  # noqa: F811
    _, db, uid, gateway, requests, remote = google
    config = gateway.config.model_copy(update={"catalog_year": 2027})
    registry = load_registry()
    raw = registry["editions"][0]
    raw.update(title="Test Forum 2027", website=URL, city="Москва", country="Россия")
    registry["editions"] = [raw]
    seed_registry(db, registry)
    seed = discovery_inputs(db, 2027)[0]
    calls = source_page(db, seed, monkeypatch)
    planning = Planning(db, Identity(db, config))
    gateway.planning = planning
    gateway.save(uid, dict(refresh="REFRESH", target="primary", mode="plan", events={}))
    planning.put(uid, seed.event_id, PlanInput(decision="going", note="PRIVATE"))
    graph = build_agent(db, config, Collector(db, config, Mock()), gateway, Event())
    assert trace(graph) == [
        "collect",
        "discover",
        "extract",
        "verify",
        "commit",
        "calendar",
    ]
    assert db.rows("sources")[0]["status"] == "ok"
    assert db.get_setting("verification:2027")["publication"]["changed"] == 1
    assert len(remote) == 1 and "PRIVATE" not in str(remote)
    external_id = next(iter(remote))
    assert remote[external_id]["start"] == {"date": "2027-06-23"}
    assert any("/calendars/primary/events" in r.url.path for r in requests)
    before = list(calls)

    def due():
        data = gateway.read(uid)
        data.pop("nextSync", None)
        gateway.save(uid, data)

    due()
    assert trace(graph) == ["collect", "discover", "verify", "calendar"]
    assert before == calls and list(remote) == [external_id]
    assert (
        len([r for r in requests if r.method == "POST" and "/events" in r.url.path])
        == 1
    )
    due()
    planning.put(uid, seed.event_id, PlanInput(decision="none", revision=1))
    assert trace(graph, "calendar") == ["calendar"]
    assert not remote and calls == before


def test_resume_after_extraction_and_hold_conflict(store, monkeypatch):  # noqa: F811
    db, seed = store
    calls = source_page(db, seed, monkeypatch, endDate="2027-06-26")
    stop = Event()
    calendar = Mock()
    config = Config()
    collector = Collector(db, config, Mock())
    from backend.service.agent import run_extraction

    def pause(*args):
        run_extraction(*args)
        stop.set()

    with monkeypatch.context() as m:
        m.setattr("backend.service.agent.run_extraction", pause)
        assert trace(build_agent(db, config, collector, calendar, stop)) == [
            "collect",
            "discover",
            "extract",
        ]
    assert not calendar.sync_due.called
    before = list(calls)
    lookup = Mock(return_value={"status": "missing", "reason": "robots_denied"})
    monkeypatch.setattr("backend.service.resolution.discover", lookup)
    graph = build_agent(db, config, collector, calendar, Event())
    assert trace(graph) == [
        "collect",
        "discover",
        "verify",
        "resolve",
        "commit",
        "calendar",
    ]
    assert before == calls and lookup.call_count == 1
    decision = db.get_setting("verification:2027")["decisions"][seed.event_id]
    assert decision["status"] == "disputed" and not decision.get("committed")
    assert db.rows("entries")[0]["status"] != "active"


def test_failed_source_isolated_and_calendar_not_reentered(store):  # noqa: F811
    db, _ = store
    for name in ("broken", "ok", "disabled"):
        db.put(
            "sources", name, dict(SOURCE, id=name, enabled=name != "disabled", count=4)
        )
    collector, calendar = Mock(), Mock()

    def fetch(record):
        if record["id"] == "broken":
            raise ValueError("unavailable")
        return {"count": 1}

    collector.run.side_effect = fetch
    stop = Event()
    graph = build_agent(db, Config(), collector, calendar, stop)
    nested = []
    calendar.sync_due.side_effect = lambda: nested.append(
        graph.invoke({"trigger": "calendar"})["calendar_status"]
    )
    result = graph.invoke({"trigger": "catalog"})
    assert result["sources"] == 2 and result["failed"] == 1
    assert nested == ["busy"]
    rows = {r["id"]: r for r in db.rows("sources")}
    assert rows["broken"]["count"] == 4 and rows["broken"]["status"] == "error"
    assert rows["ok"]["status"] == "ok"
    stop.set()
    assert trace(graph) == [] and trace(graph, "calendar") == []


def test_due_in_moscow_is_compared_as_an_instant():
    record = {"nextRun": "2026-12-14T03:00:00+03:00"}
    assert collection_due(record, AT)
    assert not collection_due(record, AT - timedelta(seconds=1))


def test_stale_card_is_not_created_or_deleted(google):  # noqa: F811
    client, db, uid, gateway, _, remote = google
    gateway.save(uid, dict(refresh="REFRESH", target="primary", mode="plan", events={}))
    client.put("/api/me/plans/real", json={"decision": "going", "revision": 0})
    graph = build_agent(db, gateway.config, Mock(), gateway, Event())
    entry = db.rows("entries")[0]
    stale = dict(entry, checkedAt="2020-01-01T00:00:00+00:00")
    for item, expected in [(stale, 0), (entry, 1), (stale, 1)]:
        db.put("entries", "real", item)
        data = gateway.read(uid)
        data.pop("nextSync", None)
        gateway.save(uid, data)
        assert trace(graph, "calendar") == ["calendar"]
        assert len(remote) == expected


def test_new_run_blocks_old_commit(store, monkeypatch):  # noqa: F811
    db, seed = store
    source_page(db, seed, monkeypatch)
    from backend.service.agent import run_verification

    def supersede(*args):
        run_verification(*args)
        assert queue_discovery(db, 2027) == 1

    monkeypatch.setattr("backend.service.agent.run_verification", supersede)
    config = Config()
    calendar = Mock()
    graph = build_agent(db, config, Collector(db, config, Mock()), calendar, Event())
    assert trace(graph) == ["collect", "discover", "extract", "verify"]
    assert db.get_setting(job_key(2027))["state"] == "queued"
    assert "publication" not in db.get_setting("verification:2027")
    assert not calendar.sync_due.called


def test_manual_request_through_worker(service_fixture, monkeypatch):  # noqa: F811
    import asyncio
    import signal

    import pytest

    from backend.service.google_calendar import GoogleCalendar
    from backend.service.worker import run_worker
    from backend.tests.test_collection_service import html

    client, db, _, _, config = service_fixture
    if not db.postgres:
        with pytest.raises(RuntimeError, match="requires PostgreSQL"):
            asyncio.run(run_worker(config))
        return
    db.put(
        "sources",
        "meetup",
        dict(id="meetup", url=URL, official=True, nextRun="2099-01-01T00:00:00+00:00"),
    )
    assert client.post("/api/me/collection").json()["queued"] == 1
    assert client.post("/api/me/collection").status_code == 429
    monkeypatch.setattr(
        "backend.service.collection.fetch_page",
        lambda url, **kw: (
            "User-agent: *\nAllow: /" if url.endswith("/robots.txt") else html(),
            url,
        ),
    )
    monkeypatch.setattr("backend.service.collection.current_time", lambda: AT)
    calendar = Event()
    monkeypatch.setattr(GoogleCalendar, "sync_due", lambda self: calendar.set())

    async def exercise():
        handlers = {}
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(loop, "add_signal_handler", handlers.__setitem__)
        task = asyncio.create_task(
            run_worker(config.model_copy(update={"catalog_year": 2026}))
        )
        try:
            assert await asyncio.to_thread(calendar.wait, 10)
            assert db.rows("sources")[0]["status"] == "ok"
            assert db.rows("sources")[0]["count"] == 1
            assert client.get("/api/health/ready").json()["worker"]
            with pytest.raises(RuntimeError, match="already running"):
                await run_worker(config)
        finally:
            if signal.SIGTERM in handlers:
                handlers[signal.SIGTERM]()
            await asyncio.wait_for(task, 10)

    asyncio.run(exercise())

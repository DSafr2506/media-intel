import threading
import pytest
import httpx
from backend.service.cli import migrate
from backend.service.config import Config
from backend.service.discovery import clean_url, discover, search
from backend.service.discovery_jobs import run_due, queue_discovery, results, job_key
from backend.service.registry import DiscoveryInput, seed_registry, load_registry
from backend.service.storage import Storage

ROOT = "https://example.org/"


@pytest.fixture
def db(tmp_path):
    store = Storage("sqlite:///" + str(tmp_path / "discovery.db"))
    migrate(store)
    yield store
    store.close()


@pytest.fixture
def seed():
    return DiscoveryInput(
        series_id="s",
        edition_id="e",
        event_id="a",
        year=2027,
        title="Test Forum 2027",
        website=ROOT + "old",
    )


def network(monkeypatch, pages):
    calls = []

    def fetch(url, *, guard):
        guard(url)
        calls.append(url)
        payload = pages.get(url.removeprefix(ROOT))
        if payload is None:
            raise ValueError("HTTP 404")
        if isinstance(payload, tuple):
            guard(payload[1])
            return payload[0].encode(), payload[1]
        return payload if isinstance(payload, bytes) else payload.encode(), url

    monkeypatch.setattr("backend.service.discovery.fetch_bytes", fetch)
    return calls


def test_nested_sitemap_robots_and_alias(monkeypatch, seed):
    calls = network(
        monkeypatch,
        {
            "robots.txt": "User-agent: *\nDisallow: /hidden\nSitemap: https://example.org/map.xml",
            "map.xml": "<sitemapindex><sitemap><loc>/sub.xml</loc></sitemap></sitemapindex>",
            "sub.xml": """<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
          <url><loc>/test-forum-2026</loc></url><url><loc>/test-forum-2027?utm_source=a</loc></url></urlset>""",
            "old": ("<h1>Test Forum 2027</h1>", ROOT + "hidden"),
            "test-forum-2027": "<h1>Test Forum 2027</h1>",
        },
    )
    result = discover(seed, None, Config())
    assert result["url"] == ROOT + "test-forum-2027"
    assert result["errors"]["robots_denied"] == 1
    assert not any("2026" in url for url in calls)


@pytest.mark.parametrize(
    "feed",
    [
        "<rss><channel><item><title>Test Forum 2027</title><link>/a</link></item></channel></rss>",
        '<feed><entry><title>Test Forum 2027</title><link href="/a"/></entry></feed>',
    ],
)
def test_feeds_and_json_ld(monkeypatch, seed, feed):
    network(
        monkeypatch,
        {
            "": '<link rel="alternate" type="application/rss+xml" href="/news"/>',
            "news": feed,
            "a": '<script type="application/ld+json">{"@type":"Event","name":"Test Forum","startDate":"2027-01-03"}</script>',
        },
    )
    assert discover(seed, None, Config())["reason"] == "json_ld"


def test_reject_cross_domain_and_unrelated_year(monkeypatch, seed):
    calls = network(
        monkeypatch,
        {
            "old": ("Test Forum 2027", "https://other.example/new"),
            "": 'Test Forum 2026 © 2027<a href="https://other.example/events">2027</a><a href="/events">2027</a>',
            "events": 'Different Forum 2027<script>Test Forum 2027</script><a href="/events#top">events</a>',
        },
    )
    result = discover(seed, None, Config())
    assert result["status"] == "missing" and result["errors"]["domain_review"] == 1
    assert calls.count(ROOT + "events") == 1 and all(
        url.startswith(ROOT) for url in calls
    )


def test_quota_and_external_domains(monkeypatch, seed, db):
    requests = []

    def provider(url, **kwargs):
        requests.append(kwargs)
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={
                "web": {
                    "results": [
                        {"url": "https://another.org/new"},
                        {"url": ROOT + "new"},
                    ]
                }
            },
        )

    monkeypatch.setattr("backend.service.discovery.httpx.get", provider)
    config = Config(brave_search_key="fake", search_monthly_limit=1)
    assert search(db, Config(), seed) == ("disabled", [])
    calls = network(monkeypatch, {"new": "Test Forum 2027"})
    result = discover(seed, db, config)
    assert result["url"] == ROOT + "new" and result["reviewDomains"] == ["another.org"]
    assert all(url.startswith(ROOT) for url in calls)
    assert search(db, config, seed) == ("limit", [])
    assert len(requests) == 1 and "2027" in requests[0]["params"]["q"]


def test_budget_and_bad_addresses(monkeypatch, seed):
    assert clean_url(ROOT, "https://user@example.org/") is None
    assert clean_url(ROOT, "https://example.org:443x/") is None
    calls = network(
        monkeypatch,
        {"old": "".join(f'<a href="/events/{i}">Event</a>' for i in range(50))},
    )
    result = discover(seed, None, Config())
    assert result["reason"] == "page_limit" and result["attempted"] == 12
    assert len(calls) == 13


def test_schedule_resume_and_no_publication(monkeypatch, db):
    source = load_registry()
    source["editions"] = source["editions"][:2]
    seed_registry(db, source)
    before = db.rows("entries")
    config = Config()
    stop = threading.Event()
    calls = []

    def lookup(seed, *args):
        calls.append(seed.edition_id)
        stop.set()
        return {"status": "candidate", "url": seed.website, "reason": "title_year"}

    monkeypatch.setattr("backend.service.discovery_jobs.discover", lookup)
    run_due(db, config, stop)
    assert not calls
    assert queue_discovery(db, 2027) == 2
    run_due(db, config, stop)
    assert queue_discovery(db, 2027) == 0
    assert len(results(db, 2027)) == 1
    stop.clear()
    run_due(db, config, stop)
    assert db.get_setting(job_key(2027))["state"] == "done"
    assert len(set(calls)) == len(calls) == 2
    assert db.rows("entries") == before
    stop.clear()
    run_due(db, config, stop)
    assert len(calls) == 2


def make_pdf(text=None, encrypted=False):
    from io import BytesIO
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, DecodedStreamObject, DictionaryObject

    writer = PdfWriter()
    page = writer.add_blank_page(350, 350)
    if text:
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page["/Resources"][NameObject("/Font")] = DictionaryObject(
            {NameObject("/F1"): font}
        )
        content = DecodedStreamObject()
        content.set_data(f"BT /F1 14 Tf 40 270 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = content
    if encrypted:
        writer.encrypt("protected")
    stream = BytesIO()
    writer.write(stream)
    return stream.getvalue()


def test_pdf_and_snapshot_history(monkeypatch, seed, db):
    from backend.service.documents import read_snapshot

    pdf = make_pdf("Test Forum 2027")
    pages = {"old": '<a href="/schedule.pdf">Program</a>', "schedule.pdf": pdf}
    network(monkeypatch, pages)
    first = discover(seed, db, Config())
    doc = first["document"]
    assert doc["kind"] == "pdf"
    assert read_snapshot(db, doc["id"]) == pdf
    assert b"Test Forum 2027" in read_snapshot(db, doc["textId"])
    db.setting("announcement:2027:e", first)
    assert discover(seed, db, Config())["document"]["changed"] is False
    pages["schedule.pdf"] = make_pdf("Test Forum 2027 March")
    latest = discover(seed, db, Config())["document"]
    assert latest["changed"] and latest["previousId"] == doc["id"]
    assert read_snapshot(db, doc["id"]) == pdf
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM source_documents").fetchone()[0] == 5


@pytest.mark.parametrize("kind", ["pdf_invalid", "pdf_encrypted", "pdf_no_text"])
def test_unreadable_pdf(monkeypatch, seed, db, kind):
    pdf = (
        b"%PDF-1.6\ninvalid"
        if kind == "pdf_invalid"
        else make_pdf(encrypted=kind == "pdf_encrypted")
    )
    network(monkeypatch, {"old": pdf})
    result = discover(seed, db, Config())
    assert result["status"] == "missing" and result["reason"] == kind


def test_render_on_demand(monkeypatch, seed, db):
    from backend.service.documents import read_snapshot

    rendered = "<h1>Test Forum 2027</h1>"
    pages = {"old": '<div id="root"></div><script src="/main.js"></script>'}
    network(monkeypatch, pages)
    monkeypatch.setattr("backend.service.discovery.render_html", lambda *args: rendered)
    result = discover(seed, db, Config())
    assert result["renders"] == 1
    assert read_snapshot(db, result["document"]["renderedId"]) == rendered.encode()
    pages["old"] = rendered + pages["old"]
    assert discover(seed, db, Config())["renders"] == 0


def test_expanded_budget(monkeypatch, seed, db):
    pages = {
        "old": "".join(f'<a href="/events/{i:02}">Event</a>' for i in range(25)),
        "events/15": "Test Forum 2027",
    }
    network(monkeypatch, pages)
    first = discover(seed, db, Config())
    assert first["reason"] == "page_limit"
    db.setting("announcement:2027:e", first)
    second = discover(seed, db, Config())
    assert second["status"] == "candidate" and 12 < second["attempted"] <= 24


@pytest.mark.parametrize(
    "status,delay,retry",
    [
        (503, "2", True),
        (429, "90", False),
        (403, None, False),
        (404, None, False),
        (502, None, True),
    ],
)
def test_retry_policy(monkeypatch, status, delay, retry):
    from backend.app import collector
    from types import SimpleNamespace
    from unittest.mock import Mock

    response = SimpleNamespace(status=status, getheader=lambda name: delay)
    download = Mock(side_effect=[collector.SourceHTTPError(response), (b"ok", ROOT)])
    monkeypatch.setattr(collector, "_download", download)
    sleep = Mock()
    monkeypatch.setattr(collector.time, "sleep", sleep)
    if retry:
        assert collector.fetch_bytes(ROOT) == (b"ok", ROOT)
        sleep.assert_called_once_with(int(delay or 1))
    else:
        with pytest.raises(collector.SourceHTTPError):
            collector.fetch_bytes(ROOT)
        sleep.assert_not_called()
    assert download.call_count == 1 + int(retry)


def test_snapshot_integrity_and_expiration(db):
    from backend.service.documents import read_snapshot, snapshot, DocumentError

    doc = snapshot(db, ROOT, b"test", "html")
    with db.connect() as conn:
        conn.execute(
            "UPDATE source_documents SET content_hash='invalid' WHERE id=?",
            (doc["id"],),
        )
    with pytest.raises(DocumentError, match="snapshot_invalid"):
        read_snapshot(db, doc["id"])
    with pytest.raises(DocumentError, match="snapshot_missing"):
        read_snapshot(db, "expired")


def test_failed_browser_keeps_static_links(monkeypatch, seed, db):
    from backend.service.documents import DocumentError

    def fail(*args):
        raise DocumentError("render_failed")

    monkeypatch.setattr("backend.service.discovery.render_html", fail)
    network(
        monkeypatch,
        {
            "old": '<script src="/app.js"></script><a href="/events">Events</a>',
            "events": "Test Forum 2027",
        },
    )
    result = discover(seed, db, Config())
    assert result["errors"]["render_failed"] == 1
    assert result["url"] == ROOT + "events"


def test_recovery_keeps_last_successful_snapshot(monkeypatch, db):
    source = load_registry()
    source["editions"] = source["editions"][:1]
    seed_registry(db, source)
    doc = {"id": "original", "observedAt": "2026-12-14"}
    replies = iter(
        [
            {"status": "candidate", "document": doc, "reason": "title_year"},
            {"status": "missing", "reason": "timeout"},
            {"status": "missing", "reason": "robots_denied"},
        ]
    )
    monkeypatch.setattr(
        "backend.service.discovery_jobs.discover", lambda *args: next(replies)
    )
    for _ in range(3):
        assert queue_discovery(db, 2027) == 1
        run_due(db, Config(), threading.Event())
    (result,) = results(db, 2027).values()
    assert result["lastDocument"] == doc
    assert "document" not in result and result["status"] == "missing"


def test_other_page_rejects_mirrors_redirects_and_robots(db, seed, monkeypatch):
    from backend.service.documents import snapshot

    html = """Test Forum 2027 <a href="/old?ref=2">Test Forum 2027</a>
    <a href="/venue">Venue</a><a href="/blocked">Test Forum 2027</a>
    <a href="https://another.example/other">Test Forum 2027</a>"""
    primary = dict(
        url=seed.website, document=snapshot(db, seed.website, html.encode(), "html")
    )
    calls = network(
        monkeypatch,
        {
            "robots.txt": "User-agent: *\nDisallow: /blocked",
            "alias": ("Test Forum 2027", seed.website),
            "copy": html,
            "venue": "<h1>Test Forum 2027</h1>Venue update",
        },
    )
    monkeypatch.setattr(
        "backend.service.discovery.search", lambda *_: pytest.fail("unexpected search")
    )
    result = discover(
        seed, db, Config(), primary=primary, preferred=[ROOT + "alias", ROOT + "copy"]
    )
    assert result["url"] == ROOT + "venue"
    assert result["errors"] == {"robots_denied": 1, "duplicate_page": 2}
    assert all(url.startswith(ROOT) and "/old" not in url for url in calls)


def test_listing_does_not_hide_edition_and_archive(monkeypatch, seed):
    calls = network(
        monkeypatch,
        {
            "old": 'Test Forum 2027 Archive 2026 <a href="/forum/2027">Test Forum 2027</a>',
            "forum/2027": '<script type="application/ld+json">{"@type":"Event","name":"Test Forum","startDate":"2027-05-01"}</script>',
        },
    )
    result = discover(seed, None, Config())
    assert result["reason"] == "json_ld" and result["url"] == ROOT + "forum/2027"
    assert len(calls) <= 5


def test_keep_lead_when_detail_blocked_and_record_redirect(monkeypatch, seed):
    network(
        monkeypatch,
        {
            "old": 'Test Forum 2027 <a href="/forum/2027">Test Forum 2027</a>',
            "forum/2027": ("Test Forum 2027", "https://unapproved.org/2027"),
        },
    )
    result = discover(seed, None, Config())
    assert result["url"] == seed.website
    assert result["reviewDomains"] == ["unapproved.org"]


def test_continue_expanded_crawl_with_fresh_robots(monkeypatch, db, seed):
    pages = {
        "old": "".join(f'<a href="/events/{i:02}">Event</a>' for i in range(70)),
        "events/30": "Test Forum 2027",
    }
    calls = network(monkeypatch, pages)
    for _ in range(2):
        result = discover(seed, db, Config())
        assert result["reason"] == "page_limit"
        db.setting("announcement:2027:e", result)
    assert result["frontier"] and "frontier" not in results(db, 2027)["e"]
    pages["robots.txt"] = "User-agent: *\nDisallow: /events/24"
    calls.clear()
    result = discover(seed, db, Config())
    assert result["url"] == ROOT + "events/30"
    assert result["attempted"] <= 24 and ROOT + "events/24" not in calls


def test_long_crawl_finds_deep_announcement_without_paid_search(monkeypatch, db, seed):
    pages = {
        "old": "".join(f'<a href="/events/{i:02}">Event</a>' for i in range(90)),
        "events/37": "Test Forum 2027",
    }
    network(monkeypatch, pages)
    db.setting("announcement:2027:e", {"reason": "page_limit", "budget": 24})
    limited = discover(seed, db, Config(discovery_page_limit=30))
    assert limited["budget"] == 30 and limited["reason"] == "page_limit"
    deep = discover(seed, db, Config())
    assert deep["budget"] == 48 and 24 < deep["attempted"] <= 48
    assert deep["depthLimit"] == 5 and deep["url"] == ROOT + "events/37"
    assert deep["search"] == "unused"

    pages.pop("events/37")
    pages["events/72"] = "Test Forum 2027"
    network(monkeypatch, pages)
    db.setting("announcement:2027:e", {"reason": "page_limit", "budget": 48})
    extended = discover(seed, db, Config())
    assert extended["budget"] == 96 and 48 < extended["attempted"] <= 96
    assert extended["url"] == ROOT + "events/72"


def test_revisit_does_not_increase_budget_when_links_exhausted(monkeypatch, db, seed):
    network(
        monkeypatch,
        {"old": '<a href="/attend">Attend</a>', "attend": "Test Forum 2027"},
    )
    first = discover(seed, db, Config())
    assert first["reason"] == "no_matching_edition"
    db.setting("announcement:2027:e", first)
    second = discover(seed, db, Config())
    assert second["url"] == ROOT + "attend" and second["budget"] == 12

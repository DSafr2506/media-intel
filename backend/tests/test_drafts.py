import json
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from backend.service.briefs import Brief, grounded, public_brief
from backend.service.cli import migrate
from backend.service.config import Config
from backend.service.drafts import (
    DigestWorker,
    draft_view,
    generate_briefs,
    generate_draft,
)
from backend.service.overview import OverviewPreferences, build_overview
from backend.service.storage import Storage
from backend.tests.test_overview import AT, entry

TEXT = "Доклады о машинном обучении."
ANSWER = dict(
    id="1", summary="Обсудят машинное обучение.", quote=TEXT, angle="practice"
)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    db = Storage("sqlite:///" + str(tmp_path / "briefs.db"))
    migrate(db)
    config = Config(
        model_enabled=True,
        model_provider="local",
        model_url="http://127.0.0.1:8080/v1",
        model_name="test",
    )
    monkeypatch.setattr("backend.service.drafts.now", lambda: AT)
    monkeypatch.setattr("backend.service.briefs.now", lambda: AT)
    monkeypatch.setattr("backend.app.catalog.current_time", lambda: AT)
    entries = [entry(description=TEXT)]
    worker = DigestWorker(
        db, config, SimpleNamespace(planning=SimpleNamespace(entries=lambda: entries))
    )
    yield db, config, entries, worker
    db.close()


def provider(monkeypatch, answers):
    calls = []

    def respond(self, url, **kwargs):
        calls.append(kwargs["json"])
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "model": "actual-provider",
                "choices": [{"message": {"content": json.dumps({"events": answers})}}],
            },
        )

    monkeypatch.setattr(httpx.Client, "post", respond)
    return calls


def test_ai_briefs_preserve_dates_links_and_use_only_public_data(monkeypatch, setup):
    db, config, entries, worker = setup
    calls = provider(monkeypatch, [ANSWER])
    entries[0].description += " hello@example.org https://example.org/private-note"
    worker.run()
    overview = build_overview(entries, OverviewPreferences(), AT)
    overview["events"][0]["note"] = "private-note"
    result = generate_draft(config, overview, db)
    assert len(calls) == 1
    facts = json.loads(calls[0]["messages"][1]["content"])
    assert facts == [
        dict(id="1", title="Проверенный ивент", description=TEXT, topics=[])
    ]
    assert calls[0]["response_format"]["json_schema"]["schema"]["$defs"]["Brief"][
        "properties"
    ]["id"]["enum"] == ["1"]
    text = " ".join(result["parts"])
    assert "private-note" not in text and "hello@" not in text
    assert ANSWER["summary"] in text and "команде" in text
    assert "https://example.org/event" in text and "10.12.2026" in text
    assert result["reviewRequired"]
    assert (
        public_brief(db, config, entries[0])["aiDescriptionModel"] == "actual-provider"
    )


def test_disabled_ai_has_explicit_error():
    with pytest.raises(HTTPException) as exc:
        generate_draft(Config(), {})
    assert exc.value.status_code == 503


@pytest.mark.parametrize(
    "answers",
    [[dict(ANSWER, id="unknown")], [ANSWER, ANSWER], [], [dict(ANSWER, extra="bad")]],
)
def test_invalid_response(monkeypatch, setup, answers):
    db, config, entries, worker = setup
    calls = provider(monkeypatch, answers)
    with pytest.raises(ValueError):
        generate_briefs(config, entries, db)
    worker.run()
    worker.run()
    assert len(calls) == 2
    assert not public_brief(db, config, entries[0])


@pytest.mark.parametrize(
    "changes",
    [
        dict(summary="Обсудят робототехнику."),
        dict(summary="Обсудят машинное обучение 20 мая."),
        dict(summary="Обсудят машинное обучение. https://evil.example"),
        dict(quote="Программа выставки"),
        dict(summary="Обсудят машинное обучение бесплатно."),
        dict(angle="none"),
    ],
)
def test_unsubstantiated_data_rejected(changes):
    assert not grounded(Brief(**{**ANSWER, **changes}), TEXT)


def test_negation():
    assert not grounded(Brief(**ANSWER), "Не " + TEXT)


def test_background_digests_are_cached_and_rebuilt_on_changes(monkeypatch, setup):
    db, config, entries, worker = setup
    calls = provider(monkeypatch, [ANSWER])
    worker.run()
    worker.run()
    for _ in range(10):
        data = draft_view(
            config, build_overview(entries, OverviewPreferences(), AT), db
        )
        assert (
            data["aiWeek"]["summaryCount"] == 1 and data["aiDraft"]["summaryCount"] == 1
        )
    assert len(calls) == 1
    e = entries[0]
    e.address = "Новое место"
    updated = generate_draft(
        config, build_overview(entries, OverviewPreferences(), AT), db
    )
    assert "Новое место" in " ".join(updated["parts"])
    worker.run()
    assert len(calls) == 1
    e.description += " Новая программа."
    assert not public_brief(db, config, e)
    worker.run()
    assert len(calls) == 2
    worker.config = config.model_copy(update={"model_url": "http://127.0.0.1:8081/v1"})
    worker.run()
    assert len(calls) == 3
    assert not public_brief(db, config, e)


def test_verified_cards_outside_window_and_cancelled(monkeypatch, setup):
    db, config, entries, worker = setup
    calls = provider(monkeypatch, [ANSWER, dict(ANSWER, id="2")])
    entries.extend(
        [
            entry("far", days=90, description=TEXT),
            entry("held", description=TEXT).model_copy(update={"status": "disputed"}),
            entry("none"),
            entry("demo", description=TEXT).model_copy(update={"isDemo": True}),
        ]
    )
    worker.run()
    assert len(json.loads(calls[0]["messages"][1]["content"])) == 2
    assert public_brief(db, config, entries[1])["aiQuote"] == TEXT
    assert not public_brief(db, config, entries[2])
    entries[0].status = "cancelled"
    assert not public_brief(db, config, entries[0])
    data = draft_view(config, build_overview(entries, OverviewPreferences(), AT), db)
    assert not data["aiWeek"]["briefs"]
    assert ANSWER["summary"] not in str(data["aiDraft"])


def test_seven_days_and_longer_selection(setup):
    db, config, entries, worker = setup
    entries.extend(
        [entry("day7", days=6), entry("day8", days=7), entry("day15", days=14)]
    )
    data = draft_view(config, build_overview(entries, OverviewPreferences(), AT), db)
    assert data["aiWeek"]["count"] == 2
    assert data["aiDraft"]["count"] == 3
    assert data["aiWeek"]["end"] == "2026-12-15"


def test_combined_draft_has_one_greeting_and_continuous_numbering():
    from backend.service.drafts import compose_draft

    events = [
        entry(str(i))
        .model_copy(update={"description": "Доклады о машинном обучении."})
        .model_dump()
        for i in range(4)
    ]
    overview = {
        "conferences": events,
        "events": [],
        "eventStart": "2027-01-01",
        "asOf": AT.isoformat(),
        "year": 2027,
    }
    result = compose_draft(
        Config(), overview, {e["id"]: "Краткая справка." for e in events}
    )
    text = "\n".join(result["parts"])
    assert text.count("Коллеги, добрый день!") == 1
    assert "Мероприятий в подборке: 4" in text
    assert "3. Проверенный ивент" in text and "4. Проверенный ивент" in text


def test_correlative_conjunction_preserves_both_topics():
    text = "Расскажут не только об успехах, но и о неудачах."
    item = Brief(
        id="1", summary="Расскажут об успехах и неудачах.", quote=text, angle="risks"
    )
    assert grounded(item, text)
    assert not grounded(
        item.model_copy(update={"quote": "Не расскажут об успехах и неудачах."}),
        "Не расскажут об успехах и неудачах.",
    )


def test_one_bad_summary_does_not_pollute_other_cards(monkeypatch, setup):
    db, config, entries, worker = setup
    entries.append(entry("other", days=3, description="Доклады о логистике."))
    calls = provider(monkeypatch, [ANSWER, dict(ANSWER, id="2")])
    worker.run()
    worker.run()
    assert len(calls) == 1
    assert public_brief(db, config, entries[0])["aiDescription"] == ANSWER["summary"]
    assert not public_brief(db, config, entries[1])


def test_snapshot_description_is_specific_to_edition(setup):
    from backend.service.briefs import description
    from backend.service.documents import snapshot

    db, config, entries, worker = setup
    e = entries[0]
    node = {
        "@type": "Event",
        "name": e.title,
        "startDate": e.start,
        "description": "<b>Доклады о логистике.</b>",
    }
    body = (
        '<script type="application/ld+json">'
        + json.dumps(
            [
                dict(node, name="Другое событие", description="Неверно"),
                dict(node, startDate="2025-01-01", description="Архив"),
                node,
            ]
        )
        + "</script>"
    )
    doc = snapshot(db, e.sourceUrl, body.encode(), "html")
    e.evidence.update(
        documentId=doc["id"],
        documentHash=doc["contentHash"],
        date=e.start + " — " + e.end,
    )
    assert description(db, e) == "Доклады о логистике."
    e.evidence["documentHash"] = "incorrect"
    with pytest.raises(ValueError):
        description(db, e)


def test_rejected_card_retried_alone_once(monkeypatch, setup):
    from backend.service.briefs import brief_notice

    db, config, entries, worker = setup
    entries.extend([entry("bad", days=2, description=TEXT), entry("empty")])
    calls = provider(
        monkeypatch, [ANSWER, dict(ANSWER, id="2", summary="Посторонняя тема.")]
    )
    worker.run()
    worker.run()
    assert len(calls) == 1
    assert brief_notice(db, config, entries[1])["aiStatus"] == "retry"
    assert brief_notice(db, config, entries[2])["aiStatus"] == "no_source"
    monkeypatch.setattr("backend.service.drafts.now", lambda: AT + timedelta(hours=2))
    worker.run()
    worker.run()
    assert len(calls) == 2
    assert len(json.loads(calls[-1]["messages"][1]["content"])) == 1
    assert brief_notice(db, config, entries[1])["aiStatus"] == "rejected"
    assert public_brief(db, config, entries[0])["aiDescription"] == ANSWER["summary"]


def test_provider_cooldown_and_recovery(monkeypatch, setup):
    from backend.service.briefs import brief_notice

    db, config, entries, worker = setup
    failures = []

    def down(*args, **kwargs):
        failures.append(1)
        return httpx.Response(429)

    monkeypatch.setattr(httpx.Client, "post", down)
    worker.run()
    worker.run()
    assert failures == [1]
    assert brief_notice(db, config, entries[0])["aiStatus"] == "retry"
    monkeypatch.setattr("backend.service.drafts.now", lambda: AT + timedelta(hours=7))
    calls = provider(monkeypatch, [ANSWER])
    worker.run()
    assert len(calls) == 1 and public_brief(db, config, entries[0])["aiDescription"]


def test_local_demo_does_not_advertise_loopback(setup):
    from backend.service.briefs import readable_summary

    db, config, entries, _ = setup
    data = build_overview(entries, OverviewPreferences(), AT)
    assert "127.0.0.1" not in str(generate_draft(config, data, db)["parts"])
    hosted = config.model_copy(update={"public_url": "https://events.example.org"})
    assert hosted.public_url in str(generate_draft(hosted, data, db)["parts"])
    assert (
        readable_summary("Обсудят cloud native computing и AI infrastructure.")
        == "Обсудят облачные вычисления и инфраструктуру для ИИ."
    )


def test_long_brief_matches_each_sentence():
    text = "Обсудят применение машинного обучения в медицине. Разберут практику анализа данных."
    item = Brief(**{**ANSWER, "quote": text, "summary": text})
    assert grounded(item, text)
    assert not grounded(item.model_copy(update={"summary": text + " Обсудят маркетинг."}), text)
    assert not grounded(item.model_copy(update={"summary": text + " " + text}), text)


def test_refresh_preserves_valid_brief_on_rejection(monkeypatch, setup):
    from backend.service.briefs import fingerprint, refresh_request, PROMPT
    db, config, entries, worker = setup
    calls = provider(monkeypatch, [ANSWER])
    worker.run()
    e = entries[0]
    key = "ai-summary:" + e.id
    db.setting(key, {**db.get_setting(key), "fingerprint": fingerprint(config, e, PROMPT)})
    worker.run()
    assert len(calls) == 1
    job = dict(status="pending", fingerprint=fingerprint(config, e))
    db.setting("brief-refresh:" + e.id, job)
    calls = provider(monkeypatch, [dict(ANSWER, summary="Обсудят рекламу.")])
    worker.run()
    worker.run()
    assert len(calls) == 1
    assert refresh_request(db, config, e)["status"] == "failed"
    assert public_brief(db, config, e)["aiDescription"] == ANSWER["summary"]
    db.setting("brief-refresh:" + e.id, job)
    provider(monkeypatch, [dict(ANSWER, summary=TEXT)])
    worker.run()
    assert refresh_request(db, config, e)["status"] == "ready"
    assert public_brief(db, config, e)["aiDescription"] == TEXT

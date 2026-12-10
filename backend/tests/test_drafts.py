import json
import httpx
import pytest
from fastapi import HTTPException
from backend.service.config import Config
from backend.service.drafts import generate_draft
from backend.service.overview import build_overview, OverviewPreferences
from backend.tests.test_overview import entry, AT


def test_ai_briefs_preserve_dates_links_and_use_only_public_data(monkeypatch):
    overview = build_overview(
        [entry().model_copy(update={"description": "Доклады о машинном обучении."})],
        OverviewPreferences(),
        AT,
    )

    def respond(self, url, **kwargs):
        facts = json.loads(kwargs["json"]["messages"][1]["content"])
        assert set(facts[0]) == {"id", "title", "topics", "description"}
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "events": [
                                        {
                                            "id": "event",
                                            "summary": "Обсудят машинное обучение.",
                                        }
                                    ]
                                }
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.Client, "post", respond)
    result = generate_draft(Config(model_enabled=True), overview)
    text = "\n".join(result["parts"])
    assert "Обсудят машинное обучение." in text
    assert "https://example.org/event" in text and "10.12.2026" in text
    assert result["reviewRequired"]


def test_disabled_ai_has_explicit_error():
    with pytest.raises(HTTPException) as exc:
        generate_draft(Config(), {})
    assert exc.value.status_code == 503


def test_unknown_model_event_is_rejected(monkeypatch):
    overview = build_overview([entry()], OverviewPreferences(), AT)
    monkeypatch.setattr(
        httpx.Client,
        "post",
        lambda self, url, **kwargs: httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"events":[{"id":"unknown","summary":"Invented"}]}'
                        }
                    }
                ]
            },
        ),
    )
    with pytest.raises(HTTPException) as exc:
        generate_draft(Config(model_enabled=True), overview)
    assert exc.value.status_code == 502


def test_background_digests_are_cached_and_rebuilt_on_changes(tmp_path, monkeypatch):
    from backend.service.storage import Storage
    from backend.service.cli import migrate
    from backend.service.identity import Identity
    from backend.service.drafts import DigestWorker
    from backend.app.catalog import current_time

    db = Storage("sqlite:///" + str(tmp_path / "drafts.db"))
    migrate(db)
    config = Config(model_enabled=True)
    uid = Identity(db, config).create_admin(
        "draft@example.org", "long-test-password-2026", "Test"
    )
    at = current_time()
    e = entry().model_dump()
    e.update(start=at.isoformat(), end=at.isoformat())
    selection = {
        "conferences": [],
        "events": [e],
        "eventStart": at.date().isoformat(),
        "asOf": at.isoformat(),
    }

    class Overview:
        def preview(self, user):
            return selection

    calls = []

    def generate(config, overview):
        calls.append(overview)
        return {
            "parts": ["ИИ-обзор"],
            "model": "test",
            "asOf": at.isoformat(),
            "reviewRequired": True,
        }

    monkeypatch.setattr("backend.service.drafts.generate_draft", generate)
    worker = DigestWorker(db, config, Overview())
    worker.run()
    assert len(calls) == 2
    assert db.get_setting("ai-digest:" + uid + ":week")["status"] == "ready"
    worker.run()
    assert len(calls) == 2
    e["description"] = "Обновлённая программа"
    worker.run()
    assert len(calls) == 4
    db.close()

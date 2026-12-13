import json
from datetime import timedelta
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
        assert facts[0]["id"] == "1"
        assert kwargs["json"]["response_format"]["json_schema"]["schema"]["$defs"][
            "Brief"
        ]["properties"]["id"]["enum"] == ["1"]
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
                                            "id": "1",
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
    result = generate_draft(
        Config(
            model_enabled=True,
            model_provider="local",
            model_url="http://127.0.0.1:8080/v1",
            model_name="qwen3-4b",
        ),
        overview,
    )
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
        generate_draft(
            Config(
                model_enabled=True,
                model_provider="local",
                model_url="http://127.0.0.1:8080/v1",
                model_name="qwen3-4b",
            ),
            overview,
        )
    assert exc.value.status_code == 502


def test_background_digests_are_cached_and_rebuilt_on_changes(tmp_path, monkeypatch):
    from backend.service.storage import Storage
    from backend.service.cli import migrate
    from backend.service.identity import Identity
    from backend.service.drafts import DigestWorker
    from backend.app.catalog import current_time

    db = Storage("sqlite:///" + str(tmp_path / "drafts.db"))
    migrate(db)
    config = Config(
        model_enabled=True,
        model_provider="local",
        model_url="http://127.0.0.1:8080/v1",
        model_name="qwen3-4b",
    )
    uid = Identity(db, config).create_admin(
        "draft@example.org", "long-test-password-2026", "Test"
    )
    at = current_time()
    e = entry().model_dump()
    e.update(
        start=at.isoformat(),
        end=(at + timedelta(hours=2)).isoformat(),
        description="Исходная программа",
    )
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

    def generate(config, overview, db=None):
        calls.append(overview)
        return {
            "parts": ["ИИ-обзор"],
            "briefs": {e["id"]: "Краткая справка"},
            "model": "test",
            "asOf": at.isoformat(),
            "reviewRequired": True,
        }

    monkeypatch.setattr("backend.service.drafts.generate_draft", generate)
    worker = DigestWorker(db, config, Overview())
    worker.run()
    assert len(calls) == 1
    assert db.get_setting("ai-digest:" + uid + ":week")["status"] == "ready"
    worker.run()
    assert len(calls) == 1
    e["description"] = "Обновлённая программа"
    worker.run()
    assert len(calls) == 2
    changed = config.model_copy(update={"model_url": "http://127.0.0.1:8081/v1"})
    DigestWorker(db, changed, Overview()).run()
    assert len(calls) == 3  # Same name at a different provider must not reuse briefs.
    db.close()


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

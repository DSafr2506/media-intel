"""Safety regressions for model output, independent of weights or network."""

import json
from datetime import datetime, timezone
import httpx
import pytest
from backend.app.collector import SourceSpec
from backend.service.config import Config
from backend.service.models import ModelGateway, EXTRACTION_VERSION


@pytest.fixture
def extraction(monkeypatch):
    value = dict(
        title="AI Meetup",
        start="2027-01-15T10:00:00+03:00",
        end="2027-01-15T12:00:00+03:00",
        city="moscow",
        address="Улица 1",
        dateQuote="15 января",
        locationQuote="Улица 1",
        statusQuote="Регистрация открыта",
        status="active",
    )

    def respond(*args, **kwargs):
        return httpx.Response(
            200,
            request=httpx.Request("POST", "http://model.test"),
            json={
                "choices": [{"message": {"content": json.dumps({"events": [value]})}}]
            },
        )

    monkeypatch.setattr(httpx.Client, "post", respond)
    gateway = ModelGateway(
        Config(
            model_enabled=True,
            model_provider="local",
            model_url="http://127.0.0.1:8080/v1",
            model_name="qwen3-4b",
        )
    )
    source = SourceSpec(url="https://example.org/event", official=True)

    def run(content="AI Meetup. 15 января. Улица 1. Регистрация открыта"):
        return gateway.extract(content, source, datetime.now(timezone.utc))

    return value, run


def test_editions_have_distinct_ids_but_date_changes_preserve_id(extraction):
    value, run = extraction
    original = run()[0]
    value.update(start="2027-01-15T11:00:00+03:00")
    assert run()[0].id == original.id
    value.update(start="2028-01-15T10:00:00+03:00", end="2028-01-15T12:00:00+03:00")
    assert run()[0].id != original.id
    assert original.evidence["extractionVersion"] == EXTRACTION_VERSION
    assert original.evidence["extractionModel"] == "qwen3-4b"
    assert original.status == "pending"


def test_unsupported_dates_are_retained_as_undated_candidates(extraction):
    value, run = extraction
    value["dateQuote"] = ""
    entry = run()[0]
    assert entry.start is None and entry.end is None
    assert entry.status == "pending"


@pytest.mark.parametrize(
    "field,replacement",
    [
        ("title", "Invented summit"),
        ("dateQuote", "16 января"),
        ("locationQuote", "Улица 999"),
        ("statusQuote", "Отменено"),
    ],
)
def test_fabricated_evidence_is_rejected(extraction, field, replacement):
    value, run = extraction
    value[field] = replacement
    assert run() == []


def test_script_text_cannot_support_a_candidate(extraction):
    _, run = extraction
    assert (
        run(
            "<script>AI Meetup. 15 января. Улица 1. Регистрация открыта</script><p>Нет событий</p>"
        )
        == []
    )


def test_disabled_model_does_not_make_requests(monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("Disabled model must never access the network")

    monkeypatch.setattr(httpx.Client, "post", fail)
    assert (
        ModelGateway(Config()).extract(
            "text", SourceSpec(url="https://example.org"), datetime.now(timezone.utc)
        )
        == []
    )


def test_weekly_collection_is_configurable_and_bounded(monkeypatch):
    from pydantic import ValidationError

    monkeypatch.setenv("COLLECTION_WEEKDAY", "6")
    assert Config.from_env().collection_weekday == 6
    with pytest.raises(ValidationError):
        Config(collection_weekday=7)
    with pytest.raises(ValidationError):
        Config(collection_hour=24)

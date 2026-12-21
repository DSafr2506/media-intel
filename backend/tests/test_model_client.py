import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from pydantic import ValidationError

from backend.service.config import Config
from backend.service.model_client import ModelClient, ModelError, model_usage
from backend.tests.test_service import service as service_fixture  # noqa: F401


@pytest.fixture
def api(service_fixture):  # noqa: F811
    _, db, _, _, _ = service_fixture
    return db, Config(
        model_enabled=True,
        model_api_key="private-test-key",
        model_monthly_request_limit=2,
    )


def complete(db, config):
    return ModelClient(config, db).complete(
        [
            {"role": "system", "content": "Return JSON"},
            {"role": "user", "content": "public page"},
        ],
        {"type": "object"},
        "test",
        5000,
    )


def response(url, *, status=200, content='{"events":[]}', reason="stop", usage=None):
    return httpx.Response(
        status,
        request=httpx.Request("POST", url),
        json={
            "choices": [{"finish_reason": reason, "message": {"content": content}}],
            "usage": usage,
        },
    )


def test_external_api_payload_usage_and_persistent_quota(api, monkeypatch):
    db, config = api
    calls = []

    def post(self, url, **kwargs):
        calls.append(kwargs)
        body = kwargs["json"]
        assert body["model"] == "qwen3.5-35b-a3b"
        assert body["response_format"] == {"type": "json_object"}
        assert body["enable_thinking"] is False
        assert body["max_tokens"] == 3000
        assert "schema" in body["messages"][0]["content"]
        assert kwargs["headers"]["Authorization"] == "Bearer private-test-key"
        return response(url, usage={"prompt_tokens": 120, "completion_tokens": 30})

    monkeypatch.setattr(httpx.Client, "post", post)
    assert json.loads(complete(db, config)) == {"events": []}
    complete(db, config)  # A new client still shares the persisted limit.
    with pytest.raises(ModelError, match="лимит"):
        complete(db, config)
    usage = model_usage(db, config)
    assert len(calls) == 2 and usage["requests"] == 2
    assert usage["inputTokens"] == 240 and usage["outputTokens"] == 60
    assert usage["completed"] == 2
    assert "private-test-key" not in json.dumps(usage)


@pytest.mark.parametrize(
    "failure", ["timeout", "429", "401", "redirect", "invalid", "truncated"]
)
def test_failures_are_counted_without_paid_retries_or_secret_leaks(
    api, monkeypatch, failure
):
    db, config = api
    calls = []

    def post(self, url, **kwargs):
        calls.append(url)
        if failure == "timeout":
            raise httpx.ReadTimeout("private-test-key: public page")
        if failure in ("429", "401", "redirect"):
            return response(url, status=302 if failure == "redirect" else int(failure))
        return response(
            url,
            content="bad json" if failure == "invalid" else "{}",
            reason="length" if failure == "truncated" else "stop",
        )

    monkeypatch.setattr(httpx.Client, "post", post)
    with pytest.raises(ModelError) as error:
        complete(db, config)
    assert "private-test-key" not in str(error.value) and "public page" not in str(
        error.value
    )
    usage = model_usage(db, config)
    assert len(calls) == 1 and usage["requests"] == usage["failed"] == 1
    assert usage["unreportedUsage"] == 1


def test_concurrent_requests_cannot_exceed_team_limit(api, monkeypatch):
    db, config = api
    monkeypatch.setattr(httpx.Client, "post", lambda self, url, **kw: response(url))

    def attempt(_):
        try:
            complete(db, config)
            return True
        except ModelError:
            return False

    with ThreadPoolExecutor(max_workers=4) as executor:
        assert sum(executor.map(attempt, range(6))) == 2
    assert model_usage(db, config)["requests"] == 2


@pytest.mark.parametrize(
    "values",
    [
        {"model_enabled": True},
        {"model_url": "http://api.example.org/v1"},
        {"model_url": "https://user:secret@api.example.org/v1"},
        {"model_url": "https://api.example.org/v1?key=secret"},
        {"model_monthly_request_limit": 0},
    ],
)
def test_invalid_api_configuration_fails_before_network(values):
    with pytest.raises(ValidationError):
        Config(**values)


def test_generic_compatible_api_has_no_qwen_specific_parameters(api, monkeypatch):
    db, config = api
    config = config.model_copy(update={"model_provider": "openai"})

    def post(self, url, **kwargs):
        assert "enable_thinking" not in kwargs["json"]
        return response(url)

    monkeypatch.setattr(httpx.Client, "post", post)
    complete(db, config)


def test_free_router_never_requests_a_paid_route(api, monkeypatch):
    db, previous = api
    config = Config(
        model_enabled=True,
        model_provider="openai",
        model_url="https://openrouter.ai/api/v1",
        model_name="openrouter/free",
        model_api_key="private-test-key",
        model_free_only=True,
    )
    calls = []

    def post(self, url, **kwargs):
        calls.append(kwargs["json"])
        assert url == "https://openrouter.ai/api/v1/chat/completions"
        assert kwargs["json"]["provider"] == {
            "require_parameters": True,
            "max_price": {"prompt": 0, "completion": 0, "request": 0},
        }
        assert "models" not in kwargs["json"] and "plugins" not in kwargs["json"]
        assert kwargs["json"]["reasoning"] == {"enabled": False}
        return response(url, status=404)  # No compatible free provider available.

    monkeypatch.setattr(httpx.Client, "post", post)
    with pytest.raises(ModelError, match="HTTP 404"):
        complete(db, config)
    assert len(calls) == 1 and calls[0]["model"] == "openrouter/free"
    assert model_usage(db, config)["freeOnly"] is True


@pytest.mark.parametrize(
    "update",
    [
        {"model_name": "qwen/qwen3.7-plus"},
        {"model_name": "openrouter/auto"},
        {"model_url": "https://other.example.org/api/v1"},
        {"model_url": "https://openrouter.ai/other"},
        {"model_provider": "local"},
    ],
)
def test_free_only_rejects_paid_models_and_other_endpoints(update):
    values = dict(
        model_provider="openai",
        model_url="https://openrouter.ai/api/v1",
        model_name="openrouter/free",
        model_free_only=True,
    )
    with pytest.raises(ValidationError):
        Config(**{**values, **update})


def test_free_only_configuration_is_loaded_from_environment(monkeypatch):
    for key, value in {
        "MODEL_PROVIDER": "openai",
        "MODEL_URL": "https://openrouter.ai/api/v1",
        "MODEL_NAME": "openrouter/free",
        "MODEL_FREE_ONLY": "true",
        "MODEL_ENABLED": "false",
    }.items():
        monkeypatch.setenv(key, value)
    assert Config.from_env().model_free_only


def test_extraction_and_briefs_share_the_external_client_and_budget(api, monkeypatch):
    from datetime import datetime, timezone, timedelta
    from backend.app.collector import SourceSpec
    from backend.service.models import ModelGateway
    from backend.service.drafts import generate_briefs

    db, config = api
    at = datetime.now(timezone.utc)
    content = "AI Meetup. 15 января 2027. Улица 1. Регистрация открыта"

    def post(self, url, **kwargs):
        body = kwargs["json"]
        assert body["response_format"] == {"type": "json_object"}
        assert "private-note" not in json.dumps(body)
        if body["messages"][1]["content"] == content:
            value = {
                "events": [
                    {
                        "title": "AI Meetup",
                        "start": "2027-01-15T10:00:00+03:00",
                        "end": "2027-01-15T12:00:00+03:00",
                        "city": "moscow",
                        "address": "Улица 1",
                        "dateQuote": "15 января 2027",
                        "locationQuote": "Улица 1",
                        "statusQuote": "Регистрация открыта",
                        "status": "active",
                    }
                ]
            }
        else:
            value = {
                "events": [
                    {
                        "id": "1",
                        "summary": "Обсудят искусственный интеллект.",
                        "quote": "Обсуждение искусственного интеллекта",
                        "angle": "practice",
                    }
                ]
            }
        return response(
            url,
            content=json.dumps(value),
            usage={"prompt_tokens": 100, "completion_tokens": 20},
        )

    monkeypatch.setattr(httpx.Client, "post", post)
    event = ModelGateway(config, db).extract(
        content, SourceSpec(url="https://example.org/meetup", official=True), at
    )[0]
    assert event.status == "pending"
    with pytest.raises(ValueError):
        generate_briefs(config, [event], db)
    event = event.model_copy(
        update={
            "status": "active",
            "description": "Обсуждение искусственного интеллекта",
            "start": at.isoformat(),
            "end": (at + timedelta(days=2)).isoformat(),
        }
    )
    assert generate_briefs(config, [event], db)[event.id]["text"]
    assert model_usage(db, config)["requests"] == 2
    with pytest.raises(ModelError, match="лимит"):
        ModelGateway(config, db).extract(
            content, SourceSpec(url="https://example.org/meetup"), at
        )


def test_nemotron_ultra_request(api, monkeypatch):
    db, config = api
    config = config.model_copy(
        update={
            "model_provider": "openai",
            "model_name": "nvidia/nemotron-3-ultra-550b-a55b",
            "model_url": "https://integrate.api.nvidia.com/v1",
        }
    )

    def post(self, url, **kwargs):
        assert url == "https://integrate.api.nvidia.com/v1/chat/completions"
        assert kwargs["json"]["chat_template_kwargs"] == {"enable_thinking": False}
        assert "enable_thinking" not in kwargs["json"]
        return response(url)

    monkeypatch.setattr(httpx.Client, "post", post)
    assert json.loads(complete(db, config)) == {"events": []}

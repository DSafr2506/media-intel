import importlib.util
import json
from pathlib import Path
import httpx
import pytest
from backend.service.config import Config
from backend.service.model_client import validated_json, ModelError, ModelClient
from backend.tests.test_service import service as service_fixture  # noqa:F401

SCHEMA = {
    "type": "object",
    "required": ["events"],
    "properties": {"events": {"type": "array"}},
    "additionalProperties": False,
}


@pytest.mark.parametrize(
    "text",
    [
        '{"events":[]}',
        '```json\n{"events":[]}\n```',
    ],
)
def test_valid_json(text):
    assert json.loads(validated_json(text, SCHEMA, fences=True)) == {"events": []}


@pytest.mark.parametrize(
    "text",
    [
        '{"events":"wrong"}',
        '{"other":[]}',
        '{"events":[],"extra":1}',
        '{"events":[],"events":[1]}',
        '{"events":[NaN]}',
        '{"events":[',
        'Here is JSON: {"events":[]}',
        '<think>reason</think>{"events":[]}',
        '{"events":[]} {"events":[]}',
    ],
)
def test_reject_invalid_json(text):
    with pytest.raises(ModelError):
        validated_json(text, SCHEMA, fences=True)


def test_nvidia_publication_pipeline(service_fixture, monkeypatch):  # noqa:F811
    _, db, _, _, _ = service_fixture
    spec = importlib.util.spec_from_file_location(
        "probe", Path("scripts/check-nvidia.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    requests = []

    def post(self, url, **kwargs):
        body = kwargs["json"]
        requests.append(body)
        assert "response_format" not in body and "provider" not in body
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
        assert "JSON" in body["messages"][0]["content"]
        if len(requests) == 1:
            import re

            text = body["messages"][1]["content"]
            dates = re.findall(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+03:00", text)
            content = {
                "events": [
                    {
                        "title": "ТЕСТ · Митап по ИИ",
                        "start": dates[0],
                        "end": dates[1],
                        "city": "moscow",
                        "address": "Москва, улица Тестовая, 1",
                        "dateQuote": dates[0],
                        "locationQuote": "Москва, улица Тестовая, 1",
                        "statusQuote": "Регистрация открыта",
                        "status": "active",
                        "topics": ["ai"],
                    }
                ]
            }
        else:
            content = {
                "events": [
                    {
                        "id": "1",
                        "summary": "Обсудят искусственный интеллект.",
                        "quote": "Обсуждение искусственного интеллекта",
                        "angle": "practice",
                    }
                ]
            }
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": "```json\n" + json.dumps(content) + "\n```"
                        },
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50},
            },
        )

    monkeypatch.setattr(httpx.Client, "post", post)
    config = Config(
        model_provider="nvidia",
        model_url="https://integrate.api.nvidia.com/v1",
        model_name="nvidia/nemotron-3-ultra-550b-a55b",
        model_api_key="test-key",
        model_enabled=True,
    )
    module.check(db, config)
    assert len(requests) == 2


def test_bad_json_counts_as_failed(service_fixture, monkeypatch):  # noqa:F811
    _, db, _, _, _ = service_fixture
    monkeypatch.setattr(
        httpx.Client,
        "post",
        lambda self, url, **kw: httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": '{"events":"wrong"}'},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
            },
        ),
    )
    from backend.service.model_client import model_usage

    config = Config(model_enabled=True, model_api_key="test")
    with pytest.raises(ModelError) as error:
        ModelClient(config, db).complete(
            [{"role": "system", "content": "JSON"}], SCHEMA, "test", 100
        )
    assert error.value.code == "schema"
    assert model_usage(db, config)["failed"] == 1


@pytest.mark.parametrize("failure", [503, 401, 200])
def test_nvidia_falls_back_to_free_openrouter_within_shared_budget(service_fixture, monkeypatch, failure):  # noqa:F811
    _, db, _, _, _ = service_fixture
    from backend.service.model_client import model_usage

    calls = []
    clock = [0]
    monkeypatch.setattr("backend.service.model_client.monotonic", lambda: clock[0])

    def post(self, url, *, json, headers):
        calls.append(url)
        expected_key = "primary-test-key" if "nvidia.com" in url else "fallback-test-key"
        assert headers["Authorization"] == "Bearer " + expected_key
        request = httpx.Request("POST", url)
        if "nvidia.com" in url:
            assert "provider" not in json
            if calls.count(url) == 1:
                return httpx.Response(failure, request=request, json={
                    "choices": [{"message": {"content": '{"events":"wrong"}'}}],
                })
            return httpx.Response(200, request=request, json={
                "model": "nvidia/nemotron-3-ultra-550b-a55b",
                "choices": [{"message": {"content": '{"events":[]}'}}],
            })
        assert json["provider"]["max_price"] == {"prompt": 0, "completion": 0, "request": 0}
        assert json["model"] == "openrouter/free"
        return httpx.Response(200, request=request, json={
            "model": "actual-free-model",
            "choices": [{"message": {"content": '{"events":[]}'}}],
        })

    monkeypatch.setattr(httpx.Client, "post", post)
    config = Config(
        model_provider="nvidia", model_url="https://integrate.api.nvidia.com/v1",
        model_name="nvidia/nemotron-3-ultra-550b-a55b", model_api_key="primary-test-key",
        model_openrouter_fallback_api_key="fallback-test-key", model_enabled=True,
        model_monthly_request_limit=4,
    )
    client = ModelClient(config, db)
    args = ([{"role": "system", "content": "JSON"}], SCHEMA, "test", 100)
    assert json.loads(client.complete(*args)) == {"events": []}
    assert client.last_usage == {"model": "actual-free-model", "fallback": True}
    assert json.loads(client.complete(*args)) == {"events": []}
    clock[0] += 121
    assert json.loads(client.complete(*args)) == {"events": []}
    assert client.last_usage == {"model": config.model_name}
    with pytest.raises(ModelError, match="месячный лимит"):
        client.complete(*args)
    assert calls == [
        "https://integrate.api.nvidia.com/v1/chat/completions",
        "https://openrouter.ai/api/v1/chat/completions",
        "https://openrouter.ai/api/v1/chat/completions",
        "https://integrate.api.nvidia.com/v1/chat/completions",
    ]
    assert model_usage(db, config)["failed"] == 1
    assert model_usage(db, config)["completed"] == 3

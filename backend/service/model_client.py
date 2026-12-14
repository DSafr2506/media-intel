"""One bounded API client for public catalog text. No automatic paid retries."""

import hashlib
import json
from datetime import datetime, timezone

import httpx


class ModelError(ValueError):
    """Safe to show in source diagnostics: contains neither prompts nor API keys."""


def model_identity(config):
    return hashlib.sha256(
        (
            config.model_provider
            + "|"
            + config.model_url.rstrip("/")
            + "|"
            + config.model_name
            + "|free-only="
            + str(config.model_free_only)
        ).encode()
    ).hexdigest()


def usage_key():
    return "model-usage:" + datetime.now(timezone.utc).strftime("%Y-%m")


def model_usage(db, config):
    value = db.get_setting(usage_key(), {})
    return {
        "month": usage_key().split(":", 1)[1],
        "requests": value.get("requests", 0),
        "completed": value.get("completed", 0),
        "failed": value.get("failed", 0),
        "inputTokens": value.get("inputTokens", 0),
        "outputTokens": value.get("outputTokens", 0),
        "unreportedUsage": value.get("unreportedUsage", 0),
        "requestLimit": config.model_monthly_request_limit,
        "freeOnly": config.model_free_only,
    }


class ModelClient:
    def __init__(self, config, db=None):
        self.config, self.db = config, db
        self.last_usage = {}

    def _reserve(self):
        if self.config.model_provider == "local":
            return None
        if self.db is None:
            raise ModelError("Model API requires persistent usage storage")
        key = usage_key()
        with self.db.connect() as conn:
            self.db.lock(conn, 20261214)
            value = self.db.get_setting(key, {})
            if value.get("requests", 0) >= self.config.model_monthly_request_limit:
                raise ModelError("Достигнут месячный лимит запросов к ИИ")
            value["requests"] = value.get("requests", 0) + 1
            self.db.setting(key, value)
        # Never refund an uncertain request: the provider may already have billed it.
        return key

    def _record(self, key, usage, success):
        if key is None:
            return
        with self.db.connect() as conn:
            self.db.lock(conn, 20261214)
            value = self.db.get_setting(key, {})
            field = "completed" if success else "failed"
            value[field] = value.get(field, 0) + 1
            reported = isinstance(usage, dict) and all(
                type(usage.get(k)) is int and usage[k] >= 0
                for k in ("prompt_tokens", "completion_tokens")
            )
            if reported:
                value["inputTokens"] = (
                    value.get("inputTokens", 0) + usage["prompt_tokens"]
                )
                value["outputTokens"] = (
                    value.get("outputTokens", 0) + usage["completion_tokens"]
                )
            else:
                value["unreportedUsage"] = value.get("unreportedUsage", 0) + 1
            self.db.setting(key, value)

    def complete(self, messages, schema, name, max_tokens):
        self.last_usage = {}
        config = self.config
        if not config.model_enabled:
            raise ModelError("ИИ отключён в настройках сервера")
        payload = {
            "model": config.model_name,
            "temperature": 0,
            "max_tokens": min(max_tokens, config.model_max_output_tokens),
            "messages": messages,
        }
        if config.model_provider == "local":
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": name, "strict": True, "schema": schema},
            }
        else:
            # Qwen 3.5 supports JSON object mode; validate the schema in our code.
            payload["response_format"] = {"type": "json_object"}
            payload["messages"] = [
                {
                    **messages[0],
                    "content": messages[0]["content"]
                    + "\nReturn JSON matching this schema: "
                    + json.dumps(schema, ensure_ascii=False),
                },
                *messages[1:],
            ]
            if config.model_provider == "dashscope":
                payload["enable_thinking"] = False
            if config.model_free_only:
                payload["reasoning"] = {"enabled": False}
                # Reject routes that cannot satisfy JSON output at zero price.
                # This client requests no model fallbacks, tools or plugins.
                payload["provider"] = {
                    "require_parameters": True,
                    "max_price": {"prompt": 0, "completion": 0, "request": 0},
                }
        key = self._reserve()
        usage, success = None, False
        try:
            with httpx.Client(
                timeout=httpx.Timeout(config.model_timeout_seconds, connect=10),
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = client.post(
                    config.model_url.rstrip("/") + "/chat/completions",
                    headers={
                        "Authorization": "Bearer "
                        + config.model_api_key.get_secret_value()
                    }
                    if config.model_api_key.get_secret_value()
                    else {},
                    json=payload,
                )
                if response.status_code != 200:
                    raise ModelError(
                        f"Model API: HTTP {response.status_code}; повтор выполняется по расписанию"
                    )
                if len(response.content) > 200000:
                    raise ModelError("Model API: превышен размер ответа")
                body = response.json()
                usage = body.get("usage")
                model = body.get("model")
                if isinstance(model, str) and len(model) <= 150:
                    self.last_usage["model"] = model
                if isinstance(usage, dict):
                    for key_name in ("prompt_tokens", "completion_tokens"):
                        count = usage.get(key_name)
                        if type(count) is int and count >= 0:
                            self.last_usage[key_name] = count
                choice = body["choices"][0]
                if choice.get("finish_reason", "stop") != "stop":
                    raise ModelError("Model API: неполный ответ")
                content = choice["message"]["content"]
                if not isinstance(content, str) or not content.strip():
                    raise ModelError("Model API: пустой ответ")
                json.loads(content)
                success = True
                return content
        except httpx.HTTPError:
            raise ModelError("Model API: ошибка соединения или таймаут") from None
        except (AttributeError, KeyError, IndexError, TypeError, json.JSONDecodeError):
            raise ModelError("Model API: неверный формат ответа") from None
        finally:
            self._record(key, usage, success)

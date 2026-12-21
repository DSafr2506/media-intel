import os
from pydantic import BaseModel, ConfigDict, SecretStr, Field, model_validator
from typing import Literal
from urllib.parse import urlsplit


OPENROUTER_URL = "https://openrouter.ai/api/v1"
NVIDIA_MODELS = {
    "nvidia/nemotron-3-ultra-550b-a55b",
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "nvidia/nemotron-3.5-lightning-30b-a3b",
}


def free_openrouter_model(name):
    return name == "openrouter/free" or name.endswith(":free")


class Config(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True, extra="forbid")
    environment: Literal["development", "test", "production"] = "development"
    database_url: SecretStr = Field(
        default_factory=lambda: SecretStr("sqlite:///backend/data/team.sqlite3"),
        repr=False,
    )
    public_url: str = "http://127.0.0.1:8000"
    telegram_token: SecretStr = Field(default_factory=lambda: SecretStr(""), repr=False)
    model_provider: Literal["dashscope", "openai", "local", "nvidia"] = "dashscope"
    model_url: str = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
    model_name: str = "qwen3.5-35b-a3b"
    model_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""), repr=False)
    model_enabled: bool = False
    model_free_only: bool = False
    model_openrouter_fallback_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""), repr=False)
    model_openrouter_fallback_name: str = "openrouter/free"
    model_text_chars: int = Field(default=4000, ge=1000, le=18000)
    model_timeout_seconds: int = Field(default=180, ge=15, le=600)
    model_max_output_tokens: int = Field(default=3000, ge=256, le=8000)
    extraction_request_limit: int = Field(default=400, ge=0, le=500)
    model_monthly_request_limit: int = Field(default=1000, ge=1, le=1000000)
    google_client_id: str = ""
    google_client_secret: SecretStr = Field(
        default_factory=lambda: SecretStr(""), repr=False
    )
    google_token_key: SecretStr = Field(
        default_factory=lambda: SecretStr(""), repr=False
    )
    catalog_year: int = Field(default=2027, ge=2020, le=2100)
    brave_search_key: SecretStr = Field(
        default_factory=lambda: SecretStr(""), repr=False
    )
    search_monthly_limit: int = Field(default=0, ge=0, le=10000)
    discovery_page_limit: int = Field(default=96, ge=12, le=96)
    collection_weekday: int = Field(default=5, ge=0, le=6)
    collection_hour: int = Field(default=9, ge=0, le=23)
    session_hours: int = Field(default=24, ge=1, le=168)

    @model_validator(mode="after")
    def validate_deployment(self):
        endpoint = urlsplit(self.model_url)
        if (
            endpoint.scheme not in ("http", "https")
            or not endpoint.hostname
            or endpoint.username
            or endpoint.password
            or endpoint.query
            or endpoint.fragment
        ):
            raise ValueError(
                "MODEL_URL must be an API base URL without credentials or query"
            )
        if self.model_provider != "local":
            if endpoint.scheme != "https":
                raise ValueError("External model API requires HTTPS")
            if self.model_enabled and not self.model_api_key.get_secret_value():
                raise ValueError("External model API requires MODEL_API_KEY")
        if self.model_provider == "nvidia" and (
            self.model_url.rstrip("/") != "https://integrate.api.nvidia.com/v1"
            or self.model_name not in NVIDIA_MODELS
        ):
            raise ValueError(
                "NVIDIA provider requires the hosted API and a supported Nemotron model"
            )
        if self.model_free_only and not (
            self.model_provider == "openai"
            and endpoint.scheme == "https"
            and endpoint.hostname
            in ("openrouter.ai", "eu.openrouter.ai", "us.openrouter.ai")
            and endpoint.port in (None, 443)
            and endpoint.path.rstrip("/") == "/api/v1"
            and free_openrouter_model(self.model_name)
        ):
            raise ValueError(
                "MODEL_FREE_ONLY requires an OpenRouter free model and endpoint"
            )
        if self.model_openrouter_fallback_api_key.get_secret_value() and (
            self.model_provider != "nvidia" or not free_openrouter_model(self.model_openrouter_fallback_name)
        ):
            raise ValueError("The OpenRouter fallback requires NVIDIA as primary and a free OpenRouter model")
        google = [
            bool(self.google_client_id),
            bool(self.google_client_secret.get_secret_value()),
            bool(self.google_token_key.get_secret_value()),
        ]
        if any(google) and not all(google):
            raise ValueError(
                "Google requires client ID, client secret and token encryption key"
            )
        if all(google):
            from cryptography.fernet import Fernet

            Fernet(self.google_token_key.get_secret_value().encode())
        url = urlsplit(self.public_url)
        if (
            not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.path not in ("", "/")
        ):
            raise ValueError(
                "PUBLIC_APP_URL must be an origin without credentials or path"
            )
        if self.environment == "production":
            if (
                url.scheme != "https"
                or not self.database_url.get_secret_value().startswith(
                    "postgresql+psycopg://"
                )
            ):
                raise ValueError("Production requires HTTPS and PostgreSQL")
            if self.model_enabled and not self.model_api_key.get_secret_value():
                raise ValueError("Production model runtime requires MODEL_API_KEY")
        elif url.scheme not in ("http", "https"):
            raise ValueError("Unsupported public URL")
        if self.environment == "test" and self.telegram_token.get_secret_value():
            raise ValueError("Test mode cannot use a Telegram token")
        return self

    def openrouter_fallback(self):
        if not self.model_openrouter_fallback_api_key.get_secret_value():
            return None
        return self.model_copy(update={
            "model_provider": "openai",
            "model_url": OPENROUTER_URL,
            "model_name": self.model_openrouter_fallback_name,
            "model_api_key": self.model_openrouter_fallback_api_key,
            "model_free_only": True,
            "model_openrouter_fallback_api_key": SecretStr(""),
        })

    @classmethod
    def from_env(cls):
        return cls(
            environment=os.getenv("SERVICE_ENV", "development"),
            database_url=os.getenv(
                "DATABASE_URL", "sqlite:///backend/data/team.sqlite3"
            ),
            public_url=os.getenv("PUBLIC_APP_URL", "http://127.0.0.1:8000").rstrip("/"),
            telegram_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            model_provider=os.getenv("MODEL_PROVIDER", "dashscope"),
            model_url=os.getenv(
                "MODEL_URL", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"
            ),
            model_api_key=os.getenv("MODEL_API_KEY", ""),
            model_name=os.getenv("MODEL_NAME", "qwen3.5-35b-a3b"),
            model_text_chars=os.getenv("MODEL_TEXT_CHARS", "4000"),
            model_timeout_seconds=os.getenv("MODEL_TIMEOUT_SECONDS", "180"),
            model_enabled=os.getenv("MODEL_ENABLED", "false"),
            model_free_only=os.getenv("MODEL_FREE_ONLY", "false"),
            model_openrouter_fallback_api_key=os.getenv("MODEL_OPENROUTER_FALLBACK_API_KEY", ""),
            model_openrouter_fallback_name=os.getenv("MODEL_OPENROUTER_FALLBACK_NAME", "openrouter/free"),
            model_max_output_tokens=os.getenv("MODEL_MAX_OUTPUT_TOKENS", "3000"),
            extraction_request_limit=os.getenv("EXTRACTION_REQUEST_LIMIT", "400"),
            model_monthly_request_limit=os.getenv(
                "MODEL_MONTHLY_REQUEST_LIMIT", "1000"
            ),
            google_client_id=os.getenv("GOOGLE_CLIENT_ID", ""),
            google_client_secret=os.getenv("GOOGLE_CLIENT_SECRET", ""),
            google_token_key=os.getenv("GOOGLE_TOKEN_KEY", ""),
            catalog_year=os.getenv("CATALOG_YEAR", "2027"),
            brave_search_key=os.getenv("BRAVE_SEARCH_API_KEY", ""),
            search_monthly_limit=os.getenv("SEARCH_MONTHLY_LIMIT", "0"),
            discovery_page_limit=os.getenv("DISCOVERY_PAGE_LIMIT", "96"),
            collection_weekday=os.getenv("COLLECTION_WEEKDAY", "5"),
            collection_hour=os.getenv("COLLECTION_HOUR", "9"),
            session_hours=os.getenv("SESSION_HOURS", "24"),
        )

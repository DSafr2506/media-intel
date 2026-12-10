import os
from pydantic import BaseModel, ConfigDict, SecretStr, Field, model_validator
from typing import Literal
from urllib.parse import urlsplit


class Config(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True, extra="forbid")
    environment: Literal["development", "test", "production"] = "development"
    database_url: SecretStr = Field(
        default_factory=lambda: SecretStr("sqlite:///backend/data/team.sqlite3"),
        repr=False,
    )
    public_url: str = "http://127.0.0.1:8000"
    telegram_token: SecretStr = Field(default_factory=lambda: SecretStr(""), repr=False)
    model_url: str = "http://127.0.0.1:8080/v1"
    model_name: str = "qwen3-4b"
    model_api_key: SecretStr = Field(default_factory=lambda: SecretStr(""), repr=False)
    model_enabled: bool = False
    model_text_chars: int = Field(default=4000, ge=1000, le=18000)
    model_timeout_seconds: int = Field(default=180, ge=15, le=600)
    google_client_id: str = ""
    google_client_secret: SecretStr = Field(
        default_factory=lambda: SecretStr(""), repr=False
    )
    google_token_key: SecretStr = Field(
        default_factory=lambda: SecretStr(""), repr=False
    )
    catalog_year: int = Field(default=2027, ge=2020, le=2100)
    collection_weekday: int = Field(default=5, ge=0, le=6)
    collection_hour: int = Field(default=9, ge=0, le=23)
    session_hours: int = Field(default=24, ge=1, le=168)

    @model_validator(mode="after")
    def validate_deployment(self):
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

    @classmethod
    def from_env(cls):
        return cls(
            environment=os.getenv("SERVICE_ENV", "development"),
            database_url=os.getenv(
                "DATABASE_URL", "sqlite:///backend/data/team.sqlite3"
            ),
            public_url=os.getenv("PUBLIC_APP_URL", "http://127.0.0.1:8000").rstrip("/"),
            telegram_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            model_url=os.getenv("MODEL_URL", "http://127.0.0.1:8080/v1"),
            model_api_key=os.getenv("MODEL_API_KEY", ""),
            model_name=os.getenv("MODEL_NAME", "qwen3-4b"),
            model_text_chars=os.getenv("MODEL_TEXT_CHARS", "4000"),
            model_timeout_seconds=os.getenv("MODEL_TIMEOUT_SECONDS", "180"),
            model_enabled=os.getenv("MODEL_ENABLED", "false"),
            google_client_id=os.getenv("GOOGLE_CLIENT_ID", ""),
            google_client_secret=os.getenv("GOOGLE_CLIENT_SECRET", ""),
            google_token_key=os.getenv("GOOGLE_TOKEN_KEY", ""),
            catalog_year=os.getenv("CATALOG_YEAR", "2027"),
            collection_weekday=os.getenv("COLLECTION_WEEKDAY", "5"),
            collection_hour=os.getenv("COLLECTION_HOUR", "9"),
            session_hours=os.getenv("SESSION_HOURS", "24"),
        )

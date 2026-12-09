"""Validated configuration. Loading it never changes process environment."""

import os
from pathlib import Path
from typing import Literal, Mapping
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    environment: Literal["local", "test"] = "local"
    database_path: Path = ROOT / "backend/data/media-intel.sqlite3"
    jobs_enabled: bool = True
    telegram_token: SecretStr = Field(
        default_factory=lambda: SecretStr(""), repr=False, exclude=True
    )
    telegram_allowed: tuple[str, ...] = ()
    public_app_url: str = ""
    weekly_hour: int = Field(default=9, ge=0, le=23)
    weekly_minute: int = Field(default=0, ge=0, le=59)

    @field_validator("database_path")
    @classmethod
    def file_database(cls, path):
        if str(path) == ":memory:":
            raise ValueError(
                "A persistent file is required for separate database connections"
            )
        return path.expanduser().resolve()

    @field_validator("public_app_url")
    @classmethod
    def public_url(cls, value):
        if value:
            url = urlsplit(value)
            if (
                url.scheme != "https"
                or not url.hostname
                or url.username
                or url.password
                or url.query
                or url.fragment
            ):
                raise ValueError(
                    "PUBLIC_APP_URL must be an HTTPS URL without credentials, query or fragment"
                )
        return value.rstrip("/")

    @model_validator(mode="after")
    def isolated_test(self):
        if self.environment == "test" and (
            self.jobs_enabled or self.telegram_token.get_secret_value()
        ):
            raise ValueError(
                "Test mode requires disabled jobs and an empty Telegram token"
            )
        if (
            self.environment == "test"
            and self.database_path
            == (ROOT / "backend/data/media-intel.sqlite3").resolve()
        ):
            raise ValueError("Test mode requires a separate database path")
        return self

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None):
        env = dict(os.environ if environ is None else environ)
        # Test/unsupported deployment modes must never inherit local credentials.
        values = {}
        if env.get("MEDIA_INTEL_ENV", "local") == "local":
            values.update(
                {
                    k: v
                    for k, v in dotenv_values(
                        ROOT / "backend/.env", interpolate=False
                    ).items()
                    if v is not None
                }
            )
        values.update(env)
        environment = values.get("MEDIA_INTEL_ENV", "local")
        return cls(
            environment=environment,
            database_path=values.get(
                "MEDIA_INTEL_DATABASE_PATH", ROOT / "backend/data/media-intel.sqlite3"
            ),
            jobs_enabled=values.get("MEDIA_INTEL_JOBS_ENABLED", environment != "test"),
            telegram_token=values.get("TELEGRAM_BOT_TOKEN", ""),
            telegram_allowed=tuple(
                x.strip()
                for x in values.get("TELEGRAM_ALLOWED_CHAT_IDS", "").split(",")
                if x.strip()
            ),
            public_app_url=values.get("PUBLIC_APP_URL", ""),
            weekly_hour=values.get("TELEGRAM_WEEKLY_HOUR", "9"),
            weekly_minute=values.get("TELEGRAM_WEEKLY_MINUTE", "0"),
        )

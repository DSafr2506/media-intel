"""Only for the isolated browser test database, never a production bootstrap."""

from datetime import datetime, timedelta, timezone
from backend.service.config import Config
from backend.service.storage import Storage
from backend.service.cli import migrate
from backend.service.identity import Identity
from backend.app.catalog import Entry, current_time, MSK


def main():
    config = Config.from_env()
    if config.environment != "test":
        raise RuntimeError("Browser seed is restricted to SERVICE_ENV=test")
    db = Storage(config.database_url.get_secret_value())
    try:
        migrate(db)
        identity = Identity(db, config)
        with db.connect() as conn:
            if conn.execute("SELECT id FROM users LIMIT 1").fetchone():
                raise RuntimeError("Browser tests require an empty database")
        db.setting("test_seed", True)
        identity.create_admin(
            "browser@example.org",
            "browser-test-password-2026",
            "Тестовый администратор",
        )
        start = (current_time() + timedelta(days=1)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        start = max(start, datetime(config.catalog_year, 1, 2, 10, tzinfo=timezone.utc))
        event = Entry(
            id="browser-event",
            title="ТЕСТ · Встреча по ИИ",
            service="local",
            eventType="meetup",
            city="moscow",
            address="ТЕСТ · Москва, площадка",
            start=start.isoformat(),
            end=(start + timedelta(hours=2)).isoformat(),
            topics=["ai"],
            registrationDeadline=(current_time().astimezone(MSK).date() + timedelta(days=1)).isoformat(),
            sourceUrl="https://example.org/test-event",
            sourceOfficial=True,
            status="active",
            checkedAt=current_time().isoformat(),
            evidence={
                "date": start.isoformat(),
                "location": "ТЕСТ · Москва",
                "status": "Регистрация открыта",
            },
        )
        db.put("entries", event.id, event.model_dump())
    finally:
        db.close()


if __name__ == "__main__":
    main()

"""Only for the isolated browser test database, never a production bootstrap."""

from backend.service.config import Config
from backend.service.storage import Storage
from backend.service.cli import migrate
from backend.service.identity import Identity
from backend.app.catalog import Entry, current_time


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
        event = Entry(
            id="browser-event",
            title="ТЕСТ · Встреча по ИИ",
            service="local",
            eventType="meetup",
            city="moscow",
            address="ТЕСТ · Москва, площадка",
            start="2027-01-15T10:00:00+03:00",
            end="2027-01-15T12:00:00+03:00",
            topics=["ai"],
            sourceUrl="https://example.org/test-event",
            sourceOfficial=True,
            status="active",
            checkedAt=current_time().isoformat(),
            evidence={
                "date": "15 января 10:00–12:00",
                "location": "ТЕСТ · Москва",
                "status": "Регистрация открыта",
            },
        )
        db.put("entries", event.id, event.model_dump())
    finally:
        db.close()


if __name__ == "__main__":
    main()

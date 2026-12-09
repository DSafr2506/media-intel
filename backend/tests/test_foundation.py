import os
import sqlite3
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.app.config import Settings
from backend.app.database import Database
from backend.app.main import create_app
from backend.app.migrations import BASELINE_CHECKSUM, SchemaError


def test_test_configuration_cannot_start_jobs_or_use_local_credentials(tmp_path):
    values = {
        "MEDIA_INTEL_ENV": "test",
        "MEDIA_INTEL_DATABASE_PATH": str(tmp_path / "test.db"),
    }
    config = Settings.from_env(values)
    assert not config.jobs_enabled
    assert config.telegram_token.get_secret_value() == ""
    assert not config.telegram_allowed
    for extra in (
        {"MEDIA_INTEL_JOBS_ENABLED": "true"},
        {"TELEGRAM_BOT_TOKEN": "fake-sensitive-token"},
    ):
        with pytest.raises(ValidationError):
            Settings.from_env({**values, **extra})
    with pytest.raises(ValidationError):
        Settings.from_env({"MEDIA_INTEL_ENV": "test"})


def test_configuration_masks_secrets_and_rejects_invalid_settings(tmp_path):
    config = Settings(
        database_path=tmp_path / "test.db", telegram_token="fake-sensitive-token"
    )
    assert "fake-sensitive-token" not in repr(config)
    assert "fake-sensitive-token" not in config.model_dump_json()
    for values in (
        {"weekly_hour": 24},
        {"weekly_minute": -1},
        {"jobs_enabled": "perhaps"},
        {"public_app_url": "https://name:password@example.org"},
        {"public_app_url": "http://example.org"},
        {"database_path": ":memory:"},
        {"environment": "production"},
    ):
        with pytest.raises(ValidationError):
            Settings(**values)


def test_environment_loading_does_not_modify_process_environment(monkeypatch, tmp_path):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    config = Settings.from_env(
        {
            "MEDIA_INTEL_ENV": "test",
            "MEDIA_INTEL_DATABASE_PATH": str(tmp_path / "test.db"),
        }
    )
    assert "TELEGRAM_BOT_TOKEN" not in os.environ
    assert config.environment == "test"


def test_import_and_app_construction_have_no_database_side_effects(tmp_path):
    path = tmp_path / "not-created" / "app.db"
    env = {
        **os.environ,
        "MEDIA_INTEL_ENV": "test",
        "MEDIA_INTEL_DATABASE_PATH": str(path),
        "MEDIA_INTEL_JOBS_ENABLED": "false",
        "TELEGRAM_BOT_TOKEN": "",
        "TELEGRAM_ALLOWED_CHAT_IDS": "",
    }
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from backend.app.main import app; assert not app.state.ready",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert not path.parent.exists()


def test_baseline_adopts_legacy_data_and_can_run_twice(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as old:
        old.execute("CREATE TABLE entries(id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        old.execute("INSERT INTO entries VALUES(?, ?)", ("legacy", '{"id":"legacy"}'))
    db = Database(path)
    assert db.rows("entries") == [{"id": "legacy"}]
    db.put("subscribers", "42", {"active": True})
    Database(path)
    assert db.rows("subscribers") == [{"active": True}]
    with db.connect() as conn:
        assert [
            (r[0], r[1])
            for r in conn.execute("SELECT version, checksum FROM schema_migrations")
        ] == [(1, BASELINE_CHECKSUM)]


@pytest.mark.parametrize(
    "definition",
    [
        "wrong TEXT",
        "wrong TEXT, id TEXT, payload TEXT NOT NULL",
        "wrong TEXT, id TEXT PRIMARY KEY, payload TEXT",
    ],
)
def test_incompatible_legacy_schema_rolls_back_migration(tmp_path, definition):
    path = tmp_path / "broken.db"
    with sqlite3.connect(path) as old:
        old.execute(f"CREATE TABLE entries({definition})")
        if "payload" in definition:
            old.execute(
                "INSERT INTO entries(wrong, payload) VALUES(?, ?)", ("preserve", "{}")
            )
        else:
            old.execute("INSERT INTO entries(wrong) VALUES('preserve')")
    with pytest.raises(SchemaError):
        Database(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT wrong FROM entries").fetchall() == [("preserve",)]
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        assert tables == {"entries"}


@pytest.mark.parametrize("version, checksum", [(2, BASELINE_CHECKSUM), (1, "modified")])
def test_unknown_or_modified_migration_refuses_startup(tmp_path, version, checksum):
    db = Database(tmp_path / "app.db")
    db.put("entries", "e", {"id": "e"})
    with db.connect() as conn:
        conn.execute(
            "UPDATE schema_migrations SET version=?, checksum=?", (version, checksum)
        )
    with pytest.raises(SchemaError):
        Database(db.path)
    assert db.rows("entries") == [{"id": "e"}]


def test_transactions_rollback_and_connections_close(tmp_path):
    db = Database(tmp_path / "app.db")
    with pytest.raises(RuntimeError):
        with db.connect() as conn:
            conn.execute("INSERT INTO settings VALUES(?,?)", ("rollback", "123"))
            raise RuntimeError("interrupted")
    assert db.get_setting("rollback") is None
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")


def test_backup_restores_data_and_outbox_without_overwrite(tmp_path):
    db = Database(tmp_path / "source.db")
    db.put("entries", "e", {"id": "e"})
    db.put("subscribers", "42", {"active": True})
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO outbox(id,chat_id,payload,status,message_id,created_at) VALUES(?,?,?,?,?,?)",
            ("weekly:42:0", "42", '{"text":"plan"}', "sent", 100, "2026-12-09"),
        )
    target = tmp_path / "snapshot.db"
    db.backup(target)
    restored = Database(target)
    assert restored.rows("entries") == [{"id": "e"}]
    assert restored.rows("subscribers") == [{"active": True}]
    with restored.connect() as conn:
        row = conn.execute("SELECT status, message_id FROM outbox").fetchone()
        assert tuple(row) == ("sent", 100)
    before = target.read_bytes()
    with pytest.raises(FileExistsError):
        db.backup(target)
    assert target.read_bytes() == before
    with pytest.raises(ValueError):
        db.backup(db.path)
    if os.name == "posix":
        assert target.stat().st_mode & 0o777 == 0o600


def test_missing_database_is_not_recreated_by_probe_or_backup(tmp_path):
    path = tmp_path / "source.db"
    db = Database(path)
    path.unlink()
    with pytest.raises(sqlite3.OperationalError):
        db.check_ready()
    with pytest.raises(sqlite3.OperationalError):
        db.backup(tmp_path / "snapshot.db")
    assert not path.exists()
    assert not (tmp_path / "snapshot.db").exists()


def test_backup_contains_committed_wal_data_not_uncommitted_changes(tmp_path):
    db = Database(tmp_path / "source.db")
    with db.connect() as writer:
        writer.execute("INSERT INTO settings VALUES(?, ?)", ("version", "1"))
        writer.commit()
        writer.execute("UPDATE settings SET value=? WHERE key=?", ("2", "version"))
        db.backup(tmp_path / "snapshot.db")
    assert db.get_setting("version") == 2
    assert (
        Database(tmp_path / "snapshot.db", initialize=False).get_setting("version") == 1
    )


def test_readiness_distinguishes_database_failure_from_liveness(tmp_path):
    config = Settings(
        environment="test", database_path=tmp_path / "api.db", jobs_enabled=False
    )
    app = create_app(settings=config)
    with TestClient(app) as client:
        assert client.get("/api/health/live").status_code == 200
        assert client.get("/api/health/ready").status_code == 200
        with app.state.db.connect() as conn:
            conn.execute("DROP TABLE entries")
        assert client.get("/api/health/live").status_code == 200
        for route in ("/api/health", "/api/health/ready"):
            response = client.get(route)
            assert response.status_code == 503
            assert response.json()["ok"] is False
            assert str(tmp_path) not in response.text
            assert "entries" not in response.text
    assert not app.state.ready
    assert app.state.bot.client.is_closed


def test_startup_failure_closes_bot_and_does_not_report_ready(tmp_path, monkeypatch):
    def fail(_):
        raise RuntimeError("scheduler unavailable")

    monkeypatch.setattr("backend.app.main.AsyncIOScheduler.start", fail)
    config = Settings(database_path=tmp_path / "api.db", jobs_enabled=True)
    app = create_app(settings=config)
    with pytest.raises(RuntimeError, match="scheduler unavailable"):
        with TestClient(app):
            pass
    assert not app.state.ready
    assert app.state.bot.client.is_closed


def test_scheduler_lifecycle_does_not_leave_resources_open(tmp_path):
    app = create_app(settings=Settings(database_path=tmp_path / "jobs.db"))
    # A new lifespan must own a new scheduler/client, not retain a closed event loop.
    for _ in range(2):
        with TestClient(app) as client:
            assert client.get("/api/health/ready").json()["scheduler"] is True
            assert not app.state.bot.client.is_closed
        assert not app.state.ready
        assert app.state.bot.client.is_closed

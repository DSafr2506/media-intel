import json
import os
import sqlite3
from contextlib import contextmanager, closing
from pathlib import Path
from .migrations import migrate, validate_history, validate_tables


class Database:
    def __init__(self, path, *, initialize=True):
        self.path = str(path)
        if not initialize:
            self.check_ready()
            return
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            migrate(db)

    @contextmanager
    def connect(self):
        # sqlite3's transaction context does not close its connection.
        with closing(sqlite3.connect(self.path, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    @contextmanager
    def read_only(self):
        uri = Path(self.path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            yield db

    def check_ready(self):
        # A probe must not recreate a removed database or perform a migration.
        with self.read_only() as db:
            validate_history(db)
            validate_tables(db)

    def backup(self, destination):
        """Consistent SQLite backup including committed WAL data, no overwrite."""
        destination = Path(destination).resolve()
        if destination == Path(self.path).resolve():
            raise ValueError("Backup destination must differ from the live database")
        # Exclusive creation also protects existing backups from replacement.
        fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        try:
            with (
                self.read_only() as source,
                closing(sqlite3.connect(destination)) as target,
            ):
                source.backup(target)
                if target.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise RuntimeError("Backup integrity check failed")
                validate_history(target)
                validate_tables(target)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
        return destination

    def rows(self, table):
        if table not in {"entries", "sources", "subscribers"}:
            raise ValueError("Unsupported table")
        with self.connect() as db:
            return [
                json.loads(row["payload"])
                for row in db.execute(f"SELECT payload FROM {table}")
            ]

    def put(self, table, key, payload):
        if table not in {"entries", "sources", "subscribers"}:
            raise ValueError("Unsupported table")
        column = "chat_id" if table == "subscribers" else "id"
        with self.connect() as db:
            db.execute(
                f"INSERT INTO {table}({column},payload) VALUES(?,?) ON CONFLICT({column}) DO UPDATE SET payload=excluded.payload",
                (str(key), json.dumps(payload, ensure_ascii=False)),
            )

    def get_setting(self, key, default=None):
        with self.connect() as db:
            row = db.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            ).fetchone()
        return json.loads(row["value"]) if row else default

    def setting(self, key, value):
        with self.connect() as db:
            db.execute(
                "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )

"""Baseline migration for the existing local database; no destructive DDL."""

import hashlib

STATEMENTS = (
    "CREATE TABLE IF NOT EXISTS entries(id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS subscribers(chat_id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    """CREATE TABLE IF NOT EXISTS outbox(
        id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, payload TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER DEFAULT 0,
        retry_at TEXT, message_id INTEGER, error TEXT, created_at TEXT NOT NULL)""",
)
BASELINE_CHECKSUM = hashlib.sha256("\n".join(STATEMENTS).encode()).hexdigest()
SCHEMA_VERSION = 1
REQUIRED_COLUMNS = {
    "entries": ("id", "payload"),
    "sources": ("id", "payload"),
    "subscribers": ("chat_id", "payload"),
    "settings": ("key", "value"),
    "outbox": (
        "id",
        "chat_id",
        "payload",
        "status",
        "attempts",
        "retry_at",
        "message_id",
        "error",
        "created_at",
    ),
}
REQUIRED_NOT_NULL = {
    "entries": ("payload",),
    "sources": ("payload",),
    "subscribers": ("payload",),
    "settings": ("value",),
    "outbox": ("chat_id", "payload", "status", "created_at"),
}


class SchemaError(RuntimeError):
    pass


def validate_tables(connection):
    for table, columns in REQUIRED_COLUMNS.items():
        # All identifiers are code-owned constants, never input.
        present = {
            row[1]: row for row in connection.execute(f"PRAGMA table_info({table})")
        }
        if (
            not set(columns) <= present.keys()
            or present[columns[0]][5] != 1
            or any(not present[column][3] for column in REQUIRED_NOT_NULL[table])
        ):
            raise SchemaError(
                "Database schema is incompatible; restore or migrate before starting"
            )


def validate_history(connection):
    history = [
        (r[0], r[1])
        for r in connection.execute(
            "SELECT version, checksum FROM schema_migrations ORDER BY version"
        )
    ]
    if history != [(SCHEMA_VERSION, BASELINE_CHECKSUM)]:
        raise SchemaError("Unknown or modified database migration; refusing to run")


def migrate(connection):
    # execute(), not executescript(): keep DDL and adoption in one transaction.
    connection.execute("BEGIN IMMEDIATE")
    connection.execute("""CREATE TABLE IF NOT EXISTS schema_migrations(
        version INTEGER PRIMARY KEY, checksum TEXT NOT NULL,
        applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    history = connection.execute("SELECT version FROM schema_migrations").fetchall()
    if history:
        validate_history(connection)
    else:
        for statement in STATEMENTS:
            connection.execute(statement)
        validate_tables(connection)
        connection.execute(
            "INSERT INTO schema_migrations(version, checksum) VALUES(?, ?)",
            (SCHEMA_VERSION, BASELINE_CHECKSUM),
        )
    validate_tables(connection)

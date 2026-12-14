import argparse
import getpass
import json
from pathlib import Path
from alembic import command
from alembic.config import Config as AlembicConfig
from .config import Config
from .storage import Storage


def migrate(storage):
    cfg = AlembicConfig()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "alembic"))
    with storage.engine.begin() as conn:
        if storage.postgres:
            from sqlalchemy import text

            conn.execute(text("SELECT pg_advisory_xact_lock(20261210)"))
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")


def import_legacy(storage, source):
    import sqlite3
    from contextlib import closing
    from backend.app.migrations import (
        validate_tables,
        validate_history,
        REQUIRED_COLUMNS,
    )

    tables = ("entries", "sources", "subscribers", "settings", "outbox")
    with closing(
        sqlite3.connect(Path(source).resolve().as_uri() + "?mode=ro", uri=True)
    ) as conn:
        conn.execute("BEGIN")
        validate_tables(conn)
        if conn.execute(
            "SELECT name FROM sqlite_master WHERE name='schema_migrations'"
        ).fetchone():
            validate_history(conn)
        snapshots = {
            t: [
                dict(zip([c[0] for c in cursor.description], row))
                for row in cursor.fetchall()
            ]
            for t in tables
            for cursor in [
                conn.execute(f"SELECT {','.join(REQUIRED_COLUMNS[t])} FROM {t}")
            ]
        }
    with storage.connect() as conn:
        storage.lock(conn)
        if any(
            conn.execute(f"SELECT COUNT(*) n FROM {t}").fetchone()["n"] for t in tables
        ):
            raise ValueError(
                "Import requires empty catalog, settings, subscriptions and outbox"
            )
        for table, rows in snapshots.items():
            for row in rows:
                columns = list(row)
                conn.execute(
                    f"INSERT INTO {table}({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
                    tuple(row.values()),
                )
            actual = conn.execute(
                f"SELECT {','.join(rows[0])} FROM {table}"
                if rows
                else f"SELECT * FROM {table}"
            ).fetchall()
            key = (
                "key"
                if table == "settings"
                else "chat_id"
                if table == "subscribers"
                else "id"
            )
            if sorted([dict(r) for r in actual], key=lambda r: r[key]) != sorted(
                rows, key=lambda r: r[key]
            ):
                raise RuntimeError("Import validation failed")
    return {table: len(rows) for table, rows in snapshots.items()}


def main():
    parser = argparse.ArgumentParser(description="Media Intel service administration")
    parser.add_argument(
        "action",
        choices=["migrate", "create-admin", "import-legacy", "seed-registry", "check"],
    )
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    config = Config.from_env()
    storage = Storage(config.database_url.get_secret_value())
    try:
        if args.action == "migrate":
            migrate(storage)
        elif args.action == "check":
            storage.ready()
        elif args.action == "create-admin":
            from .identity import Identity

            identity = Identity(storage, config)
            email, name = input("Email: "), input("Имя: ")
            password = getpass.getpass("Пароль (12–128 символов): ")
            if password != getpass.getpass("Повторите пароль: "):
                raise ValueError("Passwords do not match")
            identity.create_admin(email, password, name)
        elif args.action == "import-legacy":
            if not args.source:
                parser.error("--source is required")
            print(json.dumps(import_legacy(storage, args.source)))
        elif args.action == "seed-registry":
            from .registry import seed_registry

            print(json.dumps(seed_registry(storage)))
        print("Completed.")
    finally:
        storage.close()


if __name__ == "__main__":
    main()

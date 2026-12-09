"""Transactional storage shared by the API, collector and existing bot."""

import json
from contextlib import contextmanager
from contextvars import ContextVar
from collections.abc import Mapping
from sqlalchemy import create_engine, text


class Row(Mapping):
    def __init__(self, row):
        self.data = dict(row._mapping)

    def __getitem__(self, key):
        return list(self.data.values())[key] if isinstance(key, int) else self.data[key]

    def __iter__(self):
        return iter(self.data)

    def __len__(self):
        return len(self.data)


class Result:
    def __init__(self, result):
        self.result = result
        self.rowcount = result.rowcount

    def fetchone(self):
        row = self.result.fetchone()
        return Row(row) if row is not None else None

    def fetchall(self):
        return [Row(row) for row in self.result.fetchall()]

    def __iter__(self):
        return (Row(row) for row in self.result)


class Connection:
    def __init__(self, connection):
        self.raw = connection

    def execute(self, sql, params=()):
        if isinstance(params, dict):
            return Result(self.raw.execute(text(sql), params))
        values = {f"p{i}": value for i, value in enumerate(params)}
        parts = sql.split("?")
        if len(parts) != len(params) + 1:
            raise ValueError("SQL parameter mismatch")
        sql = "".join(
            part + (f":p{i}" if i < len(params) else "") for i, part in enumerate(parts)
        )
        if sql.startswith("INSERT OR IGNORE INTO "):
            sql = (
                sql.replace("INSERT OR IGNORE INTO ", "INSERT INTO ", 1)
                + " ON CONFLICT DO NOTHING"
            )
        return Result(self.raw.execute(text(sql), values))


class Storage:
    def __init__(self, url):
        self.engine = create_engine(url, pool_pre_ping=True, hide_parameters=True)
        self.current = ContextVar(f"transaction-{id(self)}", default=None)
        self.postgres = self.engine.dialect.name == "postgresql"

    @contextmanager
    def connect(self):
        active = self.current.get()
        if active is not None:
            yield active
            return
        with self.engine.begin() as raw:
            if not self.postgres:
                raw.exec_driver_sql("PRAGMA foreign_keys=ON")
            conn = Connection(raw)
            token = self.current.set(conn)
            try:
                yield conn
            finally:
                self.current.reset(token)

    def lock(self, conn, key=20261209):
        if self.postgres:
            conn.execute("SELECT pg_advisory_xact_lock(?)", (key,))
        else:
            # SQLite is an isolated test adapter, not production storage.
            conn.execute("UPDATE service_lock SET value=value WHERE id=1")

    def next_version(self, conn):
        return conn.execute(
            "UPDATE service_lock SET value=value+1 WHERE id=1 RETURNING value"
        ).fetchone()[0]

    def rows(self, table):
        if table not in {"entries", "sources", "subscribers"}:
            raise ValueError("Unsupported table")
        with self.connect() as conn:
            return [
                json.loads(row["payload"])
                for row in conn.execute(f"SELECT payload FROM {table}")
            ]

    def put(self, table, key, payload):
        if table not in {"entries", "sources", "subscribers"}:
            raise ValueError("Unsupported table")
        column = "chat_id" if table == "subscribers" else "id"
        with self.connect() as conn:
            if table == "entries":
                value = self.next_version(conn)
                conn.execute(
                    "INSERT INTO entries(id,payload,revision) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,revision=excluded.revision",
                    (str(key), json.dumps(payload, ensure_ascii=False), value),
                )
                return
            conn.execute(
                f"INSERT INTO {table}({column},payload) VALUES(?,?) ON CONFLICT({column}) DO UPDATE SET payload=excluded.payload",
                (str(key), json.dumps(payload, ensure_ascii=False)),
            )

    def get_setting(self, key, default=None):
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key=?", (key,)
            ).fetchone()
            return json.loads(row["value"]) if row else default

    def setting(self, key, value):
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    def ready(self):
        with self.connect() as conn:
            if [
                r[0] for r in conn.execute("SELECT version_num FROM alembic_version")
            ] != ["0001"]:
                raise RuntimeError("Database migration required")
            from sqlalchemy import select
            from .schema import metadata

            for table in metadata.sorted_tables:
                conn.raw.execute(select(table).limit(0))
            if not conn.execute("SELECT value FROM service_lock WHERE id=1").fetchone():
                raise RuntimeError("Database initialization required")

    def close(self):
        self.engine.dispose()

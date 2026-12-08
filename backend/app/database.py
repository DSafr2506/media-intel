import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Database:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS entries(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sources(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS subscribers(chat_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS outbox(
                    id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, payload TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER DEFAULT 0,
                    retry_at TEXT, message_id INTEGER, error TEXT, created_at TEXT NOT NULL);
            ''')

    @contextmanager
    def connect(self):
        with sqlite3.connect(self.path, timeout=15) as db:
            db.row_factory = sqlite3.Row
            yield db

    def rows(self, table):
        assert table in {'entries', 'sources', 'subscribers'}
        with self.connect() as db:
            return [json.loads(row['payload']) for row in db.execute(f'SELECT payload FROM {table}')]

    def put(self, table, key, payload):
        assert table in {'entries', 'sources', 'subscribers'}
        column = 'chat_id' if table == 'subscribers' else 'id'
        with self.connect() as db:
            db.execute(f'INSERT INTO {table}({column},payload) VALUES(?,?) ON CONFLICT({column}) DO UPDATE SET payload=excluded.payload', (str(key), json.dumps(payload, ensure_ascii=False)))

    def get_setting(self, key, default=None):
        with self.connect() as db:
            row = db.execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
        return json.loads(row['value']) if row else default

    def setting(self, key, value):
        with self.connect() as db:
            db.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, json.dumps(value, ensure_ascii=False)))

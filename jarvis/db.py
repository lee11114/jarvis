import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'general',
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email TEXT, phone TEXT, notes TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,                 -- email (sms, call arrive in milestone 2)
    to_name TEXT, to_addr TEXT NOT NULL,
    subject TEXT, body TEXT NOT NULL,
    send_at TEXT,                       -- UTC ISO; NULL = as soon as approved
    status TEXT NOT NULL,               -- pending|approved|sending|sent|failed|rejected
    result TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT, executed_at TEXT,
    ext_id TEXT,                        -- Twilio call/message id (DRYRUN-n for simulated calls)
    call_status TEXT, call_started TEXT, call_ended TEXT, duration INTEGER,
    meta TEXT                           -- JSON: for calls, the facts the AI may share and the time limit
);
CREATE TABLE IF NOT EXISTS call_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id INTEGER NOT NULL, t REAL, speaker TEXT NOT NULL, text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_call_events ON call_events(action_id);
CREATE INDEX IF NOT EXISTS idx_actions_due ON actions(status, send_at);
CREATE TABLE IF NOT EXISTS lessons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL, summary TEXT NOT NULL, source_url TEXT NOT NULL, source_title TEXT,
    status TEXT NOT NULL DEFAULT 'pending',      -- pending|accepted|rejected: the master decides
    created_at TEXT NOT NULL, decided_at TEXT
);
CREATE TABLE IF NOT EXISTS places (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query TEXT NOT NULL, name TEXT NOT NULL, lat REAL, lon REAL, data TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, event TEXT NOT NULL, detail TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def db():
    conn = sqlite3.connect(settings.db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with db() as c:
        c.executescript(SCHEMA)
        have = {r["name"] for r in c.execute("PRAGMA table_info(actions)")}
        for col, typ in ("ext_id", "TEXT"), ("call_status", "TEXT"), ("call_started", "TEXT"), ("call_ended", "TEXT"), ("duration", "INTEGER"), ("meta", "TEXT"):
            if col not in have:
                c.execute(f"ALTER TABLE actions ADD COLUMN {col} {typ}")


def log(event: str, detail: str = "") -> None:
    with db() as c:
        c.execute("INSERT INTO log(ts,event,detail) VALUES (?,?,?)", (now_iso(), event, detail))

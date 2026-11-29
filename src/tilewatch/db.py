"""SQLite store: fetches, tile index snapshots, file observations and events."""
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS fetches (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    ok INTEGER NOT NULL DEFAULT 0,
    error TEXT
);
CREATE TABLE IF NOT EXISTS tiles (
    fetch_id INTEGER NOT NULL REFERENCES fetches(id),
    name TEXT NOT NULL,
    outline TEXT NOT NULL,
    skp_url TEXT NOT NULL,
    dwg_url TEXT NOT NULL,
    PRIMARY KEY (fetch_id, name)
);
CREATE TABLE IF NOT EXISTS file_obs (
    fetch_id INTEGER NOT NULL REFERENCES fetches(id),
    tile TEXT NOT NULL,
    format TEXT NOT NULL CHECK (format IN ('skp', 'dwg')),
    folder_year INTEGER,
    url TEXT NOT NULL,
    status INTEGER,
    present INTEGER NOT NULL,
    last_modified TEXT,
    size INTEGER,
    etag TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS file_obs_tile ON file_obs (tile, format, folder_year);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    before TEXT,
    after TEXT,
    note TEXT NOT NULL DEFAULT ''
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    """Open the store, creating the schema on first use. ':memory:' works for tests."""
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return conn

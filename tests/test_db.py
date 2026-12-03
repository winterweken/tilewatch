import sqlite3

from tilewatch import db

TABLES = {"fetches", "tiles", "file_obs", "events", "releases", "pairs", "pair_tiles", "applications", "lot_files",
          "pair_changes", "permits", "permit_labels", "address_files"}


def _tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_connect_creates_schema(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    assert TABLES <= _tables(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 4


def test_connect_is_idempotent(tmp_path):
    db.connect(tmp_path / "t.db").close()
    conn = db.connect(tmp_path / "t.db")
    assert TABLES <= _tables(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 4


V1_SCHEMA = """
CREATE TABLE fetches (id INTEGER PRIMARY KEY, source TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
    ok INTEGER NOT NULL DEFAULT 0, error TEXT);
CREATE TABLE events (id INTEGER PRIMARY KEY, at TEXT NOT NULL, kind TEXT NOT NULL, subject TEXT NOT NULL,
    before TEXT, after TEXT, note TEXT NOT NULL DEFAULT '');
INSERT INTO events (at, kind, subject) VALUES ('2026-11-29T09:00:00Z', 'tracking_started', 'tilewatch');
PRAGMA user_version = 1;
"""


def test_v1_database_migrates(tmp_path):
    old = sqlite3.connect(tmp_path / "t.db")
    old.executescript(V1_SCHEMA)
    old.close()
    conn = db.connect(tmp_path / "t.db")
    assert {"releases", "pairs", "pair_tiles"} <= _tables(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 4
    assert conn.execute("SELECT kind FROM events").fetchone()[0] == "tracking_started"


def test_v2_database_migrates(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    conn.execute("DROP TABLE applications")
    conn.execute("DROP TABLE lot_files")
    conn.execute("DROP TABLE pair_changes")
    conn.execute("PRAGMA user_version = 2")
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert {"applications", "lot_files", "pair_changes"} <= _tables(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 4


def test_v3_database_migrates(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    for t in ("permits", "permit_labels", "address_files"):
        conn.execute(f"DROP TABLE {t}")
    conn.execute("PRAGMA user_version = 3")
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert TABLES <= _tables(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 4

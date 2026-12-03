"""SQLite store: fetches, tile index snapshots, file observations and events."""
import sqlite3
from pathlib import Path

SCHEMA_VERSION = 4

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
-- v2: massing releases and the footprint comparison of consecutive ones (additive: v1 files gain these tables).
CREATE TABLE IF NOT EXISTS releases (
    year TEXT PRIMARY KEY,
    published TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    url TEXT NOT NULL,
    ckan_last_modified TEXT NOT NULL,
    size INTEGER,
    listed INTEGER NOT NULL DEFAULT 1,
    first_seen TEXT NOT NULL,
    file_version TEXT,
    file_sha256 TEXT,
    polygons INTEGER
);
CREATE TABLE IF NOT EXISTS pairs (
    old TEXT NOT NULL,
    new TEXT NOT NULL,
    method INTEGER NOT NULL,
    old_sha256 TEXT NOT NULL,
    new_sha256 TEXT NOT NULL,
    tiles_hash TEXT NOT NULL,
    computed_at TEXT NOT NULL,
    PRIMARY KEY (old, new)
);
CREATE TABLE IF NOT EXISTS pair_tiles (
    old TEXT NOT NULL,
    new TEXT NOT NULL,
    tile TEXT NOT NULL,
    polygons_old INTEGER NOT NULL,
    polygons_new INTEGER NOT NULL,
    same INTEGER NOT NULL,
    reshaped INTEGER NOT NULL,
    added INTEGER NOT NULL,
    removed INTEGER NOT NULL,
    height_changed INTEGER NOT NULL,
    max_zeroed INTEGER NOT NULL,
    src_relabel INTEGER NOT NULL,
    surf_zeroed INTEGER NOT NULL,
    msl_zeroed INTEGER NOT NULL,
    PRIMARY KEY (old, new, tile),
    FOREIGN KEY (old, new) REFERENCES pairs (old, new) ON DELETE CASCADE
);
-- v3: development applications, the property-lot file, and each pair's changed footprints (additive).
CREATE TABLE IF NOT EXISTS applications (
    rsn INTEGER PRIMARY KEY,
    record TEXT NOT NULL,
    status_group TEXT NOT NULL,
    listed INTEGER NOT NULL DEFAULT 1,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lot_files (
    id INTEGER PRIMARY KEY,
    ckan_last_modified TEXT NOT NULL,
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    downloaded_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pair_changes (
    old TEXT NOT NULL,
    new TEXT NOT NULL,
    class TEXT NOT NULL CHECK (class IN ('added', 'reshaped', 'removed')),
    geom BLOB NOT NULL,
    FOREIGN KEY (old, new) REFERENCES pairs (old, new) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS pair_changes_pair ON pair_changes (old, new);
-- v4: building permits (base record per permit number), the work labels the City uses, the address point file.
CREATE TABLE IF NOT EXISTS permits (
    number TEXT PRIMARY KEY,
    record TEXT NOT NULL,
    stage TEXT,
    built_once INTEGER NOT NULL DEFAULT 0,
    in_release TEXT,
    listed INTEGER NOT NULL DEFAULT 1,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS permit_labels (
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    PRIMARY KEY (kind, value)
);
CREATE TABLE IF NOT EXISTS address_files (
    id INTEGER PRIMARY KEY,
    ckan_last_modified TEXT NOT NULL,
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    downloaded_at TEXT NOT NULL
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

from tilewatch import db

TABLES = {"fetches", "tiles", "file_obs", "events"}


def _tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def test_connect_creates_schema(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    assert TABLES <= _tables(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1


def test_connect_is_idempotent(tmp_path):
    db.connect(tmp_path / "t.db").close()
    conn = db.connect(tmp_path / "t.db")
    assert TABLES <= _tables(conn)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1

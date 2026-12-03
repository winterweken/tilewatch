"""tilewatch run | backfill | export. One run at a time per state folder."""
import argparse
import fcntl
import sys
from datetime import UTC, datetime
from pathlib import Path

from tilewatch import db
from tilewatch.config import Paths
from tilewatch.export import export
from tilewatch.massing_tiles import build_massing
from tilewatch.observe import backfill, run_observe
from tilewatch.release_watch import run_releases
from tilewatch.sources.massing import fetch_releases
from tilewatch.sources.tile_files import head_many, make_client
from tilewatch.sources.tile_index import fetch_index

LOCKED = 75


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tilewatch")
    sub = p.add_subparsers(dest="command", required=True)
    for name, needs_out in (("run", True), ("backfill", False), ("export", True)):
        s = sub.add_parser(name)
        s.add_argument("--home", required=True, type=Path, help="state folder (database, lock)")
        if needs_out:
            s.add_argument("--out", required=True, type=Path, help="folder the site's data files go to")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    paths = Paths(args.home)
    paths.home.mkdir(parents=True, exist_ok=True)
    with open(paths.lock, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("another tilewatch run is in progress", file=sys.stderr)
            return LOCKED
        conn = db.connect(paths.db)
        now = datetime.now(UTC).replace(microsecond=0)
        with make_client() as client:
            if args.command == "run":
                r = run_observe(conn, client, now, fetch_index_fn=fetch_index, head_many_fn=head_many)
                print(f"index {'ok' if r.index_ok else 'UNAVAILABLE'}; files ok {r.files_ok}, "
                      f"errors {r.files_error}; {r.events} events")
                try:
                    rr = run_releases(conn, client, now, paths.raw / "massing", fetch_fn=fetch_releases)
                except Exception as e:  # noqa: BLE001 — the export and the site build must still run tonight
                    print("releases FAILED: crashed")
                    print(f"tilewatch: releases: {type(e).__name__}: {e}", file=sys.stderr)
                else:
                    print(f"releases {'ok' if rr.ok else 'FAILED'}: {rr.published} new, {rr.replaced} replaced, "
                          f"{rr.downloaded} downloaded, {rr.pairs_computed} pairs")
                    if rr.error:
                        print(f"tilewatch: releases: {rr.error}", file=sys.stderr)
                try:
                    mr = build_massing(conn, paths.raw / "massing", args.out, now)
                except Exception as e:  # noqa: BLE001 — the export and the site build must still run tonight
                    print("massing FAILED: crashed")
                    print(f"tilewatch: massing: {type(e).__name__}: {e}", file=sys.stderr)
                else:
                    print(f"massing {mr.status}: {mr.year or '-'}")
                    if mr.error:
                        print(f"tilewatch: massing: {mr.error}", file=sys.stderr)
            elif args.command == "backfill":
                n = backfill(conn, client, now, head_many_fn=head_many)
                print(f"backfill: {n} files checked")
        if args.command in ("run", "export"):
            export(conn, args.out, now)
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

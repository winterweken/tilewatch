"""tilewatch run | backfill | export. One run at a time per state folder."""
import argparse
import fcntl
import sys
from datetime import UTC, datetime
from pathlib import Path

from tilewatch import db
from tilewatch.config import Paths
from tilewatch.developments.build import build_developments
from tilewatch.developments.permit_store import run_permits, watch_labels
from tilewatch.developments.store import run_applications
from tilewatch.dwellings import build_dwellings, fetch_values
from tilewatch.export import export
from tilewatch.massing_tiles import build_massing
from tilewatch.observe import backfill, run_observe
from tilewatch.release_watch import run_releases
from tilewatch.sources.address_points import current_address_path, refresh_address_points
from tilewatch.sources.lots import current_lots_path, refresh_lots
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


def _step(name: str, run, line) -> None:
    """One nightly step in its own try: a crash prints one line and the run goes on to the export."""
    try:
        r = run()
    except Exception as e:  # noqa: BLE001 — the export and the site build must still run tonight
        print(f"{name} FAILED: crashed")
        print(f"tilewatch: {name}: {type(e).__name__}: {e}", file=sys.stderr)
        return
    print(line(r))
    if getattr(r, "error", None):
        print(f"tilewatch: {name}: {r.error}", file=sys.stderr)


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
                _step("massing", lambda: build_massing(conn, paths.raw / "massing", args.out, now),
                      lambda r: f"massing {r.status}: {r.year or '-'}")
                _step("applications", lambda: run_applications(conn, client, now),
                      lambda r: f"applications {'ok' if r.ok else 'FAILED'}: {r.applications} rows, {r.events} events")
                _step("permits", lambda: run_permits(conn, client, now),
                      lambda r: f"permits {'ok' if r.ok else 'FAILED'}: {r.permits} permits, {r.events} events")
                _step("permit labels", lambda: watch_labels(conn, client, now),
                      lambda r: f"permit labels: {len(r)} new unknown" + (f" ({', '.join(r)})" if r else ""))
                _step("address points",
                      lambda: refresh_address_points(conn, client, now, paths.raw / "address_points"),
                      lambda r: f"address points {r.status}")
                _step("lots", lambda: refresh_lots(conn, client, now, paths.raw / "lots"), lambda r: f"lots {r.status}")
                _step("developments",
                      lambda: build_developments(conn, current_lots_path(conn), current_address_path(conn), paths.home,
                                                 args.out, now),
                      lambda r: f"developments {r.status}: {r.sites} sites")
                _step("dwellings",
                      lambda: build_dwellings(args.out, paths.raw, now, fetch_fn=lambda: fetch_values(client)),
                      lambda r: f"dwellings {r.status}: {r.with_value} of {r.areas} areas")
            elif args.command == "backfill":
                n = backfill(conn, client, now, head_many_fn=head_many)
                print(f"backfill: {n} files checked")
        if args.command in ("run", "export"):
            export(conn, args.out, now)
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env bash
# Nightly: watch, export, build into a new folder, then switch the live symlink. A failure leaves the old site up.
set -euo pipefail

APP=/opt/tilewatch
STATE=/var/lib/tilewatch
SITE=/srv/tilewatch
ID=$(date -u +%Y%m%dT%H%M%SZ)

cd "$APP"
uv run --frozen --no-dev tilewatch run --home "$STATE" --out "$APP/web/public/data"
npm --prefix web run build -- --outDir "$SITE/builds/$ID"

ln -sfn "$SITE/builds/$ID" "$SITE/current.tmp"
mv -T "$SITE/current.tmp" "$SITE/current"

# Keep the newest five builds.
find "$SITE/builds" -mindepth 1 -maxdepth 1 -type d -printf '%f\n' | sort -r | tail -n +6 \
  | while read -r old; do rm -rf -- "${SITE:?}/builds/$old"; done

# Nightly copy of the history database, keep fourteen.
mkdir -p "$STATE/backups"
sqlite3 "$STATE/tilewatch.db" ".backup '$STATE/backups/tilewatch-$(date -u +%F).db'"
find "$STATE/backups" -name 'tilewatch-*.db' -printf '%f\n' | sort -r | tail -n +15 \
  | while read -r old; do rm -f -- "$STATE/backups/$old"; done

echo "tilewatch: build $ID is live"

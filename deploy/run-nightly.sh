#!/usr/bin/env bash
# Nightly, as the unprivileged tilewatch user: watch, export, build into a new folder under /srv/tilewatch/builds.
# The code in /opt/tilewatch is root-owned and read-only here; everything this writes lives in /var/lib/tilewatch
# or in the new build folder. publish.sh (run by systemd as root afterwards) checks the build and makes it live.
set -euo pipefail

APP=/opt/tilewatch
STATE=/var/lib/tilewatch
WORK=$STATE/web
BUILDS=/srv/tilewatch/builds
ID=$(date -u +%Y%m%dT%H%M%SZ)
export UV_PROJECT_ENVIRONMENT=$STATE/venv

# 1. The pipeline, from the read-only checkout, with its virtualenv in the state folder.
uv run --project "$APP" --frozen --no-dev tilewatch run --home "$STATE" --out "$WORK/public/data"

# 2. A writable copy of the site source; dependencies reinstalled only when the lockfile changes.
mkdir -p "$WORK"
rsync -a --delete --exclude node_modules --exclude public/data --exclude dist --exclude .astro \
  --exclude public/basemap.pmtiles "$APP/web/" "$WORK/"
LOCK_SUM=$(sha256sum "$WORK/package-lock.json" | cut -d' ' -f1)
if [[ ! -d "$WORK/node_modules" || "$(cat "$WORK/.lock-sum" 2>/dev/null)" != "$LOCK_SUM" ]]; then
  npm --prefix "$WORK" ci --no-audit --no-fund
  echo "$LOCK_SUM" > "$WORK/.lock-sum"
fi

# 3. Build into a fresh folder and hand its name to publish.sh. Earlier builds here were either moved out by
#    publish.sh or never published, so they are cleared first.
find "$BUILDS" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
npm --prefix "$WORK" run build -- --outDir "$BUILDS/$ID"
echo "$ID" > "$STATE/pending-build"

# 4. Nightly copy of the history database, keep fourteen.
mkdir -p "$STATE/backups"
sqlite3 "$STATE/tilewatch.db" ".backup '$STATE/backups/tilewatch-$(date -u +%F).db'"
find "$STATE/backups" -name 'tilewatch-*.db' -printf '%f\n' | sort -r | tail -n +15 \
  | while read -r old; do rm -f -- "$STATE/backups/$old"; done

echo "tilewatch: build $ID ready"

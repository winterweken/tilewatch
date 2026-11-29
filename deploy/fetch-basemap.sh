#!/usr/bin/env bash
# Extract a Toronto basemap from the newest Protomaps planet build into /srv/tilewatch/static/basemap.pmtiles.
# Run as the tilewatch user. Re-run every few months to refresh streets.
set -euo pipefail

PMTILES_VERSION=1.31.2
OUT=/srv/tilewatch/static/basemap.pmtiles
BBOX=-79.65,43.57,-79.10,43.87
BIN=/usr/local/bin/pmtiles

if ! command -v pmtiles >/dev/null 2>&1; then
  echo "pmtiles CLI missing: as root, install go-pmtiles $PMTILES_VERSION to $BIN:" >&2
  echo "  curl -fsSL https://github.com/protomaps/go-pmtiles/releases/download/v$PMTILES_VERSION/go-pmtiles_${PMTILES_VERSION}_Linux_x86_64.tar.gz | tar -xz -C /usr/local/bin pmtiles" >&2
  exit 1
fi

BUILD=$(curl -fsSL https://build-metadata.protomaps.dev/builds.json \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)[-1]["key"])')
echo "extracting Toronto from $BUILD"
pmtiles extract "https://build.protomaps.com/$BUILD" "$OUT.new" --bbox="$BBOX" --maxzoom=15
mv -f "$OUT.new" "$OUT"
ls -l "$OUT"

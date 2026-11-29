#!/usr/bin/env bash
# Runs as root after run-nightly.sh (ExecStartPost=+). Checks the build the tilewatch user made, takes it over so
# that user can no longer change it, and points /srv/tilewatch/current at it. Caddy only ever serves root-owned
# builds with no symlinks in them.
set -euo pipefail

STATE=/var/lib/tilewatch
SITE=/srv/tilewatch
BUILDS=$SITE/builds

ID=$(head -c 64 "$STATE/pending-build" 2>/dev/null || true)
[[ "$ID" =~ ^[0-9]{8}T[0-9]{6}Z$ ]] || { echo "publish: no valid pending build id" >&2; exit 1; }
BUILD=$BUILDS/$ID
[[ -d "$BUILD" && ! -L "$BUILD" ]] || { echo "publish: $BUILD is not a plain folder" >&2; exit 1; }
[[ -f "$BUILD/index.html" ]] || { echo "publish: $BUILD has no index.html" >&2; exit 1; }

# Take the build over: no links out of it, owned and writable by root only.
find "$BUILD" -type l -delete
chown -R root:root "$BUILD"
chmod -R u=rwX,go=rX "$BUILD"

ln -sfn "$BUILD" "$SITE/current.tmp"
mv -T "$SITE/current.tmp" "$SITE/current"
rm -f "$STATE/pending-build"

# Keep the newest five builds (anything else in builds/ is an unpublished or old one).
find "$BUILDS" -mindepth 1 -maxdepth 1 -printf '%f\n' | sort -r | tail -n +6 \
  | while read -r old; do rm -rf -- "${BUILDS:?}/$old"; done

echo "tilewatch: build $ID is live"

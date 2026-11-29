#!/usr/bin/env bash
# Runs as root after run-nightly.sh (ExecStartPost=+). The tilewatch user built the site in /srv/tilewatch/builds,
# which it can write. Root never works on a path the service can still change:
#   1. stop anything the service user left running;
#   2. move the build into staging/ (root-only, 700) before looking at it;
#   3. copy it, without symlinks, devices or ownership, into live/<id> (root-owned);
#   4. point current at it, and prune live/ by name, never touching the live build.
set -euo pipefail

STATE=/var/lib/tilewatch
SITE=/srv/tilewatch
BUILDS=$SITE/builds
STAGING=$SITE/staging
LIVE=$SITE/live
ID_RE='^[0-9]{8}T[0-9]{6}Z$'

pkill -KILL -u tilewatch 2>/dev/null || true

ID=$(head -c 64 "$STATE/pending-build" 2>/dev/null || true)
[[ "$ID" =~ $ID_RE ]] || { echo "publish: no valid pending build id" >&2; exit 1; }
rm -f "$STATE/pending-build"

install -d -o root -g root -m 700 "$STAGING"
install -d -o root -g root -m 755 "$LIVE"
rm -rf -- "${STAGING:?}/$ID"
mv -T -- "$BUILDS/$ID" "$STAGING/$ID"          # moves a symlink itself, never what it points to
[[ -d "$STAGING/$ID" && ! -L "$STAGING/$ID" ]] || { echo "publish: $ID is not a plain folder" >&2; rm -rf -- "${STAGING:?}/$ID"; exit 1; }
[[ -f "$STAGING/$ID/index.html" ]] || { echo "publish: $ID has no index.html" >&2; rm -rf -- "${STAGING:?}/$ID"; exit 1; }

# -r without -l/-D/-o/-g/-p: plain files and folders only, written fresh by root.
rsync -rt --no-links --chmod=D755,F644 -- "$STAGING/$ID/" "$LIVE/$ID/"
rm -rf -- "${STAGING:?}/$ID"

ln -sfn "$LIVE/$ID" "$SITE/current.tmp"
mv -T "$SITE/current.tmp" "$SITE/current"

# Keep the newest five published builds; only names that look like build ids, never the live one.
find "$LIVE" -mindepth 1 -maxdepth 1 -type d -regextype posix-extended -regex ".*/[0-9]{8}T[0-9]{6}Z" -printf '%f\n' \
  | sort -r | tail -n +6 | while read -r old; do
      [[ "$old" != "$ID" ]] && rm -rf -- "${LIVE:?}/$old"
    done

echo "tilewatch: build $ID is live"

#!/usr/bin/env bash
# Runs as root from tilewatch-publish.service, which systemd starts only after tilewatch.service has finished and
# its whole cgroup (every process the build started) is gone. The tilewatch user built the site in
# /srv/tilewatch/builds. Root never reads that tree itself:
#   1. refuse to go on if any tilewatch process is still alive;
#   2. move the build into staging/ (root's, so the service can no longer reach it by path);
#   3. copy it as the unprivileged twpublish user, without symlinks or devices, into incoming/<id>: even a race
#      inside the tree cannot make this copy read anything only root can read;
#   4. take the copy over (root-owned) and move it into live/<id>; point current at it; prune live/ by name.
set -euo pipefail

STATE=/var/lib/tilewatch
SITE=/srv/tilewatch
BUILDS=$SITE/builds
STAGING=$SITE/staging
INCOMING=$SITE/incoming
LIVE=$SITE/live
ID_RE='^[0-9]{8}T[0-9]{6}Z$'

pkill -KILL -u tilewatch 2>/dev/null || true
sleep 1
if pgrep -u tilewatch >/dev/null; then echo "publish: tilewatch processes still running, not publishing" >&2; exit 1; fi

ID=$(head -c 64 "$STATE/pending-build" 2>/dev/null || true)
[[ "$ID" =~ $ID_RE ]] || { echo "publish: no valid pending build id" >&2; exit 1; }
rm -f "$STATE/pending-build"

install -d -o root -g root -m 711 "$STAGING"
install -d -o root -g root -m 755 "$INCOMING" "$LIVE"
rm -rf -- "${STAGING:?}/$ID" "${INCOMING:?}/$ID"
mv -T -- "$BUILDS/$ID" "$STAGING/$ID"          # moves a symlink itself, never what it points to
[[ -d "$STAGING/$ID" && ! -L "$STAGING/$ID" ]] || { echo "publish: $ID is not a plain folder" >&2; rm -rf -- "${STAGING:?}/$ID"; exit 1; }

install -d -o twpublish -g twpublish -m 755 "$INCOMING/$ID"
# -r without -l/-D/-o/-g/-p: plain files and folders only.
setpriv --reuid=twpublish --regid=twpublish --clear-groups --inh-caps=-all --no-new-privs \
  rsync -rt --no-links --chmod=D755,F644 -- "$STAGING/$ID/" "$INCOMING/$ID/"
rm -rf -- "${STAGING:?}/$ID"
[[ -f "$INCOMING/$ID/index.html" ]] || { echo "publish: $ID has no index.html" >&2; rm -rf -- "${INCOMING:?}/$ID"; exit 1; }

find "$INCOMING/$ID" -type l -delete
chown -R -P root:root "$INCOMING/$ID"
mv -T -- "$INCOMING/$ID" "$LIVE/$ID"

ln -sfn "$LIVE/$ID" "$SITE/current.tmp"
mv -T "$SITE/current.tmp" "$SITE/current"

# Keep the newest five published builds; only names that look like build ids, never the live one.
find "$LIVE" -mindepth 1 -maxdepth 1 -type d -regextype posix-extended -regex ".*/[0-9]{8}T[0-9]{6}Z" -printf '%f\n' \
  | sort -r | tail -n +6 | while read -r old; do
      [[ "$old" != "$ID" ]] && rm -rf -- "${LIVE:?}/$old"
    done

echo "tilewatch: build $ID is live"

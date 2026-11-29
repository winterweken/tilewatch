#!/usr/bin/env bash
# Install or update Tilewatch from git. Run as root: deploy.sh [git-url]  (the URL is needed the first time).
# The checkout stays root-owned and read-only to the tilewatch user, so nothing installed from it below
# (unit files, Caddyfile) can have been changed by the service.
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 1; }
APP=/opt/tilewatch

if [[ ! -d "$APP/.git" ]]; then
  [[ $# -eq 1 ]] || { echo "first deploy: deploy.sh <git-url>" >&2; exit 1; }
  git clone "$1" "$APP"
else
  git -C "$APP" pull --ff-only
fi
chown -R root:root "$APP"
chmod -R u=rwX,go=rX "$APP"

install -m 644 "$APP/deploy/tilewatch.service" "$APP/deploy/tilewatch.timer" /etc/systemd/system/
install -m 644 "$APP/deploy/Caddyfile" /etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
systemctl reload caddy
systemctl daemon-reload
systemctl enable --now tilewatch.timer
echo "deployed $(git -C "$APP" rev-parse --short HEAD); next run: $(systemctl show tilewatch.timer -p NextElapseUSecRealtime --value)"

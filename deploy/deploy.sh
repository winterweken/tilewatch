#!/usr/bin/env bash
# Install or update Tilewatch from git. Run as root: deploy.sh [git-url]  (the URL is needed the first time).
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 1; }
APP=/opt/tilewatch
as_tw() { sudo -u tilewatch env HOME=/var/lib/tilewatch UV_CACHE_DIR=/var/lib/tilewatch/.cache/uv \
  npm_config_cache=/var/lib/tilewatch/.cache/npm "$@"; }

if [[ ! -d "$APP/.git" ]]; then
  [[ $# -eq 1 ]] || { echo "first deploy: deploy.sh <git-url>" >&2; exit 1; }
  as_tw git clone "$1" "$APP"
else
  as_tw git -C "$APP" pull --ff-only
fi

cd "$APP"
as_tw uv sync --frozen --no-dev
as_tw npm --prefix web ci

install -m 644 deploy/tilewatch.service deploy/tilewatch.timer /etc/systemd/system/
install -m 644 deploy/Caddyfile /etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
systemctl reload caddy
systemctl daemon-reload
systemctl enable --now tilewatch.timer
echo "deployed $(git -C "$APP" rev-parse --short HEAD); next run: $(systemctl show tilewatch.timer -p NextElapseUSecRealtime --value)"

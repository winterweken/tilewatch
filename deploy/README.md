# Running Tilewatch on the VPS

Debian 13, 4 GB RAM. Everything is static: a nightly job checks the City, rebuilds the site into a new folder and
switches a symlink. Caddy serves it with automatic HTTPS.

| Path | What |
|---|---|
| `/opt/tilewatch` | this repo (owned by `tilewatch`) |
| `/var/lib/tilewatch/tilewatch.db` | the history: the one thing to back up off the box |
| `/var/lib/tilewatch/backups/` | nightly copies, newest 14 |
| `/srv/tilewatch/builds/<id>` | the newest 5 site builds |
| `/srv/tilewatch/current` | symlink to the live build |
| `/srv/tilewatch/static/basemap.pmtiles` | the Toronto basemap |

## First time

1. **DNS** (Cloudflare, notdedyet.com): `A` record `tilewatch` → the VPS's IPv4, **DNS only** (grey cloud), so Caddy
   can get its certificate. Check: `dig +short tilewatch.notdedyet.com`.
2. **Server**: copy `deploy/setup-server.sh` over and run `sudo bash setup-server.sh`. It stops if anything already
   listens on 80/443.
3. **Code**: `sudo bash deploy.sh <git-url>` (a deploy key if the repo is private). It installs the units and the
   Caddyfile, and enables the 04:00 timer.
4. **Basemap**: install the `pmtiles` CLI as the script says, then `sudo -u tilewatch /opt/tilewatch/deploy/fetch-basemap.sh`.
5. **History, then the first run**:
   ```bash
   sudo -u tilewatch -H bash -c 'cd /opt/tilewatch && uv run --frozen --no-dev tilewatch run --home /var/lib/tilewatch --out web/public/data'
   sudo -u tilewatch -H bash -c 'cd /opt/tilewatch && uv run --frozen --no-dev tilewatch backfill --home /var/lib/tilewatch'
   sudo systemctl start tilewatch.service && journalctl -u tilewatch -n 20
   ```
6. Open https://tilewatch.notdedyet.com.

## Updates

`sudo bash /opt/tilewatch/deploy/deploy.sh`. The next timer run (or `systemctl start tilewatch.service`) rebuilds.

## Later: close SSH to the public

Install Tailscale (`curl -fsSL https://tailscale.com/install.sh | sh && tailscale up`). Check you can SSH over the
Tailscale address, then `ufw delete allow 22/tcp && ufw allow in on tailscale0 to any port 22`.

# Running Tilewatch on the VPS

Debian 13, 4 GB RAM. Everything is static: a nightly job checks the City, rebuilds the site into a new folder and
switches a symlink. Caddy serves it on localhost:80, and a Cloudflare Tunnel (`cloudflared`, on the same box) puts it
on the web with Cloudflare's certificate. No web port is open to the internet.

| Path | What |
|---|---|
| `/opt/tilewatch` | this repo, root-owned and read-only to the service |
| `/var/lib/tilewatch/` | the service's state: virtualenv, site working copy, database |
| `/var/lib/tilewatch/tilewatch.db` | the history: the one thing to back up off the box |
| `/var/lib/tilewatch/backups/` | nightly copies, newest 14 |
| `/srv/tilewatch/builds/` | where the service builds the next site (its only writable place under /srv) |
| `/srv/tilewatch/live/<id>` | root-owned copies of the newest 5 published builds |
| `/srv/tilewatch/current` | symlink to the live build, switched only by `publish.sh` (root) |
| `/srv/tilewatch/static/basemap.pmtiles` | the Toronto basemap (root-owned) |

The nightly `tilewatch.service` runs `run-nightly.sh` as `tilewatch` (it can write only `/var/lib/tilewatch` and
`/srv/tilewatch/builds`). When it succeeds and systemd has stopped all its processes, `tilewatch-publish.service`
runs `publish.sh` as root: it moves the build out of the service's reach, has the unprivileged `twpublish` user copy
it without symlinks, takes the copy over as root into `live/<id>` and switches `current`. Caddy only ever serves
root-owned files.

## First time

1. **Tunnel** (Cloudflare Zero Trust → Networks → Tunnels): run `cloudflared` on the VPS with the tunnel's token,
   then on the tunnel **Add route** → published application: `tilewatch` . `notdedyet.com` → `http://localhost:80`.
   That creates the DNS record; delete any older `A` record for `tilewatch` first. Check: `curl -I
   https://tilewatch.notdedyet.com` (a 502 before step 3 only means Caddy isn't serving yet).
2. **Server**: copy `deploy/setup-server.sh` over and run `sudo bash setup-server.sh`. It stops if anything already
   listens on 80/443.
3. **Code**: `sudo bash deploy.sh https://github.com/winterweken/tilewatch.git` (the repo is public, so no deploy key). It installs the units and the
   Caddyfile from the root-owned checkout, and enables the 04:00 timer.
4. **Basemap**: install the `pmtiles` CLI as the script says, then `sudo /opt/tilewatch/deploy/fetch-basemap.sh`.
5. **First run, then the history, then a rebuild**:
   ```bash
   sudo systemctl start tilewatch.service && journalctl -u tilewatch -n 20
   sudo -u tilewatch env HOME=/var/lib/tilewatch UV_PROJECT_ENVIRONMENT=/var/lib/tilewatch/venv \
     uv run --project /opt/tilewatch --frozen --no-dev tilewatch backfill --home /var/lib/tilewatch
   sudo systemctl start tilewatch.service
   ```
6. Open https://tilewatch.notdedyet.com.

## The 3D massing file

`massing.pmtiles` is built by the nightly run (tippecanoe, from the latest release's footprints) into the site's
data folder, `/var/lib/tilewatch/web/public/data`, which the rsync excludes so it persists, and so it ships inside
every build at `/data/massing.pmtiles`. The first run after a deploy builds it: about 50 MB of output, a few
minutes, and about 0.5 GB of scratch disk during the build. A failed build keeps the last good file.

It is rebuilt when the City replaces the release, when a release comparison is computed (each shape carries which
releases changed its spot, and a second layer holds the removed footprints), or when `TILE_VERSION` in
`massing_tiles.py` changes (new tile options). After deploying a `TILE_VERSION` change, `sudo systemctl start tilewatch.service` rebuilds it straight away.

## Development applications

Each nightly run reads the City's development applications map, then checks the City's property boundaries once a
month. The lot file is about 160 MB, kept under `/var/lib/tilewatch/raw/lots` (the newest two are kept), and the first
run after this deploy downloads it. From the two it builds `developments.pmtiles` (blocks and dots), `developments.json`
(the headline counts) and `developments.sites.json` (the sites listed on each tile page) in the site's data folder,
next to the massing file. It is rebuilt only when a site changes or `TILE_VERSION` in `developments/build.py` changes,
and a failed build keeps the last good files.

After deploying this change, re-run `deploy.sh` so Caddy picks up the `/data/developments.pmtiles` handler.

## Building permits

After the applications, each nightly run reads the City's building permits: two API calls, one for active permits
and one for cleared permits, each asking only for new buildings and additions. A failed call leaves the permits as
they were. Once a month the run also lists every work type the City uses, so a renamed one shows up on the methods
page.

Permits are placed on the map with the City's address points, checked once a month like the lot file. The file is
about 208 MB, kept under `/var/lib/tilewatch/raw/address_points` (the newest two are kept, about 420 MB together),
and the first run after this deploy downloads it. That first run also reads it once into a small cache next to it,
which later runs read instead. Until the file is there, the permits are left off the map and counted as not placed;
the applications still build.

This deploy raises `TILE_VERSION` in `developments/build.py` to 3, so the first run rebuilds `developments.pmtiles`
even if no site changed. Nothing changes in Caddy.

## Dwelling values

The dwelling values layer is Statistics Canada's 2021 Census average value of dwellings, by dissemination area. The
area boundaries ship in the repo. The first nightly run after this deploy gets the values from StatCan's census API,
one request of about 8 MB that takes up to a minute. From those it builds `dwellings.pmtiles` (about 1.4 MB) and
`dwellings.json` in the site's data folder. Later runs leave both alone and print `dwellings unchanged`. A failed fetch
prints `dwellings failed`, the toggle stays off the map, and the next run tries again.

`deploy.sh` installs the Caddyfile, so Caddy picks up the `/data/dwellings.pmtiles` handler. To see the layer before
04:00, run `sudo systemctl start tilewatch.service`.

## Updates

`sudo bash /opt/tilewatch/deploy/deploy.sh`. The next timer run (or `systemctl start tilewatch.service`) rebuilds.

After deploying the 3D massing change to an existing server, re-run `setup-server.sh` once to install tippecanoe.
Without it, every nightly run prints `massing failed` and the layer never appears.

The first nightly run after this deploy recomputes every release pair (METHOD_VERSION 2), which corrects the
published height-change counts.

The first run after the development applications deploy recomputes every pair again (METHOD_VERSION 3) to keep each
pair's changed footprints, which the applications cross-reference against.

## Moving to the new repo (December 2026)

The repo moved to `github.com/winterweken/tilewatch` with a rewritten history, so an existing checkout cannot
fast-forward and `deploy.sh` stops at `git pull --ff-only`. Clone afresh; the state under `/var/lib/tilewatch` and
`/srv/tilewatch` is not in the checkout and is kept:

```bash
sudo mv /opt/tilewatch /opt/tilewatch.old
sudo bash /opt/tilewatch.old/deploy/deploy.sh https://github.com/winterweken/tilewatch.git
sudo systemctl start tilewatch.service && journalctl -u tilewatch -n 20
```

Once the site shows the new build, `sudo rm -rf /opt/tilewatch.old`. Updates are then `deploy.sh` as above.

## Moving to the Cloudflare Tunnel (December 2026)

A server set up before the tunnel serves HTTPS itself and has 80/443 open. Add the tunnel route (First time, step 1),
delete the old `A` record, then `sudo bash /opt/tilewatch/deploy/deploy.sh`: Caddy now serves plain HTTP on loopback
only. Once https://tilewatch.notdedyet.com loads through the tunnel, close the web ports:
`sudo ufw delete allow 80/tcp && sudo ufw delete allow 443/tcp`.

## Later: close SSH to the public

Install Tailscale (`curl -fsSL https://tailscale.com/install.sh | sh && tailscale up`). Check you can SSH over the
Tailscale address, then `ufw delete allow 22/tcp && ufw allow in on tailscale0 to any port 22`.

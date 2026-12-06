#!/usr/bin/env bash
# One-time server setup for Tilewatch on Debian 13. Run as root. Safe to run again.
set -euo pipefail

[[ $EUID -eq 0 ]] || { echo "run as root" >&2; exit 1; }
grep -q 'VERSION_CODENAME=trixie' /etc/os-release || echo "warning: written for Debian 13 (trixie)" >&2

# 1. Nothing else may own the web ports.
if ss -ltnpH '( sport = :80 or sport = :443 )' | grep -v caddy | grep -q .; then
  echo "something other than Caddy listens on 80/443:" >&2
  ss -ltnp '( sport = :80 or sport = :443 )' >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -yq curl git rsync sqlite3 ufw unattended-upgrades python3 ca-certificates gnupg \
  debian-keyring debian-archive-keyring apt-transport-https

# 2. Caddy from its official repository.
if ! command -v caddy >/dev/null; then
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key \
    | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -q && apt-get install -yq caddy
fi

# 3. Node 22 (Debian 13 ships 20; Astro 7 needs 22.12+), from NodeSource.
if ! node --version 2>/dev/null | grep -q '^v2[2-9]'; then
  curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
  apt-get install -yq nodejs
fi

# 4. uv, system-wide.
if ! command -v uv >/dev/null; then
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
fi

# 4b. tippecanoe, which builds the 3D massing tiles: the Debian package, else a pinned source build.
if ! command -v tippecanoe >/dev/null; then
  if ! apt-get install -yq tippecanoe; then
    apt-get install -yq build-essential libsqlite3-dev zlib1g-dev
    src=$(mktemp -d)
    git clone --depth 1 --branch 2.79.0 https://github.com/felt/tippecanoe "$src"
    make -C "$src" -j2 && make -C "$src" install
    rm -rf "$src"
  fi
fi
tippecanoe --version

# 5. 2 GB swap as a safety net on a 4 GB box.
if ! swapon --show=NAME --noheadings | grep -q .; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# 6. The service user and its folders. Code (/opt/tilewatch, made by deploy.sh), /srv/tilewatch itself and the
#    basemap folder are root's; the service may write only its state and new builds.
id tilewatch >/dev/null 2>&1 || useradd --system --home-dir /var/lib/tilewatch --shell /usr/sbin/nologin tilewatch
id twpublish >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin twpublish
# Neither may schedule jobs that outlive the service.
for f in /etc/cron.deny /etc/at.deny; do
  for u in tilewatch twpublish; do grep -qx "$u" "$f" 2>/dev/null || echo "$u" >> "$f"; done
done
install -d -o root -g root -m 755 /srv/tilewatch /srv/tilewatch/static /srv/tilewatch/live /srv/tilewatch/incoming
install -d -o root -g root -m 711 /srv/tilewatch/staging
install -d -o tilewatch -g tilewatch -m 755 /var/lib/tilewatch /srv/tilewatch/builds

# 7. Firewall: SSH only. The site comes in through the Cloudflare Tunnel, which connects out, so 80/443 stay closed.
#    Close 22 to the public only after Tailscale is set up (deploy/README.md).
ufw allow 22/tcp && ufw --force enable

# 8. Security updates on their own.
echo 'APT::Periodic::Update-Package-Lists "1"; APT::Periodic::Unattended-Upgrade "1";' > /etc/apt/apt.conf.d/20auto-upgrades

# 9. Keys only for SSH, but only once a key is in place for root or the sudo user.
KEYS=/root/.ssh/authorized_keys
[[ -n "${SUDO_USER:-}" ]] && KEYS="$(getent passwd "$SUDO_USER" | cut -d: -f6)/.ssh/authorized_keys"
if [[ -s "$KEYS" ]]; then
  echo 'PasswordAuthentication no' > /etc/ssh/sshd_config.d/10-keys-only.conf
  systemctl reload ssh
else
  echo "no SSH key found in $KEYS: password login left on" >&2
fi

echo "setup done: caddy $(caddy version | cut -d' ' -f1), node $(node --version), uv $(uv --version | cut -d' ' -f2)"

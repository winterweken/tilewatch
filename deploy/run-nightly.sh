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
  --exclude public/basemap.pmtiles --exclude .lock-sum "$APP/web/" "$WORK/"
LOCK_SUM=$(sha256sum "$WORK/package-lock.json" | cut -d' ' -f1)
if [[ ! -d "$WORK/node_modules" || "$(cat "$WORK/.lock-sum" 2>/dev/null)" != "$LOCK_SUM" ]]; then
  npm --prefix "$WORK" ci --no-audit --no-fund
  echo "$LOCK_SUM" > "$WORK/.lock-sum"
fi

# 2b. Astro's native compiler (@astrojs/compiler-binding) is built for newer x86-64 CPUs and dies with SIGILL just by
#     loading on older ones (the VPS is a Xeon E5-2680 v2: AVX, no AVX2). There, remove the native binary so the
#     binding's loader falls back to its WebAssembly build, installed from deploy/astro-wasi's own lockfile and found
#     through NODE_PATH (a CommonJS fallback that no other package needs).
WASI=$STATE/astro-wasi
export NODE_PATH=$WASI/node_modules
compiler_loads() { (cd "$WORK" && node -e 'require("@astrojs/compiler-binding")' >/dev/null 2>&1); }
rc=0; compiler_loads || rc=$?
if [[ $rc -eq 132 ]]; then
  want=$(node -p 'require(process.argv[1]).version' "$WORK/node_modules/@astrojs/compiler-binding/package.json")
  have=$(node -p 'require(process.argv[1]).dependencies["@astrojs/compiler-binding-wasm32-wasi"]' \
    "$APP/deploy/astro-wasi/package.json")
  if [[ "$want" != "$have" ]]; then
    echo "deploy/astro-wasi pins $have but the site uses @astrojs/compiler-binding $want: update it" >&2; exit 1
  fi
  mkdir -p "$WASI"
  cp "$APP/deploy/astro-wasi/package.json" "$APP/deploy/astro-wasi/package-lock.json" "$WASI/"
  WASI_SUM=$(sha256sum "$WASI/package-lock.json" | cut -d' ' -f1)
  if [[ ! -d "$WASI/node_modules" || "$(cat "$WASI/.lock-sum" 2>/dev/null)" != "$WASI_SUM" ]]; then
    npm --prefix "$WASI" ci --force --no-audit --no-fund   # --force: the package is marked cpu wasm32
    echo "$WASI_SUM" > "$WASI/.lock-sum"
  fi
  rm -rf -- "$WORK/node_modules/@astrojs/compiler-binding-linux-x64-gnu"
  compiler_loads || { echo "Astro's compiler does not load, even as WebAssembly" >&2; exit 1; }
  echo "tilewatch: Astro's native compiler cannot run on this CPU; using its WebAssembly build $have"
elif [[ $rc -ne 0 ]]; then
  echo "Astro's compiler does not load (exit $rc)" >&2; exit 1
fi

# 3. Build into a fresh folder and hand its name to publish.sh. Earlier builds here were either moved out by
#    publish.sh or never published, so they are cleared first.
#    Astro moves finished assets with rename(), and inside the service /srv/tilewatch/builds is its own mount, so it
#    builds next to its cache in $WORK and the result is moved (a copy across mounts) afterwards.
find "$BUILDS" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
rm -rf -- "$WORK/dist"
npm --prefix "$WORK" run build -- --outDir "$WORK/dist"
mv -T -- "$WORK/dist" "$BUILDS/$ID"
echo "$ID" > "$STATE/pending-build"

# 4. Nightly copy of the history database, keep fourteen.
mkdir -p "$STATE/backups"
sqlite3 "$STATE/tilewatch.db" ".backup '$STATE/backups/tilewatch-$(date -u +%F).db'"
find "$STATE/backups" -name 'tilewatch-*.db' -printf '%f\n' | sort -r | tail -n +15 \
  | while read -r old; do rm -f -- "$STATE/backups/$old"; done

echo "tilewatch: build $ID ready"

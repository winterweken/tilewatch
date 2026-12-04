![Tilewatch: the real age of every City of Toronto 3D Massing tile, checked every night.](docs/banner.png)

# Tilewatch

The City of Toronto publishes its 3D Massing context model as 165 tiles, each a SketchUp and an AutoCAD file, in a folder named for a year. The folder says 2025. For most of the SketchUp tiles, the file inside was written in November 2021.

Tilewatch checks every tile every night and says how old it really is, and whether that matters. It is live at **[tilewatch.notdedyet.com](https://tilewatch.notdedyet.com)**. The post it came out of is [The 2025 tile is from 2021](https://notdedyet.com/posts/the-2025-tile-is-from-2021/).

Unofficial. Not affiliated with the City of Toronto.

![The Tilewatch map: Toronto's 165 tiles coloured by verdict, with open development applications.](docs/map.jpg)

## What it does

- **Reads each tile's real date.** A HEAD request to every download link, in the current folder and every older year folder the City's server still answers. Nothing is downloaded.
- **Checks whether the date matters.** It downloads each massing shapefile release and compares it with the next, footprint by footprint. A tile file is **current** if it was cut from the latest release, **old, unchanged** if nothing in the tile changed since the release it was cut from, and **stale** if footprints were added, reshaped or removed after that. An old date alone never makes a tile stale.
- **Shows what is about to change.** Open development applications and building permits, placed on their lots as blocks.
- **Keeps a changelog.** Every re-cut tile, new release, new application and permit, on a Changes page with an RSS feed.

The rules are written out in plain words on the [methods page](https://tilewatch.notdedyet.com/methods/).

## How it is put together

A Python pipeline (`src/tilewatch`) fetches from the City's open data services, keeps what it sees in SQLite, compares releases only when something changed, and writes JSON and PMTiles for the site. The site (`web/`) is static Astro with one React island for the map, which is MapLibre GL on a self-hosted Protomaps basemap. A systemd timer runs the pipeline at 4:00 Toronto time and rebuilds the site; Caddy serves it. A failed fetch is never read as "nothing changed": the site keeps the last good data and says so.

## Run it

You need Python 3.12 or later with [uv](https://docs.astral.sh/uv/), and Node 22.12 or later.

```sh
uv sync
uv run tilewatch run --home ./state --out web/public/data
```

The first run backfills every tile and downloads every massing release, so it takes a while and close to a gigabyte of downloads. To work on the site without running the pipeline, skip that step: the dev server falls back to the fixtures in `web/fixtures/data`.

```sh
cd web
npm install
npm run dev
```

Tests: `uv run pytest` for the pipeline (the golden tests that need the real 2023 and 2025 releases are marked `golden`), and `npm test` in `web/`.

Running it on a server of your own is in [`deploy/README.md`](deploy/README.md).

## Data

Contains information licensed under the [Open Government Licence – Toronto](https://open.toronto.ca/open-data-license/): the 3D Massing tiles and releases, development applications, building permits, property boundaries and address points. Basemap © OpenStreetMap contributors, via Protomaps.

The design tokens and components in `web/` come from [notdedyet](https://notdedyet.com); `web/COPIED_FROM_NDY.md` lists them.

import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from 'react';
import type {
  ExpressionSpecification, LngLatBoundsLike, Map as MlMap, Marker, Popup,
} from 'maplibre-gl';
import { CHANGE_BAND_COLOURS, editionColour, readTokens, resolveColour, verdictColour, type Verdict } from './colours';
import { changeBands, changeCountExpr, flatten, type ChangeBand } from './tiles';
import { legendItems, VERDICTS, verdictLegend } from './legend';
import {
  buildingLines, CHANGE_CLASSES, CHANGE_LABEL, CHANGE_TOKEN, changePairs, heightExpr, MASSING_CLICK, MASSING_FULL, MASSING_MIN,
  massingAvailable, massingColourExpr, rangeYears, releaseStops, tileFillOpacity, type MassingInfo,
} from './massing';
import TilePanel from './TilePanel';
import {
  atParam, BADGE_MIN, devStartsOn, DEV_BLOCK_MIN, devAvailable, devFilter, siteLines, STATUS_LABEL, STATUS_ORDER, STATUS_TOKEN, statusColourExpr, tileBadges,
  type DevInfo,
} from './developments';
import { dwellingColourExpr, dwellingKey, dwellingLines, dwellingsAvailable, type DwellingInfo } from './dwellings';
import { staleNotice, staleSources, type Status } from '../../lib/events';
import type { TileDetail } from './panel';

type Format = 'skp' | 'dwg';
type Mode = 'verdict' | 'edition' | 'changes';
interface PairTotal { old: string; new: string; added: number; reshaped: number; removed: number }
export interface Summary {
  tiles: number; folder: number; latest_release: string;
  skp_by_edition: Record<string, number>; dwg_by_edition: Record<string, number>;
  skp_by_verdict: Record<Verdict, number>; dwg_by_verdict: Record<Verdict, number>;
  /** City-wide footprint changes of each pair of consecutive releases; absent from a summary written before them. */
  pairs?: PairTotal[];
}
interface Props { summary: Summary; basemapUrl: string | null; notice: string | null }

const TORONTO: LngLatBoundsLike = [[-79.64, 43.58], [-79.11, 43.86]];
const FORMAT_LABEL: Record<Format, string> = { skp: 'SketchUp', dwg: 'AutoCAD' };
const MODE_LABEL: Record<Mode, string> = { verdict: 'Verdict', edition: 'Edition', changes: 'Changes' };

type MapLib = typeof import('./maplib');

/** [[west, south], [east, north]] of a tile, worked out here so nothing outside the map chunk needs MapLibre. */
function boundsOf(geometry: GeoJSON.Geometry): [[number, number], [number, number]] {
  let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity;
  const walk = (c: unknown): void => {
    if (Array.isArray(c) && typeof c[0] === 'number') {
      const [x, y] = c as [number, number];
      w = Math.min(w, x); e = Math.max(e, x); s = Math.min(s, y); n = Math.max(n, y);
    } else if (Array.isArray(c)) c.forEach(walk);
  };
  walk((geometry as GeoJSON.Polygon).coordinates);
  return [[w, s], [e, n]];
}

/** Every credit the first view can show, set once when the map is built. Sources added later carry no attribution of
    their own, so the attribution box never grows (and shoves the zoom buttons up) while the first view loads. The
    massing and dwelling credits stay on their sources: those layers only show after the reader zooms in or turns them on. */
function firstViewCredits(basemap: boolean, dev: boolean): string[] {
  return [
    ...(basemap ? ['© <a href="https://openstreetmap.org/copyright">OpenStreetMap</a> · <a href="https://protomaps.com">Protomaps</a>'] : []),
    'City of Toronto, OGL – Toronto',
    ...(dev ? ['City of Toronto development applications and property boundaries, OGL – Toronto'] : []),
  ];
}

function colourExpr(mode: Mode, format: Format, editions: string[], latest: string,
  tokens: Record<string, string>, years: string[] = [], bands: ChangeBand[] = []): ExpressionSpecification {
  if (mode === 'changes') {
    // Tiles by how many footprints the picked releases changed in them; the band edges come from the data.
    const colours = CHANGE_BAND_COLOURS.map((c) => resolveColour(c, tokens));
    if (!years.length || bands.length < 2) return colours[0] as unknown as ExpressionSpecification;
    return ['step', changeCountExpr(years), colours[0],
      ...bands.slice(1).flatMap((b, i) => [b.min, colours[i + 1]])] as ExpressionSpecification;
  }
  const pairs = mode === 'verdict'
    ? VERDICTS.flatMap((v) => [v, resolveColour(verdictColour(v), tokens)])
    : editions.flatMap((e) => [e, resolveColour(editionColour(e, latest), tokens)]);
  const field: string = `${format}_${mode}`;
  return ['match', ['get', field], ...pairs, resolveColour('var(--strong)', tokens)] as ExpressionSpecification;
}

const DEV_LAYERS = ['dev-dots', 'dev-blocks', 'dev-outline'] as const;
/** The basemap's major road names. The tile layers go under them (and every other overlay under the tile lines), so
    street names stay readable over the colours and the buildings. */
const ROAD_LABELS = 'roads_labels_major';
const GLYPHS = 'https://protomaps.github.io/basemaps-assets/fonts/{fontstack}/{range}.pbf';
const PHONE = '(max-width: 767px)';

/** easeTo keeps its padding after the animation, so the phone's strip above the sheet would stay the camera centre
    for later zooms and tilts. Ease it back to none once the sheet is gone or the screen is no longer a phone's. */
function clearPadding(map: MlMap) {
  const p = map.getPadding();
  if (p.top || p.bottom || p.left || p.right) map.easeTo({ padding: { top: 0, bottom: 0, left: 0, right: 0 }, duration: 300 });
}

function el(tag: string, text: string, className?: string): HTMLElement {
  const e = document.createElement(tag);
  e.textContent = text;
  if (className) e.className = className;
  return e;
}

/** With dwelling values on, the tile colours step aside (the tiles stay outlined) so the two scales never mix. */
function setTileFill(map: MlMap, dwellOn: boolean, massingOn: boolean) {
  if (map.getLayer('tile-fill')) map.setPaintProperty('tile-fill', 'fill-opacity', dwellOn ? 0 : tileFillOpacity(massingOn));
}

/** The site popup, built from text nodes only: nothing from the data is ever parsed as HTML. */
function sitePopupContent(props: Record<string, unknown>): HTMLElement {
  const s = siteLines(props);
  const box = el('div', '', 'tw-site');
  box.appendChild(el('p', s.heading, 'tw-site__status'));
  for (const line of s.lines) box.appendChild(el('p', line, 'tw-site__line'));
  for (const a of [...s.permits, ...s.apps]) {
    const app = el('section', '', 'tw-site__app');
    app.appendChild(el('p', a.heading, 'tw-site__number'));
    for (const t of [a.status, a.dates, a.address]) if (t) app.appendChild(el('p', t, 'tw-site__line'));
    if (a.description) {
      const d = el('p', a.short, 'tw-site__desc');
      app.appendChild(d);
      if (a.short !== a.description) {
        const more = el('button', 'more', 'tw-site__more') as HTMLButtonElement;
        more.type = 'button';
        more.addEventListener('click', () => { d.textContent = a.description; more.remove(); });
        app.appendChild(more);
      }
    }
    const link = el('a', a.linkText, 'tw-site__link') as HTMLAnchorElement;
    link.href = a.href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    app.appendChild(link);
    box.appendChild(app);
  }
  if (s.crossref) box.appendChild(el('p', s.crossref, 'tw-site__crossref'));
  return box;
}

export default function TileMap({ summary, basemapUrl, notice }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const shell = useRef<HTMLDivElement>(null);
  const head = useRef<HTMLElement>(null);

  // The legend fills the space under the summary pane, whose height changes with its text and with the toggle row
  // wrapping; it reads the pane's bottom edge from --tw-head-bottom instead of assuming a height.
  useEffect(() => {
    const pane = head.current;
    const root = shell.current;
    if (!pane || !root) return;
    const sync = () => root.style.setProperty('--tw-head-bottom',
      `${Math.round(pane.getBoundingClientRect().bottom - root.getBoundingClientRect().top)}px`);
    const ro = new ResizeObserver(sync);
    ro.observe(pane);
    ro.observe(root);
    sync();
    return () => ro.disconnect();
  }, []);
  const mapRef = useRef<MlMap | null>(null);
  const tilesRef = useRef<GeoJSON.FeatureCollection | null>(null);
  const [format, setFormat] = useState<Format>('skp');
  // The layer is added asynchronously; it must start with whatever format is chosen by then, not always SketchUp.
  const formatRef = useRef<Format>('skp');
  formatRef.current = format;
  const [mode, setMode] = useState<Mode>('verdict');
  const modeRef = useRef<Mode>('verdict');
  modeRef.current = mode;
  // Once the reader picks a colouring, the map never picks one for them.
  const modePicked = useRef(false);
  const latest = summary.latest_release;
  // The pairs of consecutive releases, newest first, and the range of releases the map shows the changes over: every
  // comparison from the first release to the last is taken together. It opens on the newest pair alone.
  const pairs = useMemo(() => [...(summary.pairs ?? [])].sort((a, b) => b.new.localeCompare(a.new)), [summary]);
  const stops = useMemo(() => releaseStops(pairs), [pairs]);
  const [range, setRange] = useState<[number, number]>([Math.max(0, stops.length - 2), Math.max(0, stops.length - 1)]);
  const changeYears = useMemo(() => rangeYears(pairs, stops[range[0]] ?? null, stops[range[1]] ?? null), [pairs, stops, range]);
  const changeYearsRef = useRef<string[]>(changeYears);
  changeYearsRef.current = changeYears;
  const [tilesFc, setTilesFc] = useState<GeoJSON.FeatureCollection | null>(null);
  const bands = useMemo(() => changeBands(tilesFc, changeYears), [tilesFc, changeYears]);
  const bandsRef = useRef<ChangeBand[]>(bands);
  bandsRef.current = bands;
  const [names, setNames] = useState<string[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<TileDetail | null>(null);
  const [query, setQuery] = useState('');
  const [searchError, setSearchError] = useState<string | null>(null);
  const [liveNotice, setLiveNotice] = useState<string | null>(notice);
  const [massing, setMassing] = useState<MassingInfo | null>(null);
  const massingRef = useRef<MassingInfo | null>(null);
  const [massingOn, setMassingOn] = useState(true);
  const massingOnRef = useRef(true);
  massingOnRef.current = massingOn;
  const [tilted, setTilted] = useState(false);
  // The panes render before the map chunk loads, so 3D can be pressed before there is a map: it is built at this pitch.
  const tiltedRef = useRef(false);
  tiltedRef.current = tilted;
  // Phones only: the legend starts folded behind a button so the map is visible. Wider screens ignore this.
  const [legendOpen, setLegendOpen] = useState(false);
  const [dev, setDev] = useState<DevInfo | null>(null);
  const devRef = useRef<DevInfo | null>(null);
  const [devOn, setDevOn] = useState(false);
  const devOnRef = useRef(false);
  devOnRef.current = devOn;
  const [cofaOn, setCofaOn] = useState(false);
  const cofaOnRef = useRef(false);
  cofaOnRef.current = cofaOn;
  const badgesRef = useRef<Marker[] | null>(null);
  const libRef = useRef<MapLib | null>(null);
  const [dwell, setDwell] = useState<DwellingInfo | null>(null);
  const dwellRef = useRef<DwellingInfo | null>(null);
  const [dwellOn, setDwellOn] = useState(false);
  const dwellOnRef = useRef(false);
  dwellOnRef.current = dwellOn;

  // "Changes coming" and "built since release" counts on tiles: DOM markers rather than map text
  // layers. A built badge sits just below the coming badge on the same tile.
  const syncBadges = useCallback((map: MlMap) => {
    const lib = libRef.current;
    if (!devRef.current || !tilesRef.current || !lib) return;
    const show = devOnRef.current && map.getZoom() >= BADGE_MIN;
    // Built the first time they would show: a few hundred DOM markers are main-thread work the first view never needs.
    if (!badgesRef.current && !show) return;
    if (!badgesRef.current) {
      const { Marker } = lib;
      const marker = (b: { name: string; count: number; lon: number; lat: number }, built: boolean) => {
        const el = document.createElement('span');
        el.className = built ? 'tw-badge tw-badge--built' : 'tw-badge';
        el.textContent = String(b.count);
        el.setAttribute('aria-hidden', 'true');
        const sites = b.count === 1 ? 'site' : 'sites';
        el.title = built ? `${b.name}: ${b.count} ${sites} built since the last massing release` : `${b.name}: ${b.count} ${sites} coming`;
        return new Marker({ element: el, offset: built ? [0, 26] : [0, 0] }).setLngLat([b.lon, b.lat]).addTo(map);
      };
      badgesRef.current = [...tileBadges(tilesRef.current, 'coming').map((b) => marker(b, false)),
        ...tileBadges(tilesRef.current, 'built').map((b) => marker(b, true))];
    }
    for (const m of badgesRef.current) m.getElement().style.display = show ? '' : 'none';
  }, []);
  const popupRef = useRef<Popup | null>(null);

  // The sidecar fetch and style.load race; whichever finishes last adds the layer, and this applies the current toggles.
  const syncMassing = useCallback((map: MlMap) => {
    const info = massingRef.current;
    if (!info || !map.getLayer('tile-line')) return;
    if (!map.getSource('massing')) {
      const tokens = readTokens();
      map.addSource('massing', { type: 'vector', url: `pmtiles://${new URL('/data/massing.pmtiles', window.location.href).href}`,
        attribution: `City of Toronto 3D Massing ${info.year}, OGL – Toronto` });
      map.addLayer({ id: 'massing', type: 'fill-extrusion', source: 'massing', 'source-layer': 'massing', minzoom: MASSING_MIN,
        paint: {
          'fill-extrusion-height': heightExpr(),
          'fill-extrusion-color': massingColourExpr(null, tokens),
          'fill-extrusion-opacity': ['interpolate', ['linear'], ['zoom'], MASSING_MIN, 0, MASSING_FULL, 0.9],
        } }, map.getLayer('dev-dots') ? 'dev-dots' : 'tile-line');
      // What a release took away has no building to colour: its footprint is drawn on the ground, under the massing.
      if (info.removed) {
        map.addLayer({ id: 'massing-removed', type: 'fill', source: 'massing', 'source-layer': 'removed', minzoom: MASSING_MIN,
          filter: ['==', ['get', 'year'], ''],
          paint: { 'fill-color': tokens[CHANGE_TOKEN.removed], 'fill-outline-color': tokens[CHANGE_TOKEN.removed],
            'fill-opacity': ['interpolate', ['linear'], ['zoom'], MASSING_MIN, 0, MASSING_FULL, 0.55] } }, 'massing');
      }
    }
    const on = massingOnRef.current;
    map.setLayoutProperty('massing', 'visibility', on ? 'visible' : 'none');
    // Buildings take the colour of what the picked releases did there, for the releases this tile file knows about.
    const known = new Set(changePairs(info).map((p) => p.new));
    const years = changeYearsRef.current.filter((y) => known.has(y));
    map.setPaintProperty('massing', 'fill-extrusion-color', massingColourExpr(years, readTokens()));
    if (map.getLayer('massing-removed')) {
      map.setLayoutProperty('massing-removed', 'visibility', on ? 'visible' : 'none');
      map.setFilter('massing-removed', ['in', ['get', 'year'], ['literal', years]]);
    }
    // Tile colours sit under the buildings: halve them from z14 up while the buildings are shown.
    setTileFill(map, dwellOnRef.current, on);
  }, []);

  // Added on first use only: the layer starts off, and most visits never turn it on.
  const syncDwell = useCallback((map: MlMap) => {
    if (!dwellRef.current || !map.getLayer('tile-fill')) return;
    if (dwellOnRef.current && !map.getSource('dwellings')) {
      map.addSource('dwellings', { type: 'vector', url: `pmtiles://${new URL('/data/dwellings.pmtiles', window.location.href).href}`,
        attribution: 'Statistics Canada, Census 2021, OGL – Canada' });
      map.addLayer({ id: 'dwell-fill', type: 'fill', source: 'dwellings', 'source-layer': 'dwellings',
        paint: { 'fill-color': dwellingColourExpr(),
          'fill-opacity': ['interpolate', ['linear'], ['zoom'], 10, 0.8, 15, 0.55] } }, 'tile-fill');
      map.addLayer({ id: 'dwell-line', type: 'line', source: 'dwellings', 'source-layer': 'dwellings', minzoom: 13,
        paint: { 'line-color': readTokens().night, 'line-width': 0.5, 'line-opacity': 0.6 } }, 'tile-fill');
    }
    if (map.getLayer('dwell-fill')) {
      for (const id of ['dwell-fill', 'dwell-line']) map.setLayoutProperty(id, 'visibility', dwellOnRef.current ? 'visible' : 'none');
    }
    setTileFill(map, dwellOnRef.current, massingOnRef.current);
  }, []);

  useEffect(() => {
    fetch('/data/dwellings.json', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: unknown) => {
        if (!dwellingsAvailable(d)) return;
        dwellRef.current = d;
        setDwell(d);
      })
      .catch(() => {});
  }, []);

  // Same race as the massing: the sidecar fetch or style.load, whichever is last, adds the layers once.
  const syncDev = useCallback((map: MlMap) => {
    if (!devRef.current || !map.getLayer('tile-line')) return;
    if (!map.getSource('developments')) {
      const tokens = readTokens();
      const colour = statusColourExpr(tokens);
      map.addSource('developments', { type: 'vector',
        url: `pmtiles://${new URL('/data/developments.pmtiles', window.location.href).href}` });
      map.addLayer({ id: 'dev-dots', type: 'circle', source: 'developments', 'source-layer': 'dots', maxzoom: DEV_BLOCK_MIN,
        paint: { 'circle-color': colour, 'circle-radius': ['interpolate', ['linear'], ['zoom'], 10, 4, 12.9, 6],
          'circle-stroke-color': tokens.night, 'circle-stroke-width': 1 } }, 'tile-line');
      map.addLayer({ id: 'dev-blocks', type: 'fill-extrusion', source: 'developments', 'source-layer': 'blocks',
        minzoom: DEV_BLOCK_MIN,
        paint: { 'fill-extrusion-height': ['coalesce', ['get', 'height'], 3.2], 'fill-extrusion-color': colour,
          'fill-extrusion-opacity': 1 } }, 'tile-line');
      map.addLayer({ id: 'dev-outline', type: 'line', source: 'developments', 'source-layer': 'blocks', minzoom: DEV_BLOCK_MIN,
        paint: { 'line-color': tokens.night, 'line-width': 1 } }, 'tile-line');
    }
    for (const id of DEV_LAYERS) {
      map.setLayoutProperty(id, 'visibility', devOnRef.current ? 'visible' : 'none');
      map.setFilter(id, devFilter(cofaOnRef.current));
    }
    syncBadges(map);
  }, [syncBadges]);

  // The map waits on this (it is small and fetched alongside the map chunk) to know whether to credit the sites.
  const devReady = useRef<Promise<void>>(Promise.resolve());
  useEffect(() => {
    devReady.current = fetch('/data/developments.json', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: unknown) => {
        if (!devAvailable(d)) return;
        devRef.current = d;
        setDev(d);
        if (mapRef.current) syncDev(mapRef.current);
      })
      .catch(() => {});
  }, [syncDev]);

  useEffect(() => {
    fetch('/data/massing.json', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((m: unknown) => {
        if (!massingAvailable(m)) return;
        massingRef.current = m;
        setMassing(m);
        if (mapRef.current) syncMassing(mapRef.current);
      })
      .catch(() => {});
  }, [syncMassing]);

  // Re-check freshness in the browser: if the nightly build stops, the build-time notice would never appear.
  useEffect(() => {
    fetch('/data/status.json', { cache: 'no-store' })
      .then((r) => (r.ok ? r.json() : null))
      .then((s: Status | null) => { if (s) setLiveNotice(staleNotice({ stale_sources: staleSources(s) })); })
      .catch(() => {});
  }, []);

  const byEdition = format === 'skp' ? summary.skp_by_edition : summary.dwg_by_edition;
  const byVerdict = format === 'skp' ? summary.skp_by_verdict : summary.dwg_by_verdict;
  const legend = useMemo(
    () => (mode === 'verdict' ? verdictLegend(byVerdict) : legendItems(byEdition, latest)),
    [mode, byVerdict, byEdition, latest],
  );
  const editions = useMemo(
    () => [...new Set([...Object.keys(summary.skp_by_edition), ...Object.keys(summary.dwg_by_edition)])],
    [summary],
  );

  const select = useCallback((name: string | null, fly = false) => {
    setSelected(name);
    const url = new URL(window.location.href);
    if (name) url.searchParams.set('tile', name);
    else url.searchParams.delete('tile');
    window.history.replaceState(null, '', url);
    const map = mapRef.current;
    if (map?.getLayer('tile-selected')) map.setFilter('tile-selected', ['==', ['get', 'name'], name ?? '']);
    // On a phone the tile panel is a bottom sheet over the lower 62% of the map (see tilewatch.css), so the tile is
    // framed in the strip between the nav and the sheet, and a tapped tile is panned up into that strip too.
    const phone = window.matchMedia(PHONE).matches;
    if (!name && map) clearPadding(map);
    if (name && (fly || phone) && map && tilesRef.current) {
      const f = tilesRef.current.features.find((x) => x.properties?.name === name);
      if (f) {
        const h = map.getContainer().clientHeight;
        const padding = phone ? { top: 88, bottom: Math.round(h * 0.62) + 16, left: 24, right: 24 } : 80;
        if (fly) map.fitBounds(boundsOf(f.geometry), { padding, maxZoom: 15, duration: 600 });
        else {
          const [[w, s], [e, n]] = boundsOf(f.geometry);
          map.easeTo({ center: [(w + e) / 2, (s + n) / 2], padding, duration: 400 });
        }
      }
    }
  }, []);

  useEffect(() => {
    const mq = window.matchMedia(PHONE);
    const left = () => { if (!mq.matches && mapRef.current) clearPadding(mapRef.current); };
    mq.addEventListener('change', left);
    return () => mq.removeEventListener('change', left);
  }, []);

  useEffect(() => {
    setDetail(null);
    if (!selected) return;
    let stale = false;
    fetch(`/data/tiles/${encodeURIComponent(selected)}.json`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => { if (!stale) setDetail(d); })
      .catch(() => { if (!stale) setDetail(null); });
    return () => { stale = true; };
  }, [selected]);

  useEffect(() => {
    const container = box.current;
    if (!container) return;
    let cancelled = false;
    let teardown = () => {};
    import('./maplib')
      .then(async (lib) => { await Promise.all([lib.setup(), devReady.current]); return lib; })
      .then((lib) => {
    if (cancelled) return;
    libRef.current = lib;
    const { Map: MapCtor, NavigationControl, Popup, layers, namedFlavor } = lib;
    const tokens = readTokens();
    // The only basemap text is major road names (highways and major roads); other labels and road shields stay off.
    const base = basemapUrl
      ? layers('basemap', namedFlavor('black'), { lang: 'en' })
        .filter((l) => l.type !== 'symbol' || l.id === ROAD_LABELS)
        // The flavour's grey-on-black names vanish over the tile colours: light text, a night halo.
        .map((l) => (l.id === ROAD_LABELS
          ? { ...l,
              // Protomaps' major roads include tertiary collectors (Dewey Drive); names only for arterials and highways.
              filter: ['all', ['in', ['get', 'kind'], ['literal', ['highway', 'major_road']]], ['!=', ['get', 'kind_detail'], 'tertiary']],
              paint: { 'text-color': tokens['on-night'], 'text-halo-color': tokens.night, 'text-halo-width': 1.5 } } as typeof l
          : l))
      : [];
    const map = new MapCtor({
      container,
      bounds: TORONTO,
      maxPitch: 70,
      pitch: tiltedRef.current ? 60 : 0,
      attributionControl: { compact: true, customAttribution: firstViewCredits(!!basemapUrl, !!devRef.current) },
      style: {
        version: 8,
        ...(basemapUrl ? { glyphs: GLYPHS } : {}),
        sources: basemapUrl
          ? { basemap: { type: 'vector', url: `pmtiles://${new URL(basemapUrl, window.location.href).href}` } }
          : {},
        layers: [{ id: 'ground', type: 'background', paint: { 'background-color': tokens.night } }, ...base.filter((l) => l.id !== 'background')],
      },
    });
    mapRef.current = map;
    // The container can settle its size after the map starts (fonts, layout); without this the first frame never paints.
    const resize = new ResizeObserver(() => map.resize());
    resize.observe(container);
    map.addControl(new NavigationControl({ showCompass: false }), 'bottom-right');

    map.once('style.load', async () => {
      const fc = flatten(await (await fetch('/data/tiles.geojson')).json());
      tilesRef.current = fc;
      setTilesFc(fc);
      setNames(fc.features.map((f) => String(f.properties?.name)).sort());
      map.addSource('tiles', { type: 'geojson', data: fc });
      const labels = map.getLayer(ROAD_LABELS) ? ROAD_LABELS : undefined;
      map.addLayer({ id: 'tile-fill', type: 'fill', source: 'tiles',
        paint: { 'fill-color': colourExpr(modeRef.current, formatRef.current, editions, latest, tokens,
          changeYearsRef.current, changeBands(fc, changeYearsRef.current)),
          'fill-opacity': ['interpolate', ['linear'], ['zoom'], 10, 0.55, 14, 0.22] } }, labels);
      map.addLayer({ id: 'tile-line', type: 'line', source: 'tiles',
        paint: { 'line-color': tokens['on-night-3'], 'line-width': 0.8 } }, labels);
      map.addLayer({ id: 'tile-selected', type: 'line', source: 'tiles', filter: ['==', ['get', 'name'], ''],
        paint: { 'line-color': tokens.lime, 'line-width': 2.5 } }, labels);
      const fromUrl = new URL(window.location.href).searchParams.get('tile');
      // A link to a development site (?at=) opens with Developments on; a plain page load has them off.
      const at = atParam(window.location.search);
      if (devStartsOn(window.location.search)) { devOnRef.current = true; setDevOn(true); }
      syncMassing(map);
      syncDev(map);
      syncDwell(map);
      if (at) map.jumpTo({ center: [at.lon, at.lat], zoom: at.zoom });
      if (fromUrl && fc.features.some((f) => f.properties?.name === fromUrl)) select(fromUrl, !at);
    });
    map.on('click', (e) => {
      popupRef.current?.remove();
      popupRef.current = null;
      if (devRef.current && devOnRef.current && map.getLayer('dev-blocks')) {
        const layer = map.getZoom() >= DEV_BLOCK_MIN ? 'dev-blocks' : 'dev-dots';
        const site = map.queryRenderedFeatures(e.point, { layers: [layer] })[0];
        if (site) {
          const popup = new Popup({ closeButton: true, maxWidth: '320px', className: 'tw-building-popup tw-site-popup' })
            .setLngLat(e.lngLat).setDOMContent(sitePopupContent(site.properties ?? {})).addTo(map);
          popup.on('close', () => { if (popupRef.current === popup) popupRef.current = null; });
          popupRef.current = popup;
          return;
        }
      }
      const info = massingRef.current;
      if (info && massingOnRef.current && map.getZoom() >= MASSING_CLICK && map.getLayer('massing')) {
        const b = map.queryRenderedFeatures(e.point, { layers: ['massing'] })[0];
        if (b) {
          const content = document.createElement('div');
          for (const line of buildingLines(b.properties ?? {}, info.year, info.faces)) {
            const p = document.createElement('p');
            p.textContent = line;
            p.style.margin = '0';
            content.appendChild(p);
          }
          const popup = new Popup({ closeButton: true, maxWidth: '260px', className: 'tw-building-popup' }).setLngLat(e.lngLat).setDOMContent(content).addTo(map);
          popup.on('close', () => { if (popupRef.current === popup) popupRef.current = null; });
          popupRef.current = popup;
          return;
        }
      }
      if (dwellOnRef.current && map.getLayer('dwell-fill')) {
        const area = map.queryRenderedFeatures(e.point, { layers: ['dwell-fill'] })[0];
        if (area) {
          const content = el('div', '');
          for (const line of dwellingLines(area.properties ?? {})) {
            const p = el('p', line);
            p.style.margin = '0';
            content.appendChild(p);
          }
          const popup = new Popup({ closeButton: true, maxWidth: '280px', className: 'tw-building-popup' })
            .setLngLat(e.lngLat).setDOMContent(content).addTo(map);
          popup.on('close', () => { if (popupRef.current === popup) popupRef.current = null; });
          popupRef.current = popup;
          return;
        }
      }
      if (!map.getLayer('tile-fill')) return;
      const name = map.queryRenderedFeatures(e.point, { layers: ['tile-fill'] })[0]?.properties?.name;
      if (name) select(String(name));
    });
    // Button state only; the easeTo effect skips when the pitch already matches, so a manual tilt stays put.
    map.on('zoomend', () => syncBadges(map));
    map.on('pitchend', () => setTilted(map.getPitch() > 0));
    for (const id of ['tile-fill', 'massing', 'dev-blocks', 'dev-dots', 'dwell-fill']) {
      map.on('mouseenter', id, () => { map.getCanvas().style.cursor = 'pointer'; });
      map.on('mouseleave', id, () => { map.getCanvas().style.cursor = ''; });
    }
    teardown = () => {
      popupRef.current?.remove(); popupRef.current = null; badgesRef.current = null;
      resize.disconnect(); map.remove(); mapRef.current = null;
    };
    }).catch(() => {});
    return () => { cancelled = true; teardown(); };
  }, [basemapUrl, editions, latest, select, syncMassing, syncDev, syncDwell, syncBadges]);

  useEffect(() => {
    if (mapRef.current) syncDev(mapRef.current);
    popupRef.current?.remove();
    popupRef.current = null;
  }, [devOn, cofaOn, syncDev]);

  useEffect(() => {
    if (mapRef.current) syncMassing(mapRef.current);
    if (!massingOn) { popupRef.current?.remove(); popupRef.current = null; }
  }, [massingOn, changeYears, syncMassing]);

  // When every file has the same verdict (a new folder: all current), that colouring says one thing 165 times. The
  // map then opens on what the latest release changed, tile by tile, unless the reader has already chosen.
  useEffect(() => {
    if (modePicked.current || bands.length < 2) return;
    const verdicts = Object.values(summary.skp_by_verdict).filter((n) => n > 0);
    if (verdicts.length === 1) setMode('changes');
  }, [bands, summary]);

  useEffect(() => {
    if (mapRef.current) syncDwell(mapRef.current);
    popupRef.current?.remove();
    popupRef.current = null;
  }, [dwellOn, syncDwell]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || (map.getPitch() > 0) === tilted) return;
    map.easeTo({ pitch: tilted ? 60 : 0, duration: 600 });
  }, [tilted]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map?.getLayer('tile-fill')) return;
    map.setPaintProperty('tile-fill', 'fill-color', colourExpr(mode, format, editions, latest, readTokens(), changeYears, bands));
  }, [mode, format, editions, latest, changeYears, bands]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key !== 'Escape') return;
      // With a building popup open, Escape closes only that; a second Escape clears the tile.
      if (popupRef.current) { popupRef.current.remove(); popupRef.current = null; return; }
      select(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [select]);

  const onSearch = (e: React.FormEvent) => {
    e.preventDefault();
    const q = query.trim().toUpperCase();
    const hit = names.find((n) => n.toUpperCase() === q) ?? names.find((n) => n.toUpperCase().startsWith(q));
    if (q && hit) { setSearchError(null); select(hit, true); }
    else setSearchError(q ? `No tile called ${query.trim()}` : null);
  };

  const counts = byVerdict;
  const from = stops[range[0]] ?? null;
  const to = stops[range[1]] ?? null;
  // City-wide totals over the range: each comparison's counts added up, so a building one release added and a later
  // one reshaped is counted in both.
  const inRange = pairs.filter((p) => changeYears.includes(p.new));
  const total = inRange.length ? {
    added: inRange.reduce((s, p) => s + p.added, 0), reshaped: inRange.reduce((s, p) => s + p.reshaped, 0),
    removed: inRange.reduce((s, p) => s + p.removed, 0) } : null;
  // A massing tile file built before the shapes carried their changes cannot colour by them.
  const massingTagged = changePairs(massing).some((p) => changeYears.includes(p.new));
  const last = stops.length - 1;
  return (
    <div ref={shell} className="tw-map">
      <div ref={box} className="tw-map__canvas" role="region" aria-label="Map of the City's 3D Massing tiles" />
      <section ref={head} className="tw-pane tw-pane--head ndy-glass-text" aria-label="Summary">
        <p className="tw-pane__kicker">City of Toronto · 3D Massing tiles</p>
        <h1 className="tw-pane__title">{summary.tiles} tiles in the “{summary.folder}” folder</h1>
        <p className="tw-pane__text tw-pane__counts">
          {summary.tiles} tiles · {FORMAT_LABEL[format]}: {counts.current} current · {counts.unchanged} old, unchanged
          {counts.redrawn ? ` · ${counts.redrawn} old, redrawn since` : ''} · {counts.stale} stale{counts.unknown ? ` · ${counts.unknown} not known yet` : ''}
        </p>
        <p className="tw-pane__text">
          Stale means footprints changed after the release the file was cut from. The folder name is not the file's age.
        </p>
        {summary.folder === 2026 && (
          <p className="tw-pane__text">
            Major change in the 2026 tiles: each building is now several pieces.
          </p>
        )}
        {liveNotice && <p className="tw-pane__notice" role="status">{liveNotice}</p>}
        <form className="tw-search" onSubmit={onSearch} role="search">
          <label className="ndy-sr" htmlFor="tile-search">Find a tile</label>
          <input id="tile-search" list="tile-names" placeholder="Find a tile, e.g. 50G_NORTH3" value={query}
            onChange={(e) => setQuery(e.target.value)} autoComplete="off" />
          <datalist id="tile-names">{names.map((n) => <option key={n} value={n} />)}</datalist>
          <button type="submit" className="ndy-btn ndy-btn--primary">Go</button>
        </form>
        {searchError && <p className="tw-pane__error" role="alert">{searchError}</p>}
        {(massing || dev || dwell) && (
          <div className="tw-seg tw-seg--view" role="group" aria-label="Layers">
            {massing && (
              <button type="button" className="ndy-tag ndy-tag--on-night tw-toggle" aria-pressed={massingOn}
                onClick={() => setMassingOn((v) => !v)}>Massing</button>
            )}
            {dev && (
              <button type="button" className="ndy-tag ndy-tag--on-night tw-toggle" aria-pressed={devOn}
                onClick={() => setDevOn((v) => !v)}>Developments</button>
            )}
            {dev && devOn && (
              <button type="button" className="ndy-tag ndy-tag--on-night tw-toggle" aria-pressed={cofaOn}
                onClick={() => setCofaOn((v) => !v)}>Minor variances</button>
            )}
            {dwell && (
              <button type="button" className="ndy-tag ndy-tag--on-night tw-toggle" aria-pressed={dwellOn}
                onClick={() => setDwellOn((v) => !v)}>Dwelling values</button>
            )}
            <button type="button" className="ndy-tag ndy-tag--on-night tw-toggle" aria-pressed={tilted}
              onClick={() => setTilted((v) => !v)}>3D</button>
          </div>
        )}
      </section>
      <section className="tw-pane tw-pane--legend ndy-glass-text" aria-label="Legend" data-open={legendOpen}>
        <button type="button" className="ndy-tag ndy-tag--compact ndy-tag--on-night tw-toggle tw-legend-toggle"
          aria-expanded={legendOpen} aria-controls="tw-legend-body" onClick={() => setLegendOpen((v) => !v)}>
          {legendOpen ? 'Hide legend' : 'Legend'}
        </button>
        <div id="tw-legend-body" className="tw-legend-body">
        {pairs.length > 0 && ((massing && massingOn && massingTagged) || mode === 'changes') && (
          <>
            <p className="tw-pane__kicker">Changes between releases</p>
            <p className="tw-range__value" aria-live="polite">{from} to {to}</p>
            <div className="tw-range" style={{ '--tw-from': `${(range[0] / last) * 100}%`, '--tw-to': `${(range[1] / last) * 100}%` } as CSSProperties}>
              <input id="tw-from" type="range" min={0} max={last} step={1} value={range[0]} aria-label="Compare from release"
                aria-valuetext={from ?? ''} onChange={(e) => setRange(([, b]) => [Math.min(Number(e.target.value), b - 1), b])} />
              <input id="tw-to" type="range" min={0} max={last} step={1} value={range[1]} aria-label="Compare to release"
                aria-valuetext={to ?? ''} onChange={(e) => setRange(([a]) => [a, Math.max(Number(e.target.value), a + 1)])} />
            </div>
            <div className="tw-range__ends" aria-hidden="true"><span>{stops[0]}</span><span>{stops[last]}</span></div>
            {massing && massingOn && massingTagged && total && (
              <>
                <ul className="tw-legend">
                  {CHANGE_CLASSES.map((c) => (
                    <li key={c}><span className="tw-swatch" style={{ background: `var(--${CHANGE_TOKEN[c]})` }} aria-hidden="true" />
                      <span>{CHANGE_LABEL[c]}</span><span className="tw-legend__n">{total[c].toLocaleString('en-CA')}</span></li>
                  ))}
                </ul>
                <p className="tw-legend__unit">
                  {inRange.length > 1
                    ? `Buildings by what the releases after ${from}, up to ${to}, did there. Counts add up each release's changes. Zoom in to see them.`
                    : `Buildings by what the ${to} release did there. Zoom in to see them.`}
                </p>
              </>
            )}
          </>
        )}
        {dwell && dwellOn ? (
          <>
            <p className="tw-pane__kicker">Average dwelling value, 2021</p>
            <ul className="tw-legend">
              {dwellingKey().map((i) => (
                <li key={i.key}><span className="tw-swatch" style={{ background: i.colour }} aria-hidden="true" />
                  <span>{i.label}</span></li>
              ))}
            </ul>
            <p className="tw-legend__unit">Owners’ estimate of home and land, by census area. Not an assessment.</p>
          </>
        ) : (
        <>
        <div className="tw-seg" role="group" aria-label="Colour tiles by">
          {(['verdict', 'edition', 'changes'] as Mode[]).filter((m) => m !== 'changes' || bands.length > 1).map((m) => (
            <button key={m} type="button" className="ndy-tag ndy-tag--compact ndy-tag--on-night" aria-pressed={mode === m}
              onClick={() => { modePicked.current = true; setMode(m); }}>{MODE_LABEL[m]}</button>
          ))}
        </div>
        {mode === 'changes' ? (
          <>
            <p className="tw-pane__kicker">Footprints changed per tile{from && to ? `, ${from} to ${to}` : ''}</p>
            <ul className="tw-legend">
              {bands.map((b, i) => (
                <li key={b.key}><span className="tw-swatch" style={{ background: CHANGE_BAND_COLOURS[i] }} aria-hidden="true" />
                  <span>{b.label}</span><span className="tw-legend__n">{b.count}</span></li>
              ))}
            </ul>
          </>
        ) : (
          <>
            <div className="tw-seg" role="group" aria-label="File format">
              {(['skp', 'dwg'] as Format[]).map((f) => (
                <button key={f} type="button" className="ndy-tag ndy-tag--compact ndy-tag--on-night" aria-pressed={format === f}
                  onClick={() => setFormat(f)}>{FORMAT_LABEL[f]}</button>
              ))}
            </div>
            <p className="tw-pane__kicker">
              {mode === 'verdict' ? `${FORMAT_LABEL[format]} file against later releases` : `${FORMAT_LABEL[format]} file cut from`}
            </p>
            <ul className="tw-legend">
              {legend.map((i) => (
                <li key={i.key}><span className="tw-swatch" style={{ background: i.colour }} aria-hidden="true" />
                  <span>{i.label}</span><span className="tw-legend__n">{i.count}</span></li>
              ))}
            </ul>
          </>
        )}
        </>
        )}
        {dev && devOn && (
          <>
            <p className="tw-pane__kicker tw-legend__heading">Developments</p>
            <ul className="tw-legend">
              {STATUS_ORDER.filter((st) => cofaOn || st !== 'cofa').map((st) => (
                <li key={st}><span className="tw-swatch" style={{ background: `var(--${STATUS_TOKEN[st]})` }} aria-hidden="true" />
                  <span>{STATUS_LABEL[st]}</span><span className="tw-legend__n">{dev.by_status[st] ?? 0}</span></li>
              ))}
            </ul>
          </>
        )}
        </div>
      </section>
      {selected && <TilePanel name={selected} detail={detail} onClose={() => select(null)} />}
    </div>
  );
}

import type { ExpressionSpecification, FilterSpecification } from 'maplibre-gl';
import { resolveColour } from './colours';

/** developments.json, written by the nightly run next to developments.pmtiles. */
export interface DevInfo {
  version: number;
  content_sha256: string;
  built_at: string;
  sites: number;
  by_status: Record<Status, number>;
  with_massing_changes: number;
  not_placed: number;
  outside_grid: number;
  hidden_expired: number;
  unknown_labels: string[];
  /** The status lists by group, and the application types counted as minor variances or consents. */
  status_lists?: Record<string, string[]>;
  cofa_types?: string[];
  /** Building permits (absent in a sidecar from before them). */
  built_since_release?: number;
  in_release?: number;
  aged_out?: number;
  permits_not_placed?: number;
  unknown_permit_labels?: { work: string[]; status: string[] };
}

/** Physical first: what is being built, then what was built, then the applications by how contested they are. */
export const STATUS_ORDER = ['under_construction', 'recently_built', 'appealed', 'under_review', 'approved', 'cofa'] as const;
export type Status = (typeof STATUS_ORDER)[number];

export const STATUS_LABEL: Record<Status, string> = {
  under_construction: 'Under construction', recently_built: 'Recently built', appealed: 'Appealed', under_review: 'Under review', approved: 'Approved', cofa: 'Minor variance or consent',
};

/** Warm steps only for what is contested or still moving; approved stays cool, minor variances stay grey. The two permit
 *  stages sit outside the height ramp: near-white for what is going up, magenta for what is finished but not yet in a
 *  release. The basemap is black in both themes, so both are fixed colours. */
export const STATUS_TOKEN: Record<Status, string> = {
  under_construction: 'on-night', recently_built: 'dev-built', appealed: 'ramp-4', under_review: 'ramp-3', approved: 'ramp-1', cofa: 'on-night-3',
};

/** Dots below this zoom, blocks from it (the tile file's dots and blocks layers). */
export const DEV_BLOCK_MIN = 13;

export const AIC_URL = 'https://www.toronto.ca/city-government/planning-development/application-information-centre/';
/** The City's building permit status search. The permit tables carry no per-permit link. */
export const PERMIT_SEARCH_URL = 'https://secure.toronto.ca/ApplicationStatus/setup.do?action=init';
const SHORT_MAX = 140;
const AFTER = 'A change here may be this project or something else on the lot.';

const isStatus = (s: unknown): s is Status => typeof s === 'string' && (STATUS_ORDER as readonly string[]).includes(s);

/** True only for a real sidecar with at least one site. */
export function devAvailable(x: unknown): x is DevInfo {
  if (!x || typeof x !== 'object') return false;
  const { sites, by_status } = x as Record<string, unknown>;
  return typeof sites === 'number' && sites > 0 && !!by_status && typeof by_status === 'object';
}

export function statusColourExpr(tokens: Record<string, string>): ExpressionSpecification {
  const pairs = STATUS_ORDER.flatMap((s) => [s, resolveColour(`var(--${STATUS_TOKEN[s]})`, tokens)]);
  return ['match', ['get', 'status'], ...pairs, resolveColour('var(--strong)', tokens)] as unknown as ExpressionSpecification;
}

/** Minor variances and consents are hidden unless the toggle is on. */
export function devFilter(showCofa: boolean): FilterSpecification {
  return showCofa ? true : ['==', ['get', 'cofa'], false];
}

interface CrossRelease { year: string; added: number; reshaped: number; removed: number }
/** `pending`: the newest release is published but its comparison has not run, so nothing is known yet. */
export interface Crossref { checked_against: string | null; releases: CrossRelease[]; pending?: string }

export function crossrefLine(c: Crossref): string {
  if (c.pending) return `The ${c.pending} massing release has not been compared yet, so changes on this lot are not known.`;
  if (c.releases.length) {
    const parts = c.releases.map((r) => {
      const counts = (['added', 'reshaped', 'removed'] as const).filter((k) => r[k] > 0).map((k) => `${r[k]} ${k}`);
      return [`${r.year} release`, ...counts].join(', ');
    });
    return `Massing changes on this lot since the application: ${parts.join('; ')}. ${AFTER}`;
  }
  if (c.checked_against) return `No massing changes on this lot since the application (checked against ${c.checked_against}). ${AFTER}`;
  return `No massing release is newer than this application yet. ${AFTER}`;
}

export interface AppLine {
  heading: string;
  status: string;
  dates: string;
  address: string;
  short: string;
  description: string;
  href: string;
  linkText: string;
}

const str = (v: unknown): string => (typeof v === 'string' ? v : '');
const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

function parse(v: unknown): unknown {
  if (typeof v !== 'string') return null;
  try { return JSON.parse(v); } catch { return null; }
}

function asCrossref(v: unknown): Crossref | null {
  if (!v || typeof v !== 'object') return null;
  const { checked_against, releases } = v as Record<string, unknown>;
  if (!Array.isArray(releases)) return null;
  const rs = releases.filter((r): r is Record<string, unknown> => !!r && typeof r === 'object').map((r) => ({
    year: str(r.year), added: num(r.added) ?? 0, reshaped: num(r.reshaped) ?? 0, removed: num(r.removed) ?? 0 }));
  const { pending } = v as Record<string, unknown>;
  return { checked_against: typeof checked_against === 'string' ? checked_against : null, releases: rs,
    ...(typeof pending === 'string' && pending ? { pending } : {}) };
}

function appLine(a: Record<string, unknown>): AppLine {
  const number = str(a.number);
  const url = str(a.url);
  const safe = /^https:\/\//.test(url);
  const description = str(a.description);
  const dates = [a.submitted ? `Submitted ${str(a.submitted)}` : '',
    a.milestone ? `${str(a.milestone)}${a.milestone_date ? ` ${str(a.milestone_date)}` : ''}` : ''].filter(Boolean).join(' · ');
  return {
    heading: [number, str(a.type)].filter(Boolean).join(' · '),
    status: str(a.status),
    dates,
    address: str(a.address),
    short: cut(description),
    description,
    href: safe ? url : AIC_URL,
    linkText: safe ? "Open on the City's site" : `Search for ${number} on the City's site`,
  };
}

export type PermitLine = AppLine;

const cut = (d: string) => (d.length > SHORT_MAX ? `${d.slice(0, SHORT_MAX).trimEnd()}…` : d);

function permitLine(p: Record<string, unknown>): PermitLine {
  const number = str(p.number);
  const description = str(p.description);
  return {
    heading: [number, str(p.work)].filter(Boolean).join(' · '),
    status: [str(p.status), str(p.structure)].filter(Boolean).join(' · '),
    dates: [p.issued ? `Issued ${str(p.issued)}` : '', p.completed ? `Completed ${str(p.completed)}` : ''].filter(Boolean).join(' · '),
    address: str(p.address),
    short: cut(description),
    description,
    href: PERMIT_SEARCH_URL,
    linkText: `Search for ${number} on the City's site`,
  };
}

function records(v: unknown): Record<string, unknown>[] {
  const raw = parse(v);
  return Array.isArray(raw) ? raw.filter((a): a is Record<string, unknown> => !!a && typeof a === 'object') : [];
}

const metres = (h: number) => `${Number(h.toFixed(1))} m`;

/** Popup content for a block or a dot: permits first, then applications. Everything is plain text; bad JSON in a feature
 *  gives empty lists. */
export function siteLines(props: Record<string, unknown>): {
  heading: string; lines: string[]; permits: PermitLine[]; apps: AppLine[]; crossref: string;
} {
  const heading = isStatus(props.status) ? STATUS_LABEL[props.status] : 'Development site';
  const h = num(props.height);
  const src = [str(props.height_src), props.height_from ? `in ${str(props.height_from)}` : ''].filter(Boolean).join(', ');
  const lines = h === null ? [] : [`Height ${metres(h)}${src ? ` (${src})` : ''}`];
  const c = asCrossref(parse(props.crossref));
  return { heading, lines, permits: records(props.permits).map(permitLine), apps: records(props.apps).map(appLine),
    crossref: c ? crossrefLine(c) : '' };
}

/** `?at=lon,lat,zoom` from a changelog link. Toronto-ish bounds only; the zoom is clamped to 10–18. */
export function atParam(search: string): { lon: number; lat: number; zoom: number } | null {
  const at = new URLSearchParams(search).get('at');
  if (!at) return null;
  const parts = at.split(',');
  if (parts.length !== 3) return null;
  const [lon, lat, zoom] = parts.map((p) => (p.trim() === '' ? NaN : Number(p)));
  if (![lon, lat, zoom].every(Number.isFinite)) return null;
  if (lat < 40 || lat > 50 || lon < -90 || lon > -70) return null;
  return { lon, lat, zoom: Math.min(18, Math.max(10, zoom)) };
}

/** A page opened with an `?at=` link, as a development application or permit gives, starts with Developments on so the
 *  site it points at is drawn; any other page load starts with them off. */
export function devStartsOn(search: string): boolean {
  return atParam(search) !== null;
}

/** Tile badges ("changes coming", "built since release") show from this zoom. */
export const BADGE_MIN = 11;

/** One badge per tile with a count under `key` (tiles.geojson's `coming` or `built`), at the centre of the tile's
 *  bounding box. */
interface BadgeSource { features: { geometry: unknown; properties?: Record<string, unknown> | null }[] }

export function tileBadges(fc: BadgeSource, key: 'coming' | 'built'): { name: string; count: number; lon: number; lat: number }[] {
  const out: { name: string; count: number; lon: number; lat: number }[] = [];
  for (const f of fc.features) {
    const count = Number(f.properties?.[key] ?? 0);
    const coords = (f.geometry as { coordinates?: unknown } | null)?.coordinates;
    if (!(count > 0) || !Array.isArray(coords)) continue;
    const pts = coords.flat(3) as number[];
    const xs = pts.filter((_, i) => i % 2 === 0);
    const ys = pts.filter((_, i) => i % 2 === 1);
    if (!xs.length) continue;
    out.push({ name: String(f.properties?.name ?? ''), count,
      lon: (Math.min(...xs) + Math.max(...xs)) / 2, lat: (Math.min(...ys) + Math.max(...ys)) / 2 });
  }
  return out;
}

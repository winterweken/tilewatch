/** What the tile panel says about each file. */
import type { TwEvent } from '../../lib/events';
import type { Verdict } from './colours';
import { STATUS_LABEL, STATUS_ORDER, type Crossref, type Status } from './developments';

export interface Since {
  added: number; reshaped: number; removed: number; height_changed: number; max_zeroed: number; src_relabel: number;
  surf_zeroed: number; msl_zeroed: number;
}
/** One file's verdict, as the export writes it (tilewatch.verdicts.verdict). */
export interface VerdictDetail {
  status: Verdict;
  edition: string | null;
  latest: string | null;
  changed_in: { old: string; new: string; added: number; reshaped: number; removed: number }[];
  /** The city-wide re-traces since the file's edition: they never make it stale. Absent in data from before them. */
  redrawn_in?: { old: string; new: string; added: number; reshaped: number; removed: number }[];
  since: Since;
  missing: [string, string][];
}

export interface FileDetail {
  url: string;
  /** False when the tile's current link has not been checked successfully yet (e.g. it just moved). */
  checked?: boolean;
  present: boolean;
  last_modified: string | null;
  size: number | null;
  edition: string | null;
  served_in: number[];
  history: { folder_year: number; last_modified: string | null; size: number | null; same_as_current: boolean }[];
  /** Absent in data exported before Phase 2. */
  verdict?: VerdictDetail;
}
/** One development site on a tile, as the export writes it (developments.sites.json). */
export interface SiteEntry {
  site_id: number;
  status: Status;
  cofa: boolean;
  height: number;
  height_src: string;
  numbers: string[];
  address: string;
  at: string;
  crossref: Crossref;
  /** Permit numbers and the two badges (absent in a sites file from before permits). */
  permits?: string[];
  built?: boolean;
  coming?: boolean;
}
/** `sites` is absent in data exported before the development applications. */
export interface TileDetail {
  name: string; folder: number | null; skp: FileDetail; dwg: FileDetail; events: TwEvent[]; sites?: SiteEntry[];
}
/** The fetched facts, only while they are the selected tile's: a slower earlier request must never fill a new tile's panel. */
export function detailFor(name: string, detail: TileDetail | null): TileDetail | null {
  return detail && detail.name === name ? detail : null;
}

export interface PanelRow { format: 'SketchUp' | 'AutoCAD'; folder: number | null; file: FileDetail }

export const day = (iso: string) =>
  new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });

export const megabytes = (bytes: number) => `${(bytes / 1e6).toFixed(1)} MB`;

export function panelRows(t: TileDetail): PanelRow[] {
  return [
    { format: 'SketchUp', folder: t.folder, file: t.skp },
    { format: 'AutoCAD', folder: t.folder, file: t.dwg },
  ];
}

export function rowLine(r: PanelRow): string {
  const f = r.file;
  if (f.checked === false) return `Folder ${r.folder ?? '?'} · not checked yet`;
  if (!f.present) return `Folder ${r.folder ?? '?'} · file not served`;
  const parts = [`Folder ${r.folder ?? '?'}`, f.last_modified ? `file ${day(f.last_modified)}` : 'file has no date'];
  if (f.edition) parts.push(f.edition === 'pre-2016' ? 'before 2016' : `${f.edition} edition`);
  if (f.size != null) parts.push(megabytes(f.size));
  if (f.served_in.length) parts.push(`same file in ${f.served_in.join(', ')}`);
  return parts.join(' · ');
}

export function historyLine(f: FileDetail): string {
  const same = f.served_in.length ? f.served_in.join(', ') : 'no other year folder';
  return `Same file in: ${same}. Year folders with a file: ${f.history.map((h) => h.folder_year).join(', ')}.`;
}

/** The panel's 'File date' value. */
export function fileDateLabel(f: FileDetail): string {
  if (f.checked === false) return 'not checked yet';
  if (f.last_modified) return day(f.last_modified);
  return f.present ? 'no date' : 'not served';
}

const release = (e: string) => (e === 'pre-2016' ? 'the 2016 release' : `the ${e} release`);
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** The verdict in one sentence: what it is and why. */
export function verdictLine(v: VerdictDetail): string {
  if (v.status === 'current') return `Current: cut from ${release(v.edition ?? v.latest ?? '')}`;
  if (v.status === 'unchanged') return `Old, unchanged: no footprint changes since ${release(v.edition!)}`;
  if (v.status === 'redrawn') {
    const years = (v.redrawn_in ?? []).map((p) => p.new);
    const by = years.length ? `the City redrew the city for ${years.join(' and ')}` : 'the City has redrawn the city';
    return `Old, redrawn since: ${by}, so footprints cannot say what changed since ${release(v.edition!)}`;
  }
  if (v.status === 'stale') {
    const parts = (['added', 'reshaped', 'removed'] as const).filter((k) => v.since[k]).map((k) => `${v.since[k]} ${k}`);
    return `Stale: ${parts.join(', ')} since ${release(v.edition!)}`;
  }
  if (!v.edition) return 'Not known yet: the file has no date';
  const runs = v.missing.map(([a, b]) => `${a}→${b}`);
  return runs.length === 1
    ? `Not known yet: the ${runs[0]} comparison hasn't run`
    : `Not known yet: the ${runs.join(', ')} comparisons haven't run`;
}

/** Height and attribute findings since the file's edition. They sit beside the verdict and never set it. */
export function heightLine(s: Since): string | null {
  const parts = [
    s.height_changed && plural(s.height_changed, 'height change', 'height changes'),
    s.max_zeroed && plural(s.max_zeroed, 'maximum height zeroed', 'maximum heights zeroed'),
    s.src_relabel && plural(s.src_relabel, 'height-source relabel', 'height-source relabels'),
    s.surf_zeroed && plural(s.surf_zeroed, 'ground elevation zeroed', 'ground elevations zeroed'),
    s.msl_zeroed && plural(s.msl_zeroed, 'height above sea level zeroed', 'heights above sea level zeroed'),
  ].filter(Boolean);
  return parts.length ? `Also since then: ${parts.join(', ')}` : null;
}

/** The tile's "changes coming" line: open applications other than minor variances and consents, and permits under
 *  construction, as on the map's badge. A sites file from before permits has no `coming`: its non-C of A sites count. */
export function comingLine(sites: SiteEntry[]): string | null {
  const n = sites.filter((x) => x.coming ?? !x.cofa).length;
  return n ? `Changes coming: ${plural(n, 'site', 'sites')}` : null;
}

/** The tile's "built since release" line: sites with a recently built permit not yet in a massing release. */
export function builtLine(sites: SiteEntry[]): string | null {
  const n = sites.filter((x) => x.built).length;
  return n ? `Built since release: ${plural(n, 'site', 'sites')}` : null;
}

/** Permit numbers first, then application numbers. */
export function siteNumbers(x: SiteEntry): string[] {
  return [...(x.permits ?? []), ...x.numbers];
}

/** A height never stands without its source: "35 m stated", "176 m from 55 storeys", or "height not stated". */
function heightShort(x: SiteEntry): string {
  const src = x.height_src ?? '';
  if (!src || src === 'not stated') return 'height not stated';
  const m = `${Number(x.height.toFixed(1))} m`;
  if (src.startsWith('stated')) return `${m} stated`;
  const storeys = /^from (\d+) storeys/.exec(src);
  return storeys ? `${m} from ${storeys[1]} storeys` : `${m} (${src})`;
}

/** One site in a tile's list: where, how far along, how tall, and whether the massing changed there since. */
export function siteRow(x: SiteEntry): string {
  const parts = [x.address || siteNumbers(x)[0] || `Site ${x.site_id}`, STATUS_LABEL[x.status] ?? x.status, heightShort(x)];
  if (x.crossref?.releases?.length) parts.push('massing changed');
  return parts.join(' · ');
}

/** Map link for a site row; null unless `at` looks like lon,lat,zoom. */
export function siteHref(x: SiteEntry): string | null {
  return /^-?\d+(\.\d+)?,-?\d+(\.\d+)?,\d+(\.\d+)?$/.test(x.at) ? `/?at=${x.at}` : null;
}

/** Physical stages first (under construction, recently built), then the most contested applications, minor variances
 *  last; taller first within a status. */
export function sortSites(sites: SiteEntry[]): SiteEntry[] {
  const rank = (x: SiteEntry) => { const i = STATUS_ORDER.indexOf(x.status); return i < 0 ? STATUS_ORDER.length : i; };
  return [...sites].sort((a, b) => rank(a) - rank(b) || b.height - a.height || a.site_id - b.site_id);
}

/** What the tile panel says about each file. */
import type { TwEvent } from '../../lib/events';
import type { Verdict } from './colours';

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
export interface TileDetail { name: string; folder: number | null; skp: FileDetail; dwg: FileDetail; events: TwEvent[] }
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

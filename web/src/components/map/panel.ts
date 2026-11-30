/** What the tile panel says about each file. */
import type { TwEvent } from '../../lib/events';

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

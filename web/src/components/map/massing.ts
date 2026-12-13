import type { ExpressionSpecification } from 'maplibre-gl';

export interface MassingInfo {
  year: string; sha256: string; buildings: number; built_at: string; faces?: boolean;
  /** The release comparisons the shapes' `ch` covers, oldest first; absent in a tile file built before them. */
  changes?: { old: string; new: string }[];
  /** How many removed footprints the `removed` layer holds; 0 or absent means the layer is not there. */
  removed?: number;
}

/** True only for a real sidecar: a 4-digit year and at least one building. */
export function massingAvailable(info: unknown): info is MassingInfo {
  if (!info || typeof info !== 'object') return false;
  const { year, buildings } = info as Record<string, unknown>;
  return typeof year === 'string' && /^\d{4}$/.test(year) && typeof buildings === 'number' && buildings > 0;
}

/** The colour of a building no picked release changed; the height is read from the shape, not the colour. */
export const BUILDING_TOKEN = 'on-night-2';

export type ChangeClass = 'added' | 'reshaped' | 'removed';
export const CHANGE_CLASSES: ChangeClass[] = ['added', 'reshaped', 'removed'];
export const CHANGE_LABEL: Record<ChangeClass, string> = { added: 'Added', reshaped: 'Reshaped', removed: 'Removed' };
/** Added and reshaped colour the buildings; removed colours the footprints left on the ground. */
export const CHANGE_TOKEN: Record<ChangeClass, string> = { added: 'lime', reshaped: 'ramp-3', removed: 'ramp-4' };
/** How massing_tiles.CHANGE_CODE writes a class after the year in a shape's `ch` ("2023a"). */
const CHANGE_CODE = { added: 'a', reshaped: 'r' } as const;

/** The comparisons a tile file can colour by, newest first; none for a file built before `ch`. */
export function changePairs(info: MassingInfo | null): { old: string; new: string }[] {
  const ok = (p: unknown): p is { old: string; new: string } =>
    !!p && typeof p === 'object' && /^\d{4}$/.test(String((p as { old?: unknown }).old)) && /^\d{4}$/.test(String((p as { new?: unknown }).new));
  return Array.isArray(info?.changes) ? info.changes.filter(ok).sort((a, b) => b.new.localeCompare(a.new)) : [];
}

/** Building colour: what the picked release did where the shape stands, else the plain building colour. */
export function massingColourExpr(year: string | string[] | null, tokens: Record<string, string>): ExpressionSpecification | string {
  const plain = tokens[BUILDING_TOKEN];
  const years = typeof year === 'string' ? [year] : year ?? [];
  if (!years.length) return plain;
  const ch = ['coalesce', ['get', 'ch'], ''];
  // Over several releases, added wins: a building added in the range was not there at its start, whatever came after.
  const has = (code: string) => {
    const tests = years.map((y) => ['in', `${y}${code}`, ch]);
    return tests.length === 1 ? tests[0] : ['any', ...tests];
  };
  return ['case', has(CHANGE_CODE.added), tokens[CHANGE_TOKEN.added], has(CHANGE_CODE.reshaped), tokens[CHANGE_TOKEN.reshaped],
    plain] as unknown as ExpressionSpecification;
}

/** The releases a range covers: every release after `from`, up to and including `to`, oldest first. Each is the newer
 *  side of one comparison, so a range's changes are those comparisons taken together. */
export function rangeYears(pairs: { old: string; new: string }[], from: string | null, to: string | null): string[] {
  if (!from || !to) return [];
  return pairs.map((p) => p.new).filter((y) => y > from && y <= to).sort();
}

/** Every release the comparisons name, oldest first: the stops of the range slider. */
export function releaseStops(pairs: { old: string; new: string }[]): string[] {
  return [...new Set(pairs.flatMap((p) => [p.old, p.new]))].sort();
}

/** "Added in the 2019 release", newest first, from a shape's `ch` ("2019a,2026r"). */
export function changeLines(ch: unknown): string[] {
  if (typeof ch !== 'string' || !ch) return [];
  return ch.split(',').reverse().flatMap((t) => {
    const m = /^(\d{4})([ar])$/.exec(t);
    return m ? [`${m[2] === 'a' ? 'Added' : 'Reshaped'} here in the ${m[1]} release`] : [];
  });
}

/** Extrusion height: this shape's top, else the building's average (a tile file built before roof faces), else 0. */
export function heightExpr(): ExpressionSpecification {
  return ['coalesce', ['get', 'height'], ['get', 'avg_height'], 0] as ExpressionSpecification;
}

/** The massing tiles start at z14 (massing_tiles.MIN_ZOOM); the buildings fade in from there and are fully drawn at
 * MASSING_FULL. Clicks pick buildings only from MASSING_CLICK, once they are visible enough to aim at. */
export const MASSING_MIN = 14;
export const MASSING_FULL = 14.5;
export const MASSING_CLICK = 14.25;

/** Tile fill opacity. Buildings start at z14, so the tiles dim only from there; at city scale they keep their full look.
 * With massing off this is the original 10→0.55, 14→0.22 line. */
export function tileFillOpacity(massingOn: boolean): ExpressionSpecification {
  const k = massingOn ? 0.5 : 1;
  return ['interpolate', ['linear'], ['zoom'], 10, 0.55, MASSING_MIN, 0.22, MASSING_FULL, 0.22 * k] as ExpressionSpecification;
}

const isNumber = (v: unknown): v is number => typeof v === 'number' && !Number.isNaN(v);

/** Popup lines for a building. Always names the height source, so a height is never shown without where it came from. */
export function buildingLines(
  p: { height?: number | null; avg_height?: number | null; max_height?: number | null; height_src?: string | null; ch?: unknown },
  year: string,
  faces?: boolean,
): string[] {
  const avg = isNumber(p.avg_height) ? `Average height ${p.avg_height.toFixed(1)} m` : 'Average height not given';
  const max = !isNumber(p.max_height)
    ? 'Max height not given'
    : p.max_height === 0 ? 'Max height given as 0 in this release' : `Max height ${p.max_height.toFixed(1)} m`;
  const src = p.height_src ? `Height source: ${p.height_src}` : 'Height source: not given';
  const level = faces && isNumber(p.height) ? [`This roof level ${p.height.toFixed(1)} m`] : [];
  return [...level, avg, max, src, `${year} massing release`, ...changeLines(p.ch)];
}

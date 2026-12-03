import type { ExpressionSpecification } from 'maplibre-gl';
import { resolveColour } from './colours';

export interface MassingInfo { year: string; sha256: string; buildings: number; built_at: string }

/** True only for a real sidecar: a 4-digit year and at least one building. */
export function massingAvailable(info: unknown): info is MassingInfo {
  if (!info || typeof info !== 'object') return false;
  const { year, buildings } = info as Record<string, unknown>;
  return typeof year === 'string' && /^\d{4}$/.test(year) && typeof buildings === 'number' && buildings > 0;
}

export const HEIGHT_STOPS = [[0, 'ramp-0'], [10, 'ramp-1'], [30, 'ramp-2'], [80, 'ramp-3'], [200, 'ramp-4']] as const;

/** Fill colour by average height. MapLibre has no CSS vars, so the ramp tokens are resolved to hex first. */
export function heightColourExpr(tokens: Record<string, string>): ExpressionSpecification {
  const stops = HEIGHT_STOPS.flatMap(([h, token]) => [h, resolveColour(`var(--${token})`, tokens)]);
  return ['interpolate', ['linear'], ['coalesce', ['get', 'avg_height'], 0], ...stops] as ExpressionSpecification;
}

/** Key for the building colours: one entry per HEIGHT_STOPS stop; the last stop is the top of the ramp, so it reads "200+". */
export function heightKey(): { key: string; label: string; token: string }[] {
  return HEIGHT_STOPS.map(([h, token], i) => ({ key: token, token, label: `${h}${i === HEIGHT_STOPS.length - 1 ? '+' : ''} m` }));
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
  p: { avg_height?: number | null; max_height?: number | null; height_src?: string | null },
  year: string,
): string[] {
  const avg = isNumber(p.avg_height) ? `Average height ${p.avg_height.toFixed(1)} m` : 'Average height not given';
  const max = !isNumber(p.max_height)
    ? 'Max height not given'
    : p.max_height === 0 ? 'Max height given as 0 in this release' : `Max height ${p.max_height.toFixed(1)} m`;
  const src = p.height_src ? `Height source: ${p.height_src}` : 'Height source: not given';
  return [avg, max, src, `${year} massing release`];
}

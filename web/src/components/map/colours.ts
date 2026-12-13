/**
 * Tile colours by the edition a file was cut from. A sequential ramp from ramp-0 (oldest) through ramp-1 (2021)
 * to ramp-2 (latest release). Never ramp-3/ramp-4: an old file is not a warning on its own.
 * The latest release always comes from the data (summary.latest_release), so a new release re-anchors the ramp.
 */
const OLD_ANCHOR = 2019;
const MID_ANCHOR = 2021;

const mix = (a: string, b: string, pctA: number) =>
  pctA === 100 ? `var(--${a})` : pctA === 0 ? `var(--${b})` : `color-mix(in srgb, var(--${a}) ${pctA}%, var(--${b}))`;

export function editionColour(edition: string | null | undefined, latest: string): string {
  if (!edition || edition === 'unknown') return 'var(--strong)';
  if (edition === 'pre-2016') return 'var(--ramp-0)';
  const y = Number(edition);
  const top = Number(latest);
  if (!Number.isFinite(y)) return 'var(--strong)';
  if (y <= OLD_ANCHOR) return 'var(--ramp-0)';
  if (y >= top) return 'var(--ramp-2)';
  if (y <= MID_ANCHOR) return mix('ramp-0', 'ramp-1', Math.round((100 * (MID_ANCHOR - y)) / (MID_ANCHOR - OLD_ANCHOR)));
  return mix('ramp-1', 'ramp-2', Math.round((100 * (top - y)) / (top - MID_ANCHOR)));
}

/** Tile colours by how much a release changed: none is grey, then cool to warm. Index 0 is "No changes". */
export const CHANGE_BAND_COLOURS = ['var(--strong)', 'var(--ramp-0)', 'var(--ramp-1)', 'var(--ramp-3)'];

export type Verdict = 'current' | 'unchanged' | 'redrawn' | 'stale' | 'unknown';

const VERDICT_COLOUR: Record<Verdict, string> = {
  current: 'var(--ramp-2)', unchanged: 'var(--ramp-1)', redrawn: 'var(--ramp-0)', stale: 'var(--ramp-3)', unknown: 'var(--strong)',
};

/** Tile colours by verdict. Only stale takes a warm step; "old, unchanged" and "old, redrawn since" stay cool so
 *  neither reads as a warning. */
export function verdictColour(v: Verdict | null | undefined): string {
  return (v && VERDICT_COLOUR[v]) || 'var(--strong)';
}

const hex = (h: string) => {
  const s = h.trim().replace('#', '');
  const full = s.length === 3 ? [...s].map((c) => c + c).join('') : s.slice(0, 6);
  return [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16));
};

/** sRGB mix, as CSS `color-mix(in srgb, a w, b)` does. */
export function mixHex(a: string, b: string, weightA: number): string {
  const [ca, cb] = [hex(a), hex(b)];
  return '#' + ca.map((v, i) => Math.round(v * weightA + cb[i] * (1 - weightA)).toString(16).padStart(2, '0')).join('');
}

/** A colour string from editionColour, made concrete from resolved token values (for MapLibre, which has no CSS vars). */
export function resolveColour(css: string, tokens: Record<string, string>): string {
  const v = /^var\(--([\w-]+)\)$/.exec(css);
  if (v) return tokens[v[1]].trim();
  const m = /^color-mix\(in srgb, var\(--([\w-]+)\) (\d+)%, var\(--([\w-]+)\)\)$/.exec(css);
  if (m) return mixHex(tokens[m[1]], tokens[m[3]], Number(m[2]) / 100);
  return css;
}

export const TOKEN_NAMES = ['ramp-0', 'ramp-1', 'ramp-2', 'ramp-3', 'ramp-4', 'strong', 'night', 'on-night-2', 'on-night-3', 'lime', 'on-night',
  'dev-built'] as const;

export function readTokens(el: Element = document.documentElement): Record<string, string> {
  const cs = getComputedStyle(el);
  return Object.fromEntries(TOKEN_NAMES.map((n) => [n, cs.getPropertyValue(`--${n}`).trim()]));
}

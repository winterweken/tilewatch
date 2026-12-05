import type { ExpressionSpecification } from 'maplibre-gl';

/** dwellings.json, written next to dwellings.pmtiles by the pipeline (src/tilewatch/dwellings.py). */
export interface DwellingInfo { census: string; areas: number; with_value: number; built_at: string }

export function dwellingsAvailable(info: unknown): info is DwellingInfo {
  if (!info || typeof info !== 'object') return false;
  const { census, with_value } = info as Record<string, unknown>;
  return census === '2021' && typeof with_value === 'number' && with_value > 0;
}

/** Classes by lower bound, in dollars. The breaks sit near Toronto's 2021 deciles (median about $1.05M), rounded so
 * the key reads plainly. Dark to light, so the dearer areas stand out on the night basemap. Not the height ramp: the
 * two layers can be on together and must not be read as one scale. */
export const DWELLING_CLASSES = [
  { from: 0, colour: '#2B2150', label: 'Under $700k' },
  { from: 700_000, colour: '#3F3080', label: '$700k – $900k' },
  { from: 900_000, colour: '#5841AE', label: '$900k – $1.1M' },
  { from: 1_100_000, colour: '#7A5FD6', label: '$1.1M – $1.5M' },
  { from: 1_500_000, colour: '#A58CF2', label: '$1.5M – $2.5M' },
  { from: 2_500_000, colour: '#D9CCFF', label: '$2.5M and up' },
] as const;
export const NO_FIGURE = '#3A3A38';

export function dwellingClass(value: number): number {
  let i = 0;
  while (i + 1 < DWELLING_CLASSES.length && value >= DWELLING_CLASSES[i + 1].from) i++;
  return i;
}

export function dwellingColourExpr(): ExpressionSpecification {
  const steps = DWELLING_CLASSES.slice(1).flatMap((c) => [c.from, c.colour]);
  return ['case', ['==', ['get', 'value'], null], NO_FIGURE,
    ['step', ['get', 'value'], DWELLING_CLASSES[0].colour, ...steps]] as ExpressionSpecification;
}

export function dwellingKey(): { key: string; label: string; colour: string }[] {
  return [...DWELLING_CLASSES.map((c) => ({ key: String(c.from), label: c.label, colour: c.colour })),
    { key: 'none', label: 'No figure', colour: NO_FIGURE }];
}

const DOLLARS = new Intl.NumberFormat('en-CA', { style: 'currency', currency: 'CAD', currencyDisplay: 'narrowSymbol', maximumFractionDigits: 0 });

/** Popup lines for an area. Always says the figure is the owners' own estimate, so it is never read as land value. */
export function dwellingLines(p: { dauid?: unknown; value?: unknown }): string[] {
  const head = typeof p.value === 'number'
    ? `Average dwelling value ${DOLLARS.format(p.value)}`
    : 'No figure: Statistics Canada suppresses it for small areas';
  return [head, 'Owners’ estimate, land and building, Census 2021', `Dissemination area ${String(p.dauid ?? '')}`];
}

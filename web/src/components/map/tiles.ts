import type { Verdict } from './colours';

const count = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : 0);

/** Nested file facts flattened into top-level properties: MapLibre expressions cannot read nested objects. The badge
 *  counts (`coming`, `built`) ride along for the tile badges; tiles.geojson from before them reads as 0. */
export function flatten(fc: GeoJSON.FeatureCollection): GeoJSON.FeatureCollection {
  return {
    ...fc,
    features: fc.features.map((f) => {
      type File = { edition: string | null; verdict?: Verdict | null };
      const p = f.properties as { name: string; skp: File; dwg: File; coming?: unknown; built?: unknown;
        changes?: Record<string, unknown> };
      // Footprint changes by release, as chg_<year>: absent from a tiles.geojson written before them.
      const chg = Object.fromEntries(Object.entries(p.changes ?? {}).map(([y, n]) => [`chg_${y}`, count(n)]));
      return { ...f, id: undefined, properties: {
        name: p.name,
        skp_edition: p.skp.edition ?? 'unknown', dwg_edition: p.dwg.edition ?? 'unknown',
        skp_verdict: p.skp.verdict ?? 'unknown', dwg_verdict: p.dwg.verdict ?? 'unknown',
        coming: count(p.coming), built: count(p.built), ...chg,
      } };
    }),
  };
}

/** Tiles grouped by how many footprints a release changed in them: none, then three bands whose edges come from the
 *  data (the median and the 90th percentile of the tiles that changed), so a quiet year and a redrawn city both read. */
export interface ChangeBand { key: string; label: string; min: number; count: number }
const nice = (v: number): number => {
  if (v <= 10) return Math.max(1, Math.round(v));
  const p = 10 ** Math.floor(Math.log10(v));
  return Math.round(v / (p / 2)) * (p / 2);
};
/** A tile's footprint changes over the given releases, as a MapLibre expression over its chg_<year> properties. */
export function changeCountExpr(years: string[]): unknown {
  const get = (y: string) => ['coalesce', ['get', `chg_${y}`], 0];
  return years.length === 1 ? get(years[0]) : ['+', ...years.map(get)];
}
export function changeBands(fc: GeoJSON.FeatureCollection | null, year: string | string[] | null): ChangeBand[] {
  const keys = (typeof year === 'string' ? [year] : year ?? []).map((y) => `chg_${y}`);
  if (!fc || !keys.length) return [];
  if (!fc.features.some((f) => keys.some((k) => typeof f.properties?.[k] === 'number'))) return [];
  // Over several releases a tile's count is the sum of each release's changes in it.
  const all = fc.features.map((f) => keys.reduce((s, k) => s + count(f.properties?.[k]), 0));
  const some = all.filter((n) => n > 0).sort((a, b) => a - b);
  const mid = some.length ? nice(some[Math.floor(some.length / 2)]) : 1;
  const top = Math.max(mid + 1, some.length ? nice(some[Math.floor(some.length * 0.9)]) : 2);
  const edges = [1, mid + 1, top + 1];
  const labels = [mid > 1 ? `1 to ${mid.toLocaleString('en-CA')}` : '1',
    top > mid + 1 ? `${(mid + 1).toLocaleString('en-CA')} to ${top.toLocaleString('en-CA')}` : `${top.toLocaleString('en-CA')}`,
    `Over ${top.toLocaleString('en-CA')}`];
  const bands: ChangeBand[] = [{ key: 'none', label: 'No changes', min: 0, count: all.filter((n) => n === 0).length }];
  edges.forEach((min, i) => {
    const max = edges[i + 1] ?? Infinity;
    bands.push({ key: `band${i}`, label: labels[i], min, count: all.filter((n) => n >= min && n < max).length });
  });
  return bands;
}

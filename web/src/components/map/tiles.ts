import type { Verdict } from './colours';

const count = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : 0);

/** Nested file facts flattened into top-level properties: MapLibre expressions cannot read nested objects. The badge
 *  counts (`coming`, `built`) ride along for the tile badges; tiles.geojson from before them reads as 0. */
export function flatten(fc: GeoJSON.FeatureCollection): GeoJSON.FeatureCollection {
  return {
    ...fc,
    features: fc.features.map((f) => {
      type File = { edition: string | null; verdict?: Verdict | null };
      const p = f.properties as { name: string; skp: File; dwg: File; coming?: unknown; built?: unknown };
      return { ...f, id: undefined, properties: {
        name: p.name,
        skp_edition: p.skp.edition ?? 'unknown', dwg_edition: p.dwg.edition ?? 'unknown',
        skp_verdict: p.skp.verdict ?? 'unknown', dwg_verdict: p.dwg.verdict ?? 'unknown',
        coming: count(p.coming), built: count(p.built),
      } };
    }),
  };
}

import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { editionColour, mixHex, resolveColour, TOKEN_NAMES } from '../src/components/map/colours';
import { legendItems } from '../src/components/map/legend';
import { builtLine, comingLine, panelRows, rowLine, siteNumbers, siteRow, sortSites, type SiteEntry } from '../src/components/map/panel';

const EDITIONS = ['pre-2016', '2016', '2017', '2018', '2019', '2020', '2021', '2022', '2023', '2025', 'unknown', null];

describe('editionColour', () => {
  it('maps the anchor editions to ramp steps', () => {
    expect(editionColour('2019', '2025')).toBe('var(--ramp-0)');
    expect(editionColour('pre-2016', '2025')).toBe('var(--ramp-0)');
    expect(editionColour('2021', '2025')).toBe('var(--ramp-1)');
    expect(editionColour('2025', '2025')).toBe('var(--ramp-2)');
  });
  it('greys out files with no date', () => {
    expect(editionColour(null, '2025')).toBe('var(--strong)');
    expect(editionColour('unknown', '2025')).toBe('var(--strong)');
  });
  it('interpolates years in between', () => {
    expect(editionColour('2020', '2025')).toBe('color-mix(in srgb, var(--ramp-0) 50%, var(--ramp-1))');
    expect(editionColour('2023', '2025')).toBe('color-mix(in srgb, var(--ramp-1) 50%, var(--ramp-2))');
  });
  it('never uses the warning colours', () => {
    for (const e of EDITIONS) {
      expect(editionColour(e, '2025')).not.toMatch(/ramp-3|ramp-4/);
    }
  });
});

describe('resolveColour', () => {
  const tokens = { 'ramp-0': '#2f2bff', 'ramp-1': '#00b3a4', 'ramp-2': '#9be22d', strong: '#858279' };
  it('resolves tokens and mixes', () => {
    expect(resolveColour('var(--ramp-1)', tokens)).toBe('#00b3a4');
    expect(resolveColour(editionColour('2020', '2025'), tokens)).toBe(mixHex('#2f2bff', '#00b3a4', 0.5));
    expect(mixHex('#000000', '#ffffff', 0.5)).toBe('#808080');
  });
});

describe('legendItems', () => {
  it('lists editions oldest first with counts', () => {
    const items = legendItems({ '2025': 59, '2021': 93, unknown: 1 }, '2025');
    expect(items.map((i) => i.label)).toEqual(['2021 edition', '2025 edition', 'No date']);
    expect(items[0]).toEqual({ key: '2021', label: '2021 edition', count: 93, colour: 'var(--ramp-1)' });
  });
});

describe('tile panel', () => {
  const tile = JSON.parse(readFileSync(new URL('../fixtures/data/tiles/50G_NORTH3.json', import.meta.url), 'utf8'));
  it('describes the SketchUp file of 50G_NORTH3', () => {
    const [skp, dwg] = panelRows(tile);
    expect(skp.format).toBe('SketchUp');
    expect(rowLine(skp)).toBe('Folder 2025 · file 19 Nov 2021 · 2021 edition · 20.2 MB · same file in 2021, 2022, 2023, 2025');
    expect(dwg.format).toBe('AutoCAD');
    expect(rowLine(dwg)).toMatch(/^Folder 2025 · file 19 Nov 2020 · 2020 edition · /);
  });
});

import { historyLine } from '../src/components/map/panel';

describe('historyLine', () => {
  const tile = JSON.parse(readFileSync(new URL('../fixtures/data/tiles/50G_NORTH3.json', import.meta.url), 'utf8'));
  it('says which year folders have a file, not which were checked', () => {
    expect(historyLine(tile.skp)).toBe(
      'Same file in: 2021, 2022, 2023, 2025. Year folders with a file: 2016, 2017, 2018, 2019, 2020, 2021, 2022, 2023, 2025.');
  });
});

import { fileDateLabel } from '../src/components/map/panel';

describe('a link not checked yet', () => {
  const unchecked = { url: 'https://x/2026/SketchUp/A.skp', checked: false, present: false, last_modified: null, size: null,
    edition: null, served_in: [], history: [] };
  it('says so instead of "not served"', () => {
    expect(rowLine({ format: 'SketchUp', folder: 2026, file: unchecked })).toBe('Folder 2026 · not checked yet');
    expect(fileDateLabel(unchecked)).toBe('not checked yet');
  });
  it('keeps the old wording for checked files', () => {
    expect(fileDateLabel({ ...unchecked, checked: true })).toBe('not served');
    expect(fileDateLabel({ ...unchecked, checked: true, present: true })).toBe('no date');
  });
});

import { detailFor } from '../src/components/map/panel';

describe('switching tiles', () => {
  const first = { name: '52K', folder: 2025, events: [] } as unknown as Parameters<typeof detailFor>[1];

  it('does not show the previous tile’s facts under the new name', () => {
    expect(detailFor('53K', first)).toBeNull();
  });

  it('shows the facts once they belong to the selected tile', () => {
    expect(detailFor('52K', first)).toBe(first);
  });
});

import { verdictColour } from '../src/components/map/colours';
import { verdictLegend } from '../src/components/map/legend';
import { heightLine, verdictLine, type VerdictDetail } from '../src/components/map/panel';

const ZERO = { added: 0, reshaped: 0, removed: 0, height_changed: 0, max_zeroed: 0, src_relabel: 0, surf_zeroed: 0,
  msl_zeroed: 0 };
const v = (over: Partial<VerdictDetail>): VerdictDetail =>
  ({ status: 'unchanged', edition: '2021', latest: '2025', changed_in: [], since: { ...ZERO }, missing: [], ...over });

describe('verdictColour', () => {
  it('uses the agreed ramp steps', () => {
    expect(verdictColour('current')).toBe('var(--ramp-2)');
    expect(verdictColour('unchanged')).toBe('var(--ramp-1)');
    expect(verdictColour('redrawn')).toBe('var(--ramp-0)');
    expect(verdictColour('stale')).toBe('var(--ramp-3)');
    expect(verdictColour('unknown')).toBe('var(--strong)');
    expect(verdictColour(null)).toBe('var(--strong)');
  });
  it('never uses ramp-4', () => {
    for (const s of ['current', 'unchanged', 'redrawn', 'stale', 'unknown', null, undefined] as const) {
      expect(verdictColour(s)).not.toMatch(/ramp-4/);
    }
  });
});

describe('editionColour follows the latest release in the data', () => {
  it('re-anchors on a new release', () => {
    expect(editionColour('2025', '2026')).not.toBe('var(--ramp-2)');
    expect(editionColour('2026', '2026')).toBe('var(--ramp-2)');
  });
});

describe('verdictLegend', () => {
  it('lists the five verdicts in a fixed order with counts', () => {
    const items = verdictLegend({ stale: 7, current: 59, unknown: 0, unchanged: 99, redrawn: 3 });
    expect(items.map((i) => i.label)).toEqual(['Current', 'Old, unchanged', 'Old, redrawn since', 'Stale', 'Not known yet']);
    expect(items.map((i) => i.count)).toEqual([59, 99, 3, 7, 0]);
    expect(items[2].colour).toBe('var(--ramp-0)');
    expect(items[3].colour).toBe('var(--ramp-3)');
  });
});

describe('verdictLine', () => {
  it('says what each verdict means', () => {
    expect(verdictLine(v({ status: 'current', edition: '2025' }))).toBe('Current: cut from the 2025 release');
    expect(verdictLine(v({}))).toBe('Old, unchanged: no footprint changes since the 2021 release');
    expect(verdictLine(v({ status: 'redrawn', redrawn_in: [{ old: '2025', new: '2026', added: 38, reshaped: 303, removed: 133 }] })))
      .toBe('Old, redrawn since: the City redrew the city for 2026, so footprints cannot say what changed since the 2021 release');
    expect(verdictLine(v({ status: 'redrawn' })))
      .toBe('Old, redrawn since: the City has redrawn the city, so footprints cannot say what changed since the 2021 release');
    expect(verdictLine(v({ status: 'stale', since: { ...ZERO, added: 38, reshaped: 2, removed: 13 } })))
      .toBe('Stale: 38 added, 2 reshaped, 13 removed since the 2021 release');
    expect(verdictLine(v({ status: 'stale', since: { ...ZERO, added: 5 } }))).toBe('Stale: 5 added since the 2021 release');
    expect(verdictLine(v({ status: 'unknown', edition: '2019', missing: [['2019', '2020']] })))
      .toBe("Not known yet: the 2019→2020 comparison hasn't run");
    expect(verdictLine(v({ status: 'unknown', edition: null }))).toBe('Not known yet: the file has no date');
  });
});

describe('heightLine', () => {
  it('is null when nothing else changed', () => {
    expect(heightLine({ ...ZERO, added: 4 })).toBeNull();
  });
  it('lists the non-zero findings', () => {
    expect(heightLine({ ...ZERO, height_changed: 3, src_relabel: 289, surf_zeroed: 291 }))
      .toBe('Also since then: 3 height changes, 289 height-source relabels, 291 ground elevations zeroed');
    expect(heightLine({ ...ZERO, height_changed: 1 })).toBe('Also since then: 1 height change');
  });
});

describe('50G_NORTH3 from the export', () => {
  const tile = JSON.parse(readFileSync(new URL('../fixtures/data/tiles/50G_NORTH3.json', import.meta.url), 'utf8'));
  it('reads its SketchUp verdict back to the 2021 release', () => {
    expect(verdictLine(tile.skp.verdict)).toMatch(/^Stale: .* since the 2021 release$/);
  });
});

import { BUILDING_TOKEN, buildingLines, heightExpr, massingAvailable, tileFillOpacity } from '../src/components/map/massing';

describe('massing', () => {
  it('needs a real sidecar', () => {
    expect(massingAvailable(null)).toBe(false);
    expect(massingAvailable({ year: '2025', buildings: 0 })).toBe(false);
    expect(massingAvailable({ year: '2025', sha256: 'a', buildings: 5, built_at: 'x' })).toBe(true);
  });
  it('extrudes by the shape height, then the building average, then 0', () => {
    expect(heightExpr()).toEqual(['coalesce', ['get', 'height'], ['get', 'avg_height'], 0]);
  });
  it('dims the tile colours only from z14, where buildings start', () => {
    expect(tileFillOpacity(false)).toEqual(['interpolate', ['linear'], ['zoom'], 10, 0.55, 14, 0.22, 14.5, 0.22]);
    expect(tileFillOpacity(true)).toEqual(['interpolate', ['linear'], ['zoom'], 10, 0.55, 14, 0.22, 14.5, 0.11]);
  });
  it('has the building colour token among the tokens it reads', () => {
    expect(TOKEN_NAMES).toContain(BUILDING_TOKEN);
  });
  it('names the roof level only for a faces release', () => {
    expect(buildingLines({ height: 42, avg_height: 30.5, max_height: 50, height_src: '' }, '2026', true))
      .toEqual(['This roof level 42.0 m', 'Average height 30.5 m', 'Max height 50.0 m', 'Height source: not given', '2026 massing release']);
    expect(buildingLines({ height: 12.3, avg_height: 12.3, max_height: 0, height_src: 'LiDAR' }, '2025', false))
      .toEqual(['Average height 12.3 m', 'Max height given as 0 in this release', 'Height source: LiDAR', '2025 massing release']);
    expect(buildingLines({ height: null, avg_height: 30.5, max_height: 50, height_src: '' }, '2026', true)[0]).toBe('Average height 30.5 m');
  });
  it('always says where a height came from', () => {
    expect(buildingLines({ avg_height: 42.1, max_height: 50, height_src: 'LiDAR' }, '2025'))
      .toEqual(['Average height 42.1 m', 'Max height 50.0 m', 'Height source: LiDAR', '2025 massing release']);
    expect(buildingLines({ avg_height: null, max_height: 0, height_src: '' }, '2025'))
      .toEqual(['Average height not given', 'Max height given as 0 in this release', 'Height source: not given', '2025 massing release']);
  });
});

const site = (over: Partial<SiteEntry> = {}): SiteEntry => ({
  site_id: 1, status: 'under_review', cofa: false, height: 35, height_src: 'stated: 35 m', numbers: ['N1'],
  address: '123 Front St W', at: '-79.383000,43.653000,17', crossref: { checked_against: '2025', releases: [] }, ...over,
});

describe('comingLine', () => {
  it('is null with nothing coming', () => expect(comingLine([])).toBeNull());
  it('counts one site', () => expect(comingLine([site()])).toBe('Changes coming: 1 site'));
  it('counts several and leaves out minor variances', () => {
    expect(comingLine([site(), site(), site(), site({ cofa: true, status: 'cofa' })])).toBe('Changes coming: 3 sites');
    expect(comingLine([site({ cofa: true, status: 'cofa' })])).toBeNull();
  });
});

describe('permits in the tile lists', () => {
  it('counts coming from the export, not just C of A', () => {
    expect(comingLine([site({ status: 'recently_built', built: true, coming: false })])).toBeNull();
    expect(comingLine([site({ status: 'under_construction', coming: true })])).toBe('Changes coming: 1 site');
  });
  it('counts built since release', () => {
    expect(builtLine([site()])).toBeNull();
    expect(builtLine([site({ built: true }), site({ built: true, coming: true })])).toBe('Built since release: 2 sites');
  });
  it('labels a permit site and lists its permit numbers first', () => {
    const x = site({ status: 'under_construction', numbers: ['N1'], permits: ['22 1 BLD'], address: '' });
    expect(siteRow(x)).toBe('22 1 BLD · Under construction · 35 m stated');
    expect(siteNumbers(x)).toEqual(['22 1 BLD', 'N1']);
    expect(siteNumbers(site())).toEqual(['N1']);
  });
  it('sorts the physical stages first', () => {
    const order = sortSites([site({ site_id: 1, status: 'appealed' }), site({ site_id: 2, status: 'recently_built' }),
      site({ site_id: 3, status: 'under_construction' })]).map((x) => x.site_id);
    expect(order).toEqual([3, 2, 1]);
  });
});

describe('siteRow', () => {
  it('reads address, status and height with its source', () => {
    expect(siteRow(site())).toBe('123 Front St W · Under review · 35 m stated');
    expect(siteRow(site({ height: 176, height_src: 'from 55 storeys × 3.2 m' }))).toBe('123 Front St W · Under review · 176 m from 55 storeys');
    expect(siteRow(site({ height: 3.2, height_src: 'not stated' }))).toBe('123 Front St W · Under review · height not stated');
  });
  it('flags massing changes', () => {
    const s = site({ crossref: { checked_against: '2025', releases: [{ year: '2025', added: 1, reshaped: 0, removed: 0 }] } });
    expect(siteRow(s)).toBe('123 Front St W · Under review · 35 m stated · massing changed');
  });
});

describe('sortSites', () => {
  it('lists the most contested first, minor variances last, taller first within a status', () => {
    const order = sortSites([
      site({ site_id: 1, status: 'cofa', cofa: true, height: 90 }), site({ site_id: 2, status: 'approved' }),
      site({ site_id: 3, status: 'under_review', height: 10 }), site({ site_id: 4, status: 'under_review', height: 50 }),
      site({ site_id: 5, status: 'appealed' }),
    ]).map((x) => x.site_id);
    expect(order).toEqual([5, 4, 3, 2, 1]);
  });
});

describe('map tokens', () => {
  it('finds every map token in the design system', () => {
    const css = readFileSync(new URL('../src/styles/tokens.css', import.meta.url), 'utf8');
    for (const t of TOKEN_NAMES) expect(css).toContain(`--${t}:`);
  });
});

describe('tile features for the map', () => {
  it('keep the badge counts when the file facts are flattened', async () => {
    const { flatten } = await import('../src/components/map/tiles');
    const fc = { type: 'FeatureCollection' as const, features: [{ type: 'Feature' as const, geometry: null as never,
      properties: { name: '52K', skp: { edition: '2025', verdict: 'current' }, dwg: { edition: null }, coming: 3, built: 1 } }] };
    expect(flatten(fc).features[0].properties).toEqual({ name: '52K', skp_edition: '2025', dwg_edition: 'unknown',
      skp_verdict: 'current', dwg_verdict: 'unknown', coming: 3, built: 1 });
    const old = { ...fc, features: [{ ...fc.features[0], properties: { name: '52K', skp: { edition: null }, dwg: { edition: null } } }] };
    expect(flatten(old).features[0].properties).toMatchObject({ coming: 0, built: 0 });
  });
});

import { changeLines, changePairs, massingColourExpr } from '../src/components/map/massing';
import { changeBands, flatten } from '../src/components/map/tiles';

describe('massing changes', () => {
  const info = { year: '2026', sha256: 'a', buildings: 5, built_at: 'x' };
  it('lists the comparisons a tile file covers, newest first', () => {
    expect(changePairs({ ...info, changes: [{ old: '2022', new: '2023' }, { old: '2025', new: '2026' }] }))
      .toEqual([{ old: '2025', new: '2026' }, { old: '2022', new: '2023' }]);
  });
  it('has none for a tile file built before them, or a broken list', () => {
    expect(changePairs(null)).toEqual([]);
    expect(changePairs(info)).toEqual([]);
    expect(changePairs({ ...info, changes: [{ old: 'x', new: '2023' }] as never })).toEqual([]);
  });
  it('colours a building by what the picked release did there', () => {
    const tokens = { 'on-night-2': '#111111', lime: '#00ff00', 'ramp-3': '#ffaa00' };
    expect(massingColourExpr(null, tokens)).toBe('#111111');
    expect(massingColourExpr('2023', tokens)).toEqual(['case',
      ['in', '2023a', ['coalesce', ['get', 'ch'], '']], '#00ff00',
      ['in', '2023r', ['coalesce', ['get', 'ch'], '']], '#ffaa00',
      '#111111']);
  });
  it('says in the popup which releases changed the place, newest first', () => {
    expect(changeLines('2019a,2026r')).toEqual(['Reshaped here in the 2026 release', 'Added here in the 2019 release']);
    expect(changeLines('')).toEqual([]);
    expect(changeLines(undefined)).toEqual([]);
    expect(changeLines('junk,2023a')).toEqual(['Added here in the 2023 release']);
    expect(buildingLines({ avg_height: 10, max_height: 12, height_src: 'LiDAR', ch: '2023a' }, '2026').at(-1))
      .toBe('Added here in the 2023 release');
  });
});

describe('tile change bands', () => {
  const tile = (name: string, changes?: Record<string, number>) => ({
    type: 'Feature' as const, geometry: { type: 'Point' as const, coordinates: [0, 0] },
    properties: { name, skp: { edition: '2026', verdict: 'current' }, dwg: { edition: '2019', verdict: 'stale' }, ...(changes ? { changes } : {}) },
  });
  const fc = (features: ReturnType<typeof tile>[]) => ({ type: 'FeatureCollection' as const, features });
  it('flattens the per-release counts into chg_<year>', () => {
    const p = flatten(fc([tile('A', { '2023': 4, '2025': 0 })])).features[0].properties!;
    expect(p.chg_2023).toBe(4);
    expect(p.chg_2025).toBe(0);
  });
  it('offers no bands when the tiles carry no counts', () => {
    expect(changeBands(flatten(fc([tile('A')])), '2023')).toEqual([]);
    expect(changeBands(null, '2023')).toEqual([]);
    expect(changeBands(flatten(fc([tile('A', { '2023': 4 })])), null)).toEqual([]);
  });
  it('puts every tile in exactly one band', () => {
    const counts = [0, 0, 1, 2, 3, 5, 8, 40, 300];
    const flat = flatten(fc(counts.map((n, i) => tile(`T${i}`, { '2023': n }))));
    const bands = changeBands(flat, '2023');
    expect(bands.map((b) => b.key)).toEqual(['none', 'band0', 'band1', 'band2']);
    expect(bands[0]).toMatchObject({ label: 'No changes', min: 0, count: 2 });
    expect(bands.reduce((s, b) => s + b.count, 0)).toBe(counts.length);
    expect(bands.slice(1).map((b) => b.min)).toEqual([...bands.slice(1).map((b) => b.min)].sort((a, b) => a - b));
    expect(new Set(bands.map((b) => b.min)).size).toBe(4);
  });
  it('still makes distinct bands when one tile changed', () => {
    const bands = changeBands(flatten(fc([tile('A', { '2023': 1 }), tile('B', { '2023': 0 })])), '2023');
    expect(bands.map((b) => b.count)).toEqual([1, 1, 0, 0]);
  });
});

import { rangeYears, releaseStops } from '../src/components/map/massing';
import { changeCountExpr } from '../src/components/map/tiles';

describe('a range of releases', () => {
  const pairs = [{ old: '2023', new: '2025' }, { old: '2025', new: '2026' }, { old: '2022', new: '2023' }];
  it('has every release as a stop, oldest first', () => {
    expect(releaseStops(pairs)).toEqual(['2022', '2023', '2025', '2026']);
  });
  it('covers every release after the first, up to and including the last', () => {
    expect(rangeYears(pairs, '2022', '2026')).toEqual(['2023', '2025', '2026']);
    expect(rangeYears(pairs, '2023', '2025')).toEqual(['2025']);
    expect(rangeYears(pairs, '2025', '2025')).toEqual([]);
    expect(rangeYears(pairs, null, '2025')).toEqual([]);
  });
  it('colours a building added anywhere in the range as added, else reshaped', () => {
    const tokens = { 'on-night-2': '#111111', lime: '#00ff00', 'ramp-3': '#ffaa00' };
    const ch = ['coalesce', ['get', 'ch'], ''];
    expect(massingColourExpr(['2023', '2025'], tokens)).toEqual(['case',
      ['any', ['in', '2023a', ch], ['in', '2025a', ch]], '#00ff00',
      ['any', ['in', '2023r', ch], ['in', '2025r', ch]], '#ffaa00',
      '#111111']);
    expect(massingColourExpr(['2023'], tokens)).toEqual(massingColourExpr('2023', tokens));
    expect(massingColourExpr([], tokens)).toBe('#111111');
  });
  it('adds up a tile\'s changes over the range', () => {
    expect(changeCountExpr(['2023'])).toEqual(['coalesce', ['get', 'chg_2023'], 0]);
    expect(changeCountExpr(['2023', '2025'])).toEqual(['+', ['coalesce', ['get', 'chg_2023'], 0], ['coalesce', ['get', 'chg_2025'], 0]]);
    const tile = (name: string, changes: Record<string, number>) => ({
      type: 'Feature' as const, geometry: { type: 'Point' as const, coordinates: [0, 0] },
      properties: { name, skp: { edition: '2026' }, dwg: { edition: '2019' }, changes } });
    const fc = flatten({ type: 'FeatureCollection', features: [tile('A', { '2023': 1, '2025': 0 }), tile('B', { '2023': 0, '2025': 0 }), tile('C', { '2023': 0, '2025': 3 })] });
    expect(changeBands(fc, ['2023', '2025'])[0].count).toBe(1);
    expect(changeBands(fc, ['2023'])[0].count).toBe(2);
  });
});

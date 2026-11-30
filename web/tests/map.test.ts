import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { editionColour, mixHex, resolveColour } from '../src/components/map/colours';
import { legendItems } from '../src/components/map/legend';
import { panelRows, rowLine } from '../src/components/map/panel';

const EDITIONS = ['pre-2016', '2016', '2017', '2018', '2019', '2020', '2021', '2022', '2023', '2025', 'unknown', null];

describe('editionColour', () => {
  it('maps the anchor editions to ramp steps', () => {
    expect(editionColour('2019')).toBe('var(--ramp-0)');
    expect(editionColour('pre-2016')).toBe('var(--ramp-0)');
    expect(editionColour('2021')).toBe('var(--ramp-1)');
    expect(editionColour('2025')).toBe('var(--ramp-2)');
  });
  it('greys out files with no date', () => {
    expect(editionColour(null)).toBe('var(--strong)');
    expect(editionColour('unknown')).toBe('var(--strong)');
  });
  it('interpolates years in between', () => {
    expect(editionColour('2020')).toBe('color-mix(in srgb, var(--ramp-0) 50%, var(--ramp-1))');
    expect(editionColour('2023')).toBe('color-mix(in srgb, var(--ramp-1) 50%, var(--ramp-2))');
  });
  it('never uses the warning colours', () => {
    for (const e of EDITIONS) {
      expect(editionColour(e)).not.toMatch(/ramp-3|ramp-4/);
    }
  });
});

describe('resolveColour', () => {
  const tokens = { 'ramp-0': '#2f2bff', 'ramp-1': '#00b3a4', 'ramp-2': '#9be22d', strong: '#858279' };
  it('resolves tokens and mixes', () => {
    expect(resolveColour('var(--ramp-1)', tokens)).toBe('#00b3a4');
    expect(resolveColour(editionColour('2020'), tokens)).toBe(mixHex('#2f2bff', '#00b3a4', 0.5));
    expect(mixHex('#000000', '#ffffff', 0.5)).toBe('#808080');
  });
});

describe('legendItems', () => {
  it('lists editions oldest first with counts', () => {
    const items = legendItems({ '2025': 59, '2021': 93, unknown: 1 });
    expect(items.map((i) => i.label)).toEqual(['2021 edition', '2025 edition', 'No date']);
    expect(items[0]).toEqual({ edition: '2021', label: '2021 edition', count: 93, colour: 'var(--ramp-1)' });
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

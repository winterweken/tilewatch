import { describe, expect, it } from 'vitest';
import { eventTitle, groupByDay, staleNotice, type TwEvent } from '../src/lib/events';

const ev = (kind: string, subject: string, extra: Partial<TwEvent> = {}): TwEvent => ({
  id: 1, at: '2026-11-29T09:00:00Z', kind, subject, before: null, after: null, note: '', ...extra,
});

describe('eventTitle', () => {
  it('names each kind in plain words', () => {
    expect(eventTitle(ev('tracking_started', 'tilewatch'))).toBe('Tracking started');
    expect(eventTitle(ev('source_unavailable', 'tile_index'))).toBe('City tile index unavailable');
    expect(eventTitle(ev('source_unavailable', 'tile_files'))).toBe('City file server unavailable');
    expect(eventTitle(ev('tile_added', '52K'))).toBe("52K: added to the City's tile index");
    expect(eventTitle(ev('no_longer_listed', '52K'))).toBe('52K: no longer listed by the City');
    expect(eventTitle(ev('tile_file_changed', '50G_NORTH3', { after: { format: 'skp' } }))).toBe(
      '50G_NORTH3: SketchUp file changed');
    expect(eventTitle(ev('file_no_longer_served', '52K', { after: { format: 'dwg' } }))).toBe(
      '52K: AutoCAD file no longer served');
    expect(eventTitle(ev('file_served_again', '52K', { after: { format: 'skp' } }))).toBe(
      '52K: SketchUp file served again');
    expect(eventTitle(ev('tile_link_moved', '52K', {
      after: { skp_url: 'https://opendata.toronto.ca/city.planning/3d-massing/2026/SketchUp/52K.skp' },
    }))).toBe('52K: download links moved to the 2026 folder');
  });
});

describe('groupByDay', () => {
  it('groups by Toronto date, newest first, keeping order', () => {
    const groups = groupByDay([
      ev('tile_added', 'A', { id: 3, at: '2026-11-29T15:00:00Z' }),
      ev('tile_added', 'B', { id: 2, at: '2026-11-29T03:00:00Z' }),
      ev('tile_added', 'C', { id: 1, at: '2026-11-28T20:00:00Z' }),
    ]);
    expect(groups.map((g) => g.day)).toEqual(['2026-11-29', '2026-11-28']);
    expect(groups[1].events.map((e) => e.subject)).toEqual(['B', 'C']);
  });
});

describe('staleNotice', () => {
  it('says which sources are old', () => {
    expect(staleNotice({ stale_sources: ['tile_files'] })).toBe(
      'Some City data is more than 48 hours old: tile files. Showing the last good data.');
  });
  it('says nothing when everything is fresh', () => {
    expect(staleNotice({ stale_sources: [] })).toBeNull();
  });
});

import { staleSources } from '../src/lib/events';

describe('staleSources (checked in the browser, so a stopped build still warns)', () => {
  const status = {
    stale_sources: [],
    sources: {
      tile_index: { last_success: '2026-11-29T09:00:00Z', last_attempt: '2026-11-29T09:00:00Z' },
      tile_files: { last_success: null, last_attempt: '2026-11-29T09:00:00Z' },
    },
  };
  it('flags sources whose last success is over 48 hours before now', () => {
    expect(staleSources(status, new Date('2026-11-30T09:00:00Z'))).toEqual(['tile_files']);
    expect(staleSources(status, new Date('2026-12-01T10:00:00Z'))).toEqual(['tile_index', 'tile_files']);
  });
});

describe('release events', () => {
  it('names the release kinds and the new source', () => {
    expect(eventTitle(ev('release_published', '2026 release'))).toBe('2026 release published');
    expect(eventTitle(ev('release_replaced', '2023 release'))).toBe('2023 release: file replaced by the City');
    expect(eventTitle(ev('source_unavailable', 'massing_releases'))).toBe('City massing releases unavailable');
  });
  it('names massing releases in the stale notice', () => {
    expect(staleNotice({ stale_sources: ['massing_releases'] })).toBe(
      'Some City data is more than 48 hours old: massing releases. Showing the last good data.');
  });
});

import { eventHref } from '../src/lib/events';

describe('eventHref', () => {
  it('links tile events to the tile on the map', () => {
    expect(eventHref(ev('tile_file_changed', '50G_NORTH3'))).toBe('/?tile=50G_NORTH3');
    expect(eventHref(ev('no_longer_listed', '52K'))).toBe('/?tile=52K');
  });
  it('links release events to the methods page, never to a tile that does not exist', () => {
    expect(eventHref(ev('release_published', '2026 release'))).toBe('/methods/');
    expect(eventHref(ev('release_replaced', '2023 release'))).toBe('/methods/');
    expect(eventHref(ev('no_longer_listed', '2022 release'))).toBe('/methods/');
  });
  it('does not link outages or the start of tracking', () => {
    expect(eventHref(ev('source_unavailable', 'massing_releases'))).toBeNull();
    expect(eventHref(ev('source_unavailable', 'tile_index'))).toBeNull();
    expect(eventHref(ev('tracking_started', 'tilewatch'))).toBeNull();
  });
});

describe('application events', () => {
  const at = '-79.380000,43.650000,17';
  const view = (status: string) => ({ status, group: 'under_review', address: '1 Front St W', at });
  it('names them in plain words', () => {
    expect(eventTitle(ev('application_added', '26 123456 STE 10 OZ', { after: view('Under Review') })))
      .toBe('26 123456 STE 10 OZ: new application at 1 Front St W');
    expect(eventTitle(ev('application_status_changed', '26 123456 STE 10 OZ',
      { before: view('Under Review'), after: view('Council Approved') })))
      .toBe('26 123456 STE 10 OZ: status changed, Under Review → Council Approved');
    expect(eventTitle(ev('application_no_longer_listed', '26 123456 STE 10 OZ', { before: view('Under Review') })))
      .toBe('26 123456 STE 10 OZ: no longer listed by the City');
    expect(eventTitle(ev('source_unavailable', 'applications'))).toBe('City applications map unavailable');
    expect(eventTitle(ev('source_unavailable', 'lots'))).toBe('City property boundaries unavailable');
  });
  it('links to the place on the map', () => {
    expect(eventHref(ev('application_added', 'x', { after: view('Under Review') }))).toBe(`/?at=${at}`);
    expect(eventHref(ev('application_no_longer_listed', 'x', { before: view('Under Review') }))).toBe(`/?at=${at}`);
    expect(eventHref(ev('application_added', 'x', { after: { status: 'x' } }))).toBeNull();
  });
});

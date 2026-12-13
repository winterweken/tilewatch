import { describe, expect, it } from 'vitest';
import { TOKEN_NAMES } from '../src/components/map/colours';
import {
  atParam, BADGE_MIN, devStartsOn, crossrefLine, DEV_BLOCK_MIN, devAvailable, devFilter, PERMIT_SEARCH_URL, siteLines, STATUS_LABEL, STATUS_ORDER,
  STATUS_TOKEN, statusColourExpr, tileBadges,
} from '../src/components/map/developments';

const TOKENS = { 'ramp-1': '#00b3a4', 'ramp-3': '#ffc21a', 'ramp-4': '#ff4b2b', 'on-night-3': '#9a9a94', strong: '#555555',
  'on-night': '#f0eee9', 'dev-built': '#ff5cc0' };
const SIDECAR = {
  version: 1, content_sha256: 'a'.repeat(64), built_at: '2026-12-03T09:00:00Z', sites: 4,
  by_status: { under_review: 1, approved: 1, appealed: 1, cofa: 1 }, with_massing_changes: 1, not_placed: 2,
  outside_grid: 0, hidden_expired: 3, unknown_labels: [],
};
const AFTER = 'A change here may be this project or something else on the lot.';

describe('devAvailable', () => {
  it('accepts a real sidecar', () => expect(devAvailable(SIDECAR)).toBe(true));
  it('rejects nothing, junk and an empty build', () => {
    expect(devAvailable(null)).toBe(false);
    expect(devAvailable('x')).toBe(false);
    expect(devAvailable({ ...SIDECAR, by_status: undefined })).toBe(false);
    expect(devAvailable({ ...SIDECAR, sites: 0 })).toBe(false);
  });
});

describe('status colours and filters', () => {
  it('orders and labels the statuses, physical first', () => {
    expect([...STATUS_ORDER]).toEqual(['under_construction', 'recently_built', 'appealed', 'under_review', 'approved', 'cofa']);
    expect(STATUS_LABEL.cofa).toBe('Minor variance or consent');
    expect(STATUS_LABEL.under_construction).toBe('Under construction');
    expect(STATUS_LABEL.recently_built).toBe('Recently built');
    expect(STATUS_TOKEN).toEqual({ under_construction: 'on-night', recently_built: 'dev-built', appealed: 'ramp-4',
      under_review: 'ramp-3', approved: 'ramp-1', cofa: 'on-night-3' });
  });
  it('uses only tokens the map can resolve, each status its own, never the height ramp for a permit', () => {
    for (const t of Object.values(STATUS_TOKEN)) expect(TOKEN_NAMES as readonly string[]).toContain(t);
    expect(new Set(Object.values(STATUS_TOKEN)).size).toBe(STATUS_ORDER.length);
    expect(STATUS_TOKEN.under_construction).not.toMatch(/^ramp-/);
    expect(STATUS_TOKEN.recently_built).not.toMatch(/^ramp-/);
  });
  it('matches each status to its resolved colour', () => {
    expect(statusColourExpr(TOKENS)).toEqual(['match', ['get', 'status'], 'under_construction', '#f0eee9',
      'recently_built', '#ff5cc0', 'appealed', '#ff4b2b', 'under_review', '#ffc21a', 'approved', '#00b3a4', 'cofa', '#9a9a94',
      '#555555']);
  });
  it('hides minor variances unless asked', () => {
    expect(devFilter(false)).toEqual(['==', ['get', 'cofa'], false]);
    expect(devFilter(true)).toBe(true);
    expect(DEV_BLOCK_MIN).toBe(13);
  });
});

describe('crossrefLine', () => {
  it('lists changes since the application', () => {
    expect(crossrefLine({ checked_against: '2025', releases: [{ year: '2025', added: 3, reshaped: 0, removed: 1 }] }))
      .toBe(`Massing changes on this lot since the application: 2025 release, 3 added, 1 removed. ${AFTER}`);
  });
  it('says when it checked and found none', () => {
    expect(crossrefLine({ checked_against: '2025', releases: [] }))
      .toBe(`No massing changes on this lot since the application (checked against 2025). ${AFTER}`);
  });
  it('says when the newest release is not compared yet', () => {
    expect(crossrefLine({ checked_against: null, releases: [], pending: '2025' }))
      .toBe('The 2025 massing release has not been compared yet, so changes on this lot are not known.');
  });
  it('says when no release is newer', () => {
    expect(crossrefLine({ checked_against: null, releases: [] }))
      .toBe(`No massing release is newer than this application yet. ${AFTER}`);
  });
});

describe('siteLines', () => {
  const apps = [{ number: '12 345678 STE 10 OZ', type: 'Rezoning', status: 'Under Review', submitted: '2025-01-02',
    milestone: 'Report', milestone_date: '2025-06-01', address: '1 Front St W', description: 'x'.repeat(200), url: null }];
  it('reads a good block', () => {
    const s = siteLines({ status: 'under_review', height: 35, height_src: 'stated: 35 m', height_from: '12 345678 STE',
      apps: JSON.stringify(apps), crossref: JSON.stringify({ checked_against: null, releases: [] }) });
    expect(s.heading).toBe('Under review');
    expect(s.lines).toEqual(['Height 35 m (stated: 35 m, in 12 345678 STE)']);
    expect(s.apps).toHaveLength(1);
    const a = s.apps[0];
    expect(a.heading).toBe('12 345678 STE 10 OZ · Rezoning');
    expect(a.dates).toBe('Submitted 2025-01-02 · Report 2025-06-01');
    expect(a.short.length).toBeLessThan(a.description.length);
    expect(a.href).toBe('https://www.toronto.ca/city-government/planning-development/application-information-centre/');
    expect(a.linkText).toBe("Search for 12 345678 STE 10 OZ on the City's site");
    expect(s.crossref).toContain('No massing release is newer');
  });
  it('survives bad JSON and missing fields', () => {
    const s = siteLines({ status: 'nonsense', height: 3.2, height_src: 'not stated', apps: '{oops', crossref: 'nope' });
    expect(s.heading).toBe('Development site');
    expect(s.lines).toEqual(['Height 3.2 m (not stated)']);
    expect(s.apps).toEqual([]);
    expect(s.crossref).toBe('');
  });
  it('lists permits before applications, with dates and a search link', () => {
    const permits = [{ number: '22 123456 BLD', work: 'New Building', structure: 'Apartment Building', status: 'Closed',
      issued: '2022-03-01', completed: '2025-06-01', address: '10 FRONT ST W', description: 'y'.repeat(200) }];
    const s = siteLines({ status: 'recently_built', height: 73.6, height_src: 'from 23 storeys × 3.2 m',
      height_from: '22 123456 BLD', permits: JSON.stringify(permits), apps: JSON.stringify(apps), crossref: '' });
    expect(s.heading).toBe('Recently built');
    expect(s.permits).toHaveLength(1);
    const p = s.permits[0];
    expect(p.heading).toBe('22 123456 BLD · New Building');
    expect(p.dates).toBe('Issued 2022-03-01 · Completed 2025-06-01');
    expect(p.status).toBe('Closed · Apartment Building');
    expect(p.address).toBe('10 FRONT ST W');
    expect(p.short.length).toBeLessThan(p.description.length);
    expect(p.href).toBe(PERMIT_SEARCH_URL);
    expect(p.linkText).toBe("Search for 22 123456 BLD on the City's site");
    expect(s.apps).toHaveLength(1);
    const open = siteLines({ status: 'under_construction', permits: JSON.stringify([{ ...permits[0], completed: null }]) });
    expect(open.permits[0].dates).toBe('Issued 2022-03-01');
    expect(siteLines({ status: 'approved', permits: '[oops' }).permits).toEqual([]);
  });
  it('links to the City page when there is one, https only', () => {
    const one = (url: string) => siteLines({ status: 'approved', height: 10, height_src: 'x',
      apps: JSON.stringify([{ ...apps[0], url }]), crossref: '' }).apps[0];
    expect(one('https://www.toronto.ca/aic/1').href).toBe('https://www.toronto.ca/aic/1');
    expect(one('https://www.toronto.ca/aic/1').linkText).toBe("Open on the City's site");
    expect(one('javascript:alert(1)').href).toContain('application-information-centre');
  });
});

describe('atParam', () => {
  it('reads a place', () => expect(atParam('?at=-79.383,43.653,17')).toEqual({ lon: -79.383, lat: 43.653, zoom: 17 }));
  it('clamps the zoom', () => {
    expect(atParam('?at=-79.383,43.653,22')?.zoom).toBe(18);
    expect(atParam('?at=-79.383,43.653,2')?.zoom).toBe(10);
  });
  it('rejects bad values', () => {
    expect(atParam('')).toBeNull();
    expect(atParam('?at=a,b,c')).toBeNull();
    expect(atParam('?at=-79.383,43.653')).toBeNull();
    expect(atParam('?at=-79.383,51,17')).toBeNull();
    expect(atParam('?at=-79.383,39.9,17')).toBeNull();
    expect(atParam('?at=10,43.6,17')).toBeNull();
  });
});

describe('tileBadges', () => {
  const poly = (x0: number, y0: number) => ({ type: 'Polygon' as const,
    coordinates: [[[x0, y0], [x0 + 0.02, y0], [x0 + 0.02, y0 + 0.01], [x0, y0 + 0.01], [x0, y0]]] });
  it('puts a count at the centre of each tile with something coming', () => {
    const fc = { type: 'FeatureCollection' as const, features: [
      { type: 'Feature' as const, geometry: poly(-79.4, 43.6), properties: { name: '48N', coming: 3, built: 1 } },
      { type: 'Feature' as const, geometry: poly(-79.3, 43.7), properties: { name: '49N', coming: 0, built: 2 } },
      { type: 'Feature' as const, geometry: poly(-79.2, 43.7), properties: { name: '50N' } },
    ] };
    expect(tileBadges(fc, 'built').map((x) => [x.name, x.count])).toEqual([['48N', 1], ['49N', 2]]);
    const [b, ...rest] = tileBadges(fc, 'coming');
    expect(rest).toEqual([]);
    expect(b.name).toBe('48N');
    expect(b.count).toBe(3);
    expect(b.lon).toBeCloseTo(-79.39);
    expect(b.lat).toBeCloseTo(43.605);
    expect(BADGE_MIN).toBe(11);
  });
});

describe('devStartsOn', () => {
  it('is off for a plain page load', () => expect(devStartsOn('')).toBe(false));
  it('is on for an ?at= link', () => expect(devStartsOn('?at=-79.38,43.65,17')).toBe(true));
  it('is off for a ?tile= link alone', () => expect(devStartsOn('?tile=50G_NORTH1')).toBe(false));
  it('is off for an unusable ?at=', () => expect(devStartsOn('?at=nope')).toBe(false));
});

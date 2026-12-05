import { describe, expect, it } from 'vitest';
import {
  DWELLING_CLASSES, dwellingClass, dwellingColourExpr, dwellingKey, dwellingLines, dwellingsAvailable, NO_FIGURE,
} from '../src/components/map/dwellings';

describe('dwellingsAvailable', () => {
  it('needs a 2021 sidecar with some values', () => {
    expect(dwellingsAvailable(null)).toBe(false);
    expect(dwellingsAvailable({ census: '2021', areas: 3743, with_value: 0 })).toBe(false);
    expect(dwellingsAvailable({ census: '2021', version: 1, areas: 3743, with_value: 3560, built_at: 'x' })).toBe(true);
  });
});

describe('dwellingClass', () => {
  it('puts each value in the class whose lower bound it reaches', () => {
    expect(dwellingClass(250_000)).toBe(0);
    expect(dwellingClass(699_999)).toBe(0);
    expect(dwellingClass(700_000)).toBe(1);
    expect(dwellingClass(1_052_000)).toBe(2);
    expect(dwellingClass(7_450_000)).toBe(DWELLING_CLASSES.length - 1);
  });
});

describe('dwellingColourExpr', () => {
  it('steps through the class colours and greys suppressed areas', () => {
    const expr = dwellingColourExpr() as unknown[];
    expect(expr[0]).toBe('case');
    expect(expr[2]).toBe(NO_FIGURE);
    const step = expr[3] as unknown[];
    expect(step[0]).toBe('step');
    expect(step[2]).toBe(DWELLING_CLASSES[0].colour);
    expect(step.slice(3)).toEqual(DWELLING_CLASSES.slice(1).flatMap((c) => [c.from, c.colour]));
  });
});

describe('dwellingKey', () => {
  it('labels every class, then the suppressed areas', () => {
    expect(dwellingKey().map((k) => k.label)).toEqual([
      'Under $700k', '$700k – $900k', '$900k – $1.1M', '$1.1M – $1.5M', '$1.5M – $2.5M', '$2.5M and up', 'No figure',
    ]);
  });
});

describe('dwellingLines', () => {
  it('always says what the figure is', () => {
    expect(dwellingLines({ dauid: '35200002', value: 1052000 })).toEqual([
      'Average dwelling value $1,052,000', 'Owners’ estimate, land and building, Census 2021', 'Dissemination area 35200002',
    ]);
  });
  it('says when Statistics Canada held the figure back', () => {
    expect(dwellingLines({ dauid: '35200003', value: null })[0]).toBe('No figure: Statistics Canada suppresses it for small areas');
  });
});

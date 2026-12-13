import { editionColour, verdictColour, type Verdict } from './colours';

export interface LegendItem { key: string; label: string; count: number; colour: string }

const order = (e: string) => (e === 'pre-2016' ? 0 : e === 'unknown' ? 9999 : Number(e) || 9998);

export function legendItems(byEdition: Record<string, number>, latest: string): LegendItem[] {
  return Object.entries(byEdition)
    .sort(([a], [b]) => order(a) - order(b))
    .map(([edition, count]) => ({
      key: edition,
      label: edition === 'unknown' ? 'No date' : edition === 'pre-2016' ? 'Before 2016' : `${edition} edition`,
      count,
      colour: editionColour(edition, latest),
    }));
}

export const VERDICTS: Verdict[] = ['current', 'unchanged', 'redrawn', 'stale', 'unknown'];
export const VERDICT_LABEL: Record<Verdict, string> = {
  current: 'Current', unchanged: 'Old, unchanged', redrawn: 'Old, redrawn since', stale: 'Stale', unknown: 'Not known yet',
};

export function verdictLegend(byVerdict: Record<Verdict, number>): LegendItem[] {
  return VERDICTS.map((v) => ({ key: v, label: VERDICT_LABEL[v], count: byVerdict[v] ?? 0, colour: verdictColour(v) }));
}

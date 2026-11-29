import { editionColour } from './colours';

export interface LegendItem { edition: string; label: string; count: number; colour: string }

const order = (e: string) => (e === 'pre-2016' ? 0 : e === 'unknown' ? 9999 : Number(e) || 9998);

export function legendItems(byEdition: Record<string, number>): LegendItem[] {
  return Object.entries(byEdition)
    .sort(([a], [b]) => order(a) - order(b))
    .map(([edition, count]) => ({
      edition,
      label: edition === 'unknown' ? 'No date' : edition === 'pre-2016' ? 'Before 2016' : `${edition} edition`,
      count,
      colour: editionColour(edition),
    }));
}

/** Wording and grouping for the changelog, the RSS feed and tile panels. */
export interface TwEvent {
  id: number;
  at: string;
  kind: string;
  subject: string;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  note: string;
}

const FORMAT: Record<string, string> = { skp: 'SketchUp', dwg: 'AutoCAD' };
const SOURCE: Record<string, string> = {
  tile_index: 'City tile index', tile_files: 'City file server', massing_releases: 'City massing releases',
  applications: 'City applications map', lots: 'City property boundaries', permits: 'City building permits',
  address_points: 'City address points',
};
const SOURCE_SHORT: Record<string, string> = {
  tile_index: 'tile index', tile_files: 'tile files', massing_releases: 'massing releases',
  applications: 'applications', lots: 'property boundaries', permits: 'building permits', address_points: 'address points',
};

const fmt = (e: TwEvent) => FORMAT[String((e.after ?? e.before ?? {}).format ?? '')] ?? 'Tile';

export function eventTitle(e: TwEvent): string {
  switch (e.kind) {
    case 'tracking_started':
      return 'Tracking started';
    case 'source_unavailable':
      return `${SOURCE[e.subject] ?? e.subject} unavailable`;
    case 'tile_added':
      return `${e.subject}: added to the City's tile index`;
    case 'no_longer_listed':
      return `${e.subject}: no longer listed by the City`;
    case 'tile_link_moved': {
      const year = /\/3d-massing\/(\d{4})\//.exec(String(e.after?.skp_url ?? e.after?.dwg_url ?? ''))?.[1];
      return year ? `${e.subject}: download links moved to the ${year} folder` : `${e.subject}: download links moved`;
    }
    case 'tile_file_changed':
      return `${e.subject}: ${fmt(e)} file changed`;
    case 'file_no_longer_served':
      return `${e.subject}: ${fmt(e)} file no longer served`;
    case 'file_served_again':
      return `${e.subject}: ${fmt(e)} file served again`;
    case 'release_published':
      return `${e.subject} published`;
    case 'release_replaced':
      return `${e.subject}: file replaced by the City`;
    case 'application_added': {
      const address = String(e.after?.address ?? '');
      return address ? `${e.subject}: new application at ${address}` : `${e.subject}: new application`;
    }
    case 'application_status_changed':
      return `${e.subject}: status changed, ${String(e.before?.status ?? '?')} → ${String(e.after?.status ?? '?')}`;
    case 'application_no_longer_listed':
      return `${e.subject}: no longer listed by the City`;
    case 'permit_issued':
      return `${e.subject}: permit issued at ${String(e.after?.address ?? '?')}`;
    case 'permit_completed':
      return `${e.subject}: building completed at ${String(e.after?.address ?? '?')}`;
    case 'permit_no_longer_listed':
      return `${e.subject}: permit no longer listed by the City`;
    case 'site_in_release':
      return `${String(e.after?.address || e.subject)}: now in the ${String(e.after?.year ?? '?')} massing release`;
    default:
      return `${e.subject}: ${e.kind}`;
  }
}

/** Where an event's title links: its tile on the map, its place for an application or permit that carries one, the
 *  methods page for a release, nothing for an outage. */
export function eventHref(e: TwEvent): string | null {
  if (e.kind === 'tracking_started' || e.kind === 'source_unavailable') return null;
  if (e.kind.startsWith('application_') || e.kind.startsWith('permit_') || e.kind === 'site_in_release') {
    const at = (e.after ?? e.before)?.at;
    return typeof at === 'string' && /^-?\d+(\.\d+)?,-?\d+(\.\d+)?,\d+(\.\d+)?$/.test(at) ? `/?at=${at}` : null;
  }
  if (e.kind === 'release_published' || e.kind === 'release_replaced' || / release$/.test(e.subject)) return '/methods/';
  return `/?tile=${encodeURIComponent(e.subject)}`;
}

/** The Toronto calendar date of an ISO instant, as YYYY-MM-DD. */
export function torontoDay(iso: string): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Toronto', year: 'numeric', month: '2-digit', day: '2-digit' })
    .format(new Date(iso));
}

export function groupByDay(events: TwEvent[]): { day: string; events: TwEvent[] }[] {
  const groups: { day: string; events: TwEvent[] }[] = [];
  for (const e of events) {
    const day = torontoDay(e.at);
    const last = groups.at(-1);
    if (last && last.day === day) last.events.push(e);
    else groups.push({ day, events: [e] });
  }
  return groups;
}

export function staleNotice(status: { stale_sources: string[] }): string | null {
  if (!status.stale_sources.length) return null;
  const names = status.stale_sources.map((s) => SOURCE_SHORT[s] ?? s).join(', ');
  return `Some City data is more than 48 hours old: ${names}. Showing the last good data.`;
}

export interface Status {
  stale_sources: string[];
  sources: Record<string, { last_success: string | null; last_attempt: string | null }>;
}

const STALE_MS = 48 * 3600 * 1000;

/** Sources whose last success is missing or over 48 h before `now`. Run in the browser too, so a site whose nightly
 *  build has stopped still says its data is old. */
export function staleSources(status: Status, now: Date = new Date()): string[] {
  return Object.entries(status.sources)
    .filter(([, s]) => !s.last_success || now.getTime() - new Date(s.last_success).getTime() > STALE_MS)
    .map(([name]) => name);
}

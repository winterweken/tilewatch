import rss from '@astrojs/rss';
import type { APIContext } from 'astro';
import { loadJson } from '../lib/data';
import { eventTitle, type TwEvent } from '../lib/events';
import { SITE } from '../lib/site';

export function GET(context: APIContext) {
  const events = loadJson<TwEvent[]>('events.json').filter((e) => e.kind !== 'tracking_started');
  return rss({
    title: SITE.title,
    description: SITE.description,
    site: context.site ?? SITE.url,
    items: events.map((e) => ({
      title: eventTitle(e),
      pubDate: new Date(e.at),
      link: `/changes/#event-${e.id}`,
      description: e.note || undefined,
    })),
  });
}

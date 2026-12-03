import { useEffect, useRef } from 'react';
import { eventTitle } from '../../lib/events';
import {
  builtLine, comingLine, day, detailFor, fileDateLabel, heightLine, historyLine, megabytes, panelRows, siteHref, siteRow, sortSites, verdictLine,
  type TileDetail,
} from './panel';

const PANEL_SITES = 10;

interface Props { name: string; detail: TileDetail | null; onClose: () => void }

export default function TilePanel({ name, detail: fetched, onClose }: Props) {
  const detail = detailFor(name, fetched);
  const close = useRef<HTMLButtonElement>(null);
  useEffect(() => { close.current?.focus(); }, [name]);
  return (
    <aside className="tw-pane tw-pane--panel ndy-glass-text" aria-label={`Tile ${name}`}>
      <div className="tw-panel__head">
        <h2 className="tw-panel__title">{name}</h2>
        <button ref={close} type="button" className="ndy-tag ndy-tag--compact ndy-tag--on-night" onClick={onClose}>
          Close <span className="ndy-sr">tile panel</span>
        </button>
      </div>
      {!detail ? <p className="tw-pane__text">Loading…</p> : (
        <>
          {panelRows(detail).map((r) => (
            <section key={r.format} className="tw-file">
              <h3 className="tw-pane__kicker">{r.format}</h3>
              {r.file.verdict && <p className="tw-pane__verdict">{verdictLine(r.file.verdict)}</p>}
              {r.file.verdict && heightLine(r.file.verdict.since) && (
                <p className="tw-pane__text">{heightLine(r.file.verdict.since)}</p>
              )}
              <dl className="tw-facts">
                <div><dt>Folder says</dt><dd>{r.folder ?? '—'}</dd></div>
                <div><dt>File date</dt><dd>{fileDateLabel(r.file)}</dd></div>
                <div><dt>Cut from</dt><dd>{r.file.edition ? (r.file.edition === 'pre-2016' ? 'before 2016' : `${r.file.edition} release`) : '—'}</dd></div>
                <div><dt>Size</dt><dd>{r.file.size != null ? megabytes(r.file.size) : '—'}</dd></div>
              </dl>
              {r.file.history.length > 0 && (
                <p className="tw-pane__text">{historyLine(r.file)}</p>
              )}
              {r.file.present && <a className="tw-link" href={r.file.url} rel="noopener">Download from the City ({r.format})</a>}
            </section>
          ))}
          {detail.sites && detail.sites.length > 0 && (
            <section className="tw-file">
              <h3 className="tw-pane__kicker">Developments</h3>
              {builtLine(detail.sites) && <p className="tw-pane__verdict">{builtLine(detail.sites)}</p>}
              {comingLine(detail.sites) && <p className="tw-pane__verdict">{comingLine(detail.sites)}</p>}
              <ul className="tw-panel__sites">
                {sortSites(detail.sites).slice(0, PANEL_SITES).map((x) => {
                  const href = siteHref(x);
                  return <li key={x.site_id}>{href ? <a href={href}>{siteRow(x)}</a> : siteRow(x)}</li>;
                })}
              </ul>
              {detail.sites.length > PANEL_SITES && (
                <a className="tw-link" href={`/tile/${encodeURIComponent(name)}/#sites`}>
                  and {detail.sites.length - PANEL_SITES} more
                </a>
              )}
            </section>
          )}
          <a className="tw-link" href={`/tile/${encodeURIComponent(name)}/`}>Tile page →</a>
          <section className="tw-file">
            <h3 className="tw-pane__kicker">Changes seen</h3>
            {detail.events.length ? (
              <ul className="tw-panel__events">
                {detail.events.slice(0, 8).map((e) => (
                  <li key={e.id}><a href={`/changes/#event-${e.id}`}>{eventTitle(e)}</a> <time dateTime={e.at}>{day(e.at)}</time></li>
                ))}
              </ul>
            ) : <p className="tw-pane__text">None since tracking started.</p>}
          </section>
        </>
      )}
    </aside>
  );
}

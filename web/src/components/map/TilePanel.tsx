import { useEffect, useRef } from 'react';
import { eventTitle } from '../../lib/events';
import { day, megabytes, panelRows, type TileDetail } from './panel';

interface Props { name: string; detail: TileDetail | null; onClose: () => void }

export default function TilePanel({ name, detail, onClose }: Props) {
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
              <dl className="tw-facts">
                <div><dt>Folder says</dt><dd>{r.folder ?? '—'}</dd></div>
                <div><dt>File date</dt><dd>{r.file.last_modified ? day(r.file.last_modified) : r.file.present ? 'no date' : 'not served'}</dd></div>
                <div><dt>Cut from</dt><dd>{r.file.edition ? (r.file.edition === 'pre-2016' ? 'before 2016' : `${r.file.edition} release`) : '—'}</dd></div>
                <div><dt>Size</dt><dd>{r.file.size != null ? megabytes(r.file.size) : '—'}</dd></div>
              </dl>
              {r.file.history.length > 0 && (
                <p className="tw-pane__text">
                  Same file in: {r.file.served_in.length ? r.file.served_in.join(', ') : 'no other year folder'}.
                  {' '}Year folders checked: {r.file.history.map((h) => h.folder_year).join(', ')}.
                </p>
              )}
              {r.file.present && <a className="tw-link" href={r.file.url} rel="noopener">Download from the City ({r.format})</a>}
            </section>
          ))}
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

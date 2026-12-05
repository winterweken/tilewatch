// Everything the map needs from MapLibre, pmtiles and the Protomaps styles, behind one dynamic import in TileMap.
// The summary and legend panes render as HTML on the server and paint first; this chunk (and MapLibre's CSS, which
// would otherwise block the first paint) arrives after.
import { Map, Marker, NavigationControl, Popup, addProtocol, setWorkerUrl } from 'maplibre-gl';
// As a URL, not a CSS import: Astro would put an imported stylesheet in the page head, where it blocks the first paint.
import cssUrl from 'maplibre-gl/dist/maplibre-gl.css?url';
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url';
import { Protocol } from 'pmtiles';
import { layers, namedFlavor } from '@protomaps/basemaps';

let ready: Promise<void> | null = null;

/** Once per page: MapLibre's stylesheet (resolves when it has loaded, so the controls never show unstyled), its
    worker, and the pmtiles:// protocol. */
export function setup(): Promise<void> {
  if (ready) return ready;
  setWorkerUrl(workerUrl);
  addProtocol('pmtiles', new Protocol().tile);
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = cssUrl;
  ready = new Promise((resolve) => {
    link.onload = () => resolve();
    link.onerror = () => resolve();
  });
  document.head.appendChild(link);
  return ready;
}

export { Map, Marker, NavigationControl, Popup, layers, namedFlavor };

// Dev convenience: when the pipeline has not written public/data, copy the committed fixtures there so the map
// can fetch /data/*. On the server the pipeline always writes public/data before the build.
import { cpSync, existsSync } from 'node:fs';

const target = new URL('../public/data/summary.json', import.meta.url);
if (!existsSync(target)) {
  cpSync(new URL('../fixtures/data', import.meta.url), new URL('../public/data', import.meta.url), { recursive: true });
  console.log('public/data missing: copied fixtures/data (dev only)');
}

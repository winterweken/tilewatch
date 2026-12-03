/** Build-time reads of the pipeline's data files: public/data when the pipeline has run, else the fixtures. */
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

const ROOTS = [join(process.cwd(), 'public', 'data'), join(process.cwd(), 'fixtures', 'data')];

export function dataRoot(): string {
  return ROOTS.find((r) => existsSync(join(r, 'summary.json'))) ?? ROOTS[1];
}

export function loadJson<T>(name: string): T {
  return JSON.parse(readFileSync(join(dataRoot(), name), 'utf8')) as T;
}

/** Like loadJson, but null when the file is not there yet (a layer the nightly run has not built). */
export function loadOptionalJson<T>(name: string): T | null {
  const path = join(dataRoot(), name);
  if (!existsSync(path)) return null;
  try { return JSON.parse(readFileSync(path, 'utf8')) as T; } catch { return null; }
}

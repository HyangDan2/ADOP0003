/** Copy the single shared fixture set into the frontend's public folder. */
import { copyFileSync, mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..', '..');
const source = resolve(root, 'samples', 'mock_fixtures');
const target = resolve(here, '..', 'public', 'fixtures');

mkdirSync(target, { recursive: true });
for (const name of ['fixtures.json', 'index.json']) {
  copyFileSync(resolve(source, name), resolve(target, name));
}
console.log(`synced fixtures -> ${target}`);

import { cp, mkdir, readFile, rm } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
const site = dirname(dirname(fileURLToPath(import.meta.url)));
const source = join(site, 'dist-preview');
const destination = join(dirname(site), 'frontend/public/design/sorted-website');
const index = await readFile(join(source, 'index.html'), 'utf8');
if (!index.includes('<meta name="robots" content="noindex,nofollow">')) {
  throw new Error('Build the unindexed website preview before exporting it to /design.');
}
await rm(destination, { recursive: true, force: true });
await mkdir(dirname(destination), { recursive: true });
await cp(source, destination, { recursive: true });

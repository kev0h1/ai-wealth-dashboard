import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const preview = await readFile(new URL('../app/design/sorted-website/page.tsx', import.meta.url), 'utf8');
assert.match(preview, /robots:\s*\{\s*index:\s*false,\s*follow:\s*false\s*\}/, 'C35 review route stays unindexed');
console.log('C35: Next.js review route stays unindexed');

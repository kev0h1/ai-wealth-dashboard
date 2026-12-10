import assert from 'node:assert/strict';
import { access, readFile, readdir } from 'node:fs/promises';
import { assertPublicLegalCopy } from '../src/legal-copy.mjs';
import { canonicalOrigin, publicPaths } from '../src/public-seo.mjs';

const dist = new URL('../dist/', import.meta.url);
const read = file => readFile(new URL(file, dist), 'utf8');
const files = await readdir(dist);
const htmlPaths = Object.values(publicPaths);
const documentName = path => path === '/' ? 'index.html' : path.slice(1) + '.html';
assert.deepEqual(files.filter(file => file.endsWith('.html')).sort(), htmlPaths.map(documentName).sort());
assert(!files.some(file => ['a', 'b', 'design', 'robots.txt'].includes(file)), 'Vercel selects robots.txt by host; design previews are separate');
const html = new Map(await Promise.all(htmlPaths.map(async path => [path, await read(documentName(path))])));

for (const [path, markup] of html) {
  const url = canonicalOrigin + path;
  assert(markup.includes(`<link rel="canonical" href="${url}">`), path + ' canonical URL');
  assert(markup.includes(`<meta property="og:url" content="${url}">`), path + ' Open Graph URL');
  assert(markup.includes(`<meta property="og:image" content="${canonicalOrigin}/assets/sorted-social.png">`), path + ' share image');
  assert.equal((markup.match(/<h1(?:\s|>)/gi) ?? []).length, 1, path + ' page title');
  assert.equal((markup.match(/<main(?:\s|>)/gi) ?? []).length, 1, path + ' main landmark');
  assert.doesNotMatch(markup, /(?:noindex|review-strip|wealth\.auriqltd\.co\.uk\/(?:signin|sign-in|login))/i, path + ' public-only page');
  assert.doesNotMatch(markup, /<form\b|<script\b|<iframe\b|\son\w+\s*=/i, path + ' static page');
  assert.doesNotMatch(markup, /[—–]/, path + ' copy punctuation');
  assert.doesNotMatch(markup, /company-information\.service\.gov\.uk|Companies House record/i, path + ' no director lookup link (C54)');
  assert(/16813875/.test(markup) && /124-128 City Road/.test(markup) || !markup.includes('legal-disclosure'), path + ' company number and registered office stay as text');

  for (const [, attribute, target] of markup.matchAll(/\b(href|src|srcset)="([^"]+)"/g)) {
    const link = new URL(target, url);
    if (link.origin !== canonicalOrigin) {
      assert.equal(attribute, 'href', path + ' loads its own assets');
      assert(target.startsWith('https://') || target.startsWith('mailto:'), target);
      continue;
    }
    if (html.has(link.pathname)) {
      const fragment = decodeURIComponent(link.hash.slice(1));
      if (fragment) assert(html.get(link.pathname).includes(`id="${fragment}"`), target);
    } else {
      assert(link.pathname.startsWith('/assets/') || link.pathname === '/site.css', target + ' outside public routes');
      await access(new URL(link.pathname.slice(1), dist));
    }
  }
}

for (const name of ['privacy', 'terms']) {
  assertPublicLegalCopy(html.get(publicPaths[name]), name, publicPaths[name]);
}
assert.match(html.get(publicPaths.privacy), /\bour AI assistant\b/i, 'Keep the approved Penny reference');

const png = await readFile(new URL('assets/sorted-social.png', dist));
assert.equal(png.toString('hex', 0, 8), '89504e470d0a1a0a');
assert.equal(png.readUInt32BE(16), 1200);
assert.equal(png.readUInt32BE(20), 630);
const sitemap = await read('sitemap.xml');
assert.deepEqual([...sitemap.matchAll(/<loc>(.*?)<\/loc>/g)].map(([, url]) => url), htmlPaths.map(path => canonicalOrigin + path));
assert.equal(await read('robots-public.txt'), `User-agent: *\nAllow: /\n\nSitemap: ${canonicalOrigin}/sitemap.xml\n`);
assert.equal(await read('robots-preview.txt'), 'User-agent: *\nDisallow: /\n');

const config = JSON.parse(await readFile(new URL('../vercel.json', import.meta.url), 'utf8'));
const host = new URL(canonicalOrigin).hostname;
const canonicalOnly = [{ type: 'host', value: '^' + host.replaceAll('.', '\\.') + '$' }];
assert.equal(config.cleanUrls, true);
assert.equal(config.trailingSlash, false);
assert.deepEqual(config.rewrites, [
  { source: '/robots.txt', has: canonicalOnly, destination: '/robots-public.txt' },
  { source: '/robots.txt', missing: canonicalOnly, destination: '/robots-preview.txt' },
]);
assert.deepEqual(config.headers, [{
  source: '/(.*)',
  missing: canonicalOnly,
  headers: [{ key: 'X-Robots-Tag', value: 'noindex, nofollow' }],
}]);

console.log('C35: nine static public pages, local links, legal copy, sharing metadata and canonical host indexing verified');

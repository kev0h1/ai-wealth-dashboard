# Sorted marketing website

The Sorted marketing site uses the approved App first direction. Its canonical address is `https://sorted.auriqltd.co.uk`. Build from a full checkout with Node 22.18 or later.

```sh
npm ci --prefix website
npm run build --prefix website
```

The build writes `website/dist` and verifies links, metadata and legal copy. For a local preview, serve that directory with a static server that resolves clean URLs such as `/pricing` to `pricing.html`.

The site uses illustrative app screenshots from the C22 Pixel Play kit. It has no browser scripts, API calls, forms, analytics or tracking cookies. Terms and Privacy render from `frontend/content/terms.md` and `frontend/content/privacy.md` at build time, using the connector-off legal copy and the registered office recorded in `product-facts.json`. The build rejects external connector references in rendered legal copy. Privacy retains its description of Penny.

## Vercel

The coordinator creates a separate project for this repository with Root Directory set to `website`. Enable **Include source files outside of the Root Directory in the Build Step** so the build can read the app's legal source and C22 images. Use Node 22 and attach `sorted.auriqltd.co.uk` when its CNAME is ready. The checked-in `vercel.json` supplies the build settings and requires no environment variables. [Vercel monorepo settings](https://vercel.com/docs/monorepos/monorepo-faq#can-i-share-source-files-between-projects-are-shared-packages-supported)

After deployment, check `/robots.txt` on the canonical domain and on the Vercel hostname. The canonical response allows indexing and links to `/sitemap.xml`. The Vercel hostname disallows crawling and serves `X-Robots-Tag: noindex, nofollow`.

## UAT review

The existing App first and Payday story previews remain available under `/design/sorted-website` with `noindex,nofollow`. Refresh the checked-in copies after changes to their shared legal, design or asset sources.

```sh
npm run build:preview --prefix website
node website/scripts/preview-export.mjs
node website/scripts/check-preview.mjs --record
```

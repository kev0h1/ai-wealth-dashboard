# Sorted marketing website

This package builds the C35 website previews as static HTML. Use Node 22.18 or later and run these commands from the repository root.

```sh
npm ci --prefix website
npm run build --prefix website
node website/scripts/preview-export.mjs
node website/scripts/check-preview.mjs --record
```

Open `website/dist/index.html` on a local static server. The exported review copies live under `frontend/public/design/sorted-website`. They use fictional app screenshots from the C22 Pixel Play kit and have no browser scripts, API calls, forms, analytics or tracking cookies.

Terms and Privacy render from `frontend/content/terms.md` and `frontend/content/privacy.md` at build time. The site uses the app's connector-off legal copy and expands the shortened registered office address to the Companies House form recorded in `product-facts.json`. Build from a full checkout and rebuild the previews whenever those source documents or the referenced C22 assets change.

The build and preview check reject external connector references in rendered legal copy. Privacy can still refer to the in-app AI assistant, Penny.

# C41 App Store creative options

Revised **2 December 2026** following Kevin’s iPhone review. Two options for each placement, in light and dark. Kevin chooses one option and theme per slot and uploads it himself.

Review route: `/design/app-store-creative`. The full dark artwork opens first. URL-backed controls show the full image, Apple’s safe-area crop, or the full image at up to 390 pixels wide. The phone-size view reports a browser size check, not an App Store Connect device simulation. The coordinator exposes the revision on UAT after `scripts/session.sh finish C41 --uat-review`.

## Direction

The approved C22 typography and slate palette stay. The tiny full-card composition is replaced by one large **£312** figure, explicitly labelled **Estimated left to spend**, and a short headline. Option A puts “See your money” beside the estimate; B leads with the estimate, beside “A clearer picture”. Search Results uses the same simplified language and example in its own larger safe area.

No dates, disclaimers, fine print or regulated-role claims appear in the artwork. Fictional-data context and the arithmetic live in the review page, metadata and listing text. There are no generated images, stock scenes, phone mock-ups, gradients or glows. Dark uses Midnight `#0f172a` and Paper Ink `#f1f5f9`. Light uses stronger slate `#94a3b8` and Ink `#0f172a`, so it remains distinct against the App Store’s white page.

Currency renders through the current production `MoneyText` component, with JetBrains Mono and tabular figures, at native export resolution. Headings and the wordmark use the product’s self-hosted Figtree. The artboards contain hand-set typography, not an invented product screen or a raster screenshot enlarged afterwards.

## Apple specifications

Checked against [Apple’s specifications](https://developer.apple.com/help/app-store-connect/reference/app-information/creative-assets-specifications/) and [asset guidance](https://developer.apple.com/app-store/asset-best-practices/) on **2 December 2026**. Both documents continue to require critical artwork within the central safe area, opaque images and device-preview checks before upload.

| Placement | Export | Art safe area at full size |
| --- | --- | --- |
| Header | 3840 × 1646 PNG | x 1097, y 493, width 1646, height 661 |
| Search Results | 3840 × 2560 PNG | x 836, y 765, width 2168, height 1030 |
| Search Results alternative | 1920 × 1280 PNG | Half the full-size coordinates |

These coordinates now appear explicitly in Apple’s specifications. They match the **Art Safe Area** layers measured from the official PSDs on 12 November. `specs.json` preserves those original template hashes and clearly distinguishes the December documentation check from the November downloads. `verify_apple_templates.py` reproduces the original measurement when supplied those PSDs. Apple templates are not redistributed. The optional 5244 × 2950 universal format is not included.

Every download is an opaque RGB PNG. The single ZIP contains all 12 upload choices and their slot/alt-text descriptions. The manifest records dimensions, hashes, source dependencies, safe-area bounds and rendered legibility measurements. The four obsolete production-card/chart proof PNGs are removed from the current pack.

## Fictional example

The amount comes directly from the approved C22 `SAFE_TO_SPEND.safe_to_spend` fixture: **£610 cash − £188 bills − £110 buffer = £312 estimated left to spend**. There is one financial figure in every composition. It is not a bank balance, a guaranteed spending allowance or a promised outcome. No customer data or bank operations are used.

Open banking is provided by Finexer Ltd, with AURIQ LTD acting as its agent. The creative makes no FCA-authorisation or savings claims. Kevin retains responsibility for checking his chosen image in App Store Connect’s Preview tool against the submitted build before upload.

## Reproduction

Start the worktree’s isolated Next preview on port 3151, then run from the worktree root:

```sh
python3 marketing/c41-app-store/export_assets.py --base http://127.0.0.1:3151
python3 marketing/c41-app-store/validate_assets.py
python3 marketing/c41-app-store/verify_gallery.py --base http://127.0.0.1:3151
```

The exporter captures native artboards directly. Unexpected API calls and requests outside the local origin are refused; the small app-shell API fixture set remains local. Downloads live under `frontend/public/design-media/c41-app-store/`. There is no store-upload step.

Browser review covers both placements and themes at 320, 390 and 1440 pixels, including full-artwork phone-size samples, safe-area crops, focus, history, downloads and measured divider clearance. There are no identity or closed-disclosure blocks in the revised artwork; the gallery’s bordered section heading is measured above and below its complete content block. Root visual inspection, the independent review and required checks are recorded in `review.json` and the C41 board notes.

After `npm run build`, run an isolated production preview on port 3151 and run `python3 marketing/c41-app-store/verify_production.py`. This compares all eight native renderings pixel for pixel with the exports and checks that gallery theme overrides restore both saved preferences without writing them. The December run passed; see `production-review.json`.

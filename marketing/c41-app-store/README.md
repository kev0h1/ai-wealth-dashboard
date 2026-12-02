# C41 Sorted brand headlines

Brand review, 2 December 2026. This round follows Kevin’s two phone screenshots and replaces the number-led direction with a headline image that explains Sorted. No financial fixture, account balance or advice claim appears in the artwork.

## Creative direction

The falling stacks in Sorted’s existing mark move from opposing angles into alignment. The headline connects that idea to the app: spending, bills and plans coming together in a clearer view.

- **A, Your money. Sorted.** The app name completes the headline, beside the large existing mark.
- **B, Money makes more sense.** A concise benefit-led alternative, with the mark to the right.
- **C, Made clearer.** A direct introduction to seeing your money together, with the same product vocabulary.

Every option carries “Spending. Bills. Plans.” and the Sorted name. These are brand compositions, not product screenshots. The original C22 Figtree and neutral slate/Midnight identity remain. The only gradient is the lower bar in the unchanged, existing Sorted mark. There are no generated images, stock scenes, phone mock-ups, glows, fictitious interfaces or decorative gradients.

## Brand provenance

`frontend/public/design/sorted-website/assets/sorted-logo-{light,dark}.svg` are the approved sources. The C41 `brand-mark-{light,dark}.svg` files change only the outer width, height and viewBox to remove empty canvas around the same three bars. The exporter checks normalized source equality and records both original and cropped hashes. No brand geometry or colour is redesigned.

## Formats and review

The gallery is `/design/app-store-creative`, registered in `/design`, defaulting to full dark artwork. It offers all three options for Header and Search Results independently, with both themes, safe-area crops and full-image samples at up to 390 pixels wide. This is a browser size check; Kevin checks his choice in App Store Connect’s own Preview tool before upload.

| Placement | Export | Art safe area |
| --- | --- | --- |
| Header | 3840 × 1646 | x 1097, y 493, width 1646, height 661 |
| Search Results | 3840 × 2560 | x 836, y 765, width 2168, height 1030 |
| Search Results alternative | 1920 × 1280 | Half the master coordinates |

There are 18 opaque RGB PNGs: 12 native masters and six Search alternatives, plus a ZIP and provenance manifest. Apple’s [specifications](https://developer.apple.com/help/app-store-connect/reference/app-information/creative-assets-specifications/) and [asset guidance](https://developer.apple.com/app-store/asset-best-practices/) were checked on 2 December 2026. The original November PSD hashes remain historical measurements; the current documentation explicitly confirms the same safe bounds. PSDs are not redistributed. The optional universal format is not supplied.

## Reproduction

Run an isolated local Next preview on port 3151, then from the worktree root:

```sh
python3 marketing/c41-app-store/export_assets.py --base http://127.0.0.1:3151
python3 marketing/c41-app-store/validate_assets.py
python3 marketing/c41-app-store/verify_gallery.py --base http://127.0.0.1:3151
```

After an isolated production build and server start on that port, run `python3 marketing/c41-app-store/verify_production.py`. It checks all twelve native artboards pixel for pixel against the exports and verifies both saved-theme overrides and restorations. Unexpected API and external browser requests are refused; app-shell responses use local fixtures only.

Root visual inspection, the fresh independent review including Kevin’s rejection screenshots, native bounds/contrast, phone/desktop gallery checks and rendered divider clearance are recorded in `review.json`, `browser-review.json` and `production-review.json` after execution. No result from the rejected financial-example round is carried forward as a pass.

The governing product/design files and production components remain unchanged. Finish with `scripts/session.sh finish C41 --uat-review`; the coordinator publishes the revised preview for Kevin’s choice. Kevin retains App Store upload. No UAT service restart or store publication is part of this session.

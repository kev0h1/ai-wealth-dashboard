# C41 icon-led App Store artwork

Creative round, 3 December 2026. Kevin asked for the light-mode icon to match the app icon and invited a more imaginative header with little or no wording. This replaces the previous headline round.

## Directions

- **A, Fall into place.** A wordless composition. Loose angled bars travel into the original app icon, followed by calmer horizontal forms. The wider artwork gives the falling-stacks identity room to work beyond the central crop.
- **B, The stack, up close.** A wordless close-up line study. Oversized outlines of the three bars frame the original icon. The image continues outside the crop without losing its centre.
- **C, Simply Sorted.** The app icon and the single word Sorted, with no headline, feature list or supporting slogan.

The icon keeps its original slate bars, lower-bar gradient and dark tile in both themes. Light mode changes the surrounding canvas, never the icon. There are no figures, balances, product screenshots, generated images, stock scenes, phone mock-ups, glows, financial claims or new gradients. Every surrounding shape is a hand-set vector derived from the proportions and opposing angles of the existing bars. Figtree appears only in option C and the review gallery.

## Brand provenance

`frontend/public/brand/sorted-logo-tile.svg` is the authoritative tile. `frontend/public/design-media/c41-app-store/brand-icon.svg` is a byte-identical copy, with its original 1024 × 1024 canvas. Export and validation check those bytes and record both source hashes. Neither theme inverts, crops or recolours it. The obsolete cropped light/dark marks are removed from this pack.

## Formats and review

The gallery is `/design/app-store-creative`, registered in `/design`, defaulting to full dark artwork. It offers all three options for Header and Search Results independently, with both themes, safe-area crops and complete-image samples at up to 390 pixels wide. This is a browser size check. Kevin checks the chosen asset in App Store Connect’s own Preview tool before upload.

| Placement | Export | Art safe area |
| --- | --- | --- |
| Header | 3840 × 1646 | x 1097, y 493, width 1646, height 661 |
| Search Results | 3840 × 2560 | x 836, y 765, width 2168, height 1030 |
| Search Results alternative | 1920 × 1280 | Half the master coordinates |

The app icon and optional Sorted name stay entirely within the art safe area. The surrounding graphic deliberately extends to the edges; it contains no essential information. The actual tile remains unchanged, including the subdued contrast of its original slate bars. Text contrast is measured for C, which is the only artwork containing text.

There are 18 opaque RGB PNGs: 12 native masters and six Search alternatives, plus a ZIP and provenance manifest. Apple’s [specifications](https://developer.apple.com/help/app-store-connect/reference/app-information/creative-assets-specifications/) and [asset guidance](https://developer.apple.com/app-store/asset-best-practices/) were checked on 3 December 2026. The original November PSD hashes remain historical measurements. PSDs are not redistributed. The optional universal format is not supplied.

## Reproduction

Run an isolated local Next preview on port 3151, then from the worktree root:

```sh
python3 marketing/c41-app-store/export_assets.py --base http://127.0.0.1:3151
python3 marketing/c41-app-store/validate_assets.py
python3 marketing/c41-app-store/verify_gallery.py --base http://127.0.0.1:3151
```

After an isolated production build and server start on that port, run `python3 marketing/c41-app-store/verify_production.py`. It checks all twelve native artboards pixel for pixel against the exports and verifies both saved-theme overrides and restorations. Unexpected API and external browser requests are refused; app-shell responses use local fixtures only.

The current root inspection, fresh independent review including Kevin’s two new screenshots, native bounds/contrast, phone/desktop gallery checks and rendered divider clearance are recorded in `review.json`, `browser-review.json` and `production-review.json` after execution. Previous rounds do not certify this round.

PRODUCT.md, DESIGN.md and production components remain unchanged. Finish with `scripts/session.sh finish C41 --uat-review`; the coordinator publishes the revised preview for Kevin’s choice. Kevin retains App Store upload. No UAT service restart or store publication is part of this session.

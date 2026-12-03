# C41: colour refinements of the original design

The previous Fall into place composition is restored from `84635cae4`, option A. This round changes the palette while preserving every shape, outline, position, size, spacing and icon byte. It replaces the simplified three-bar redesign.

## Fixed composition

The original ten surrounding rectangles and outlines, their transforms and group structure are recorded in `layout-reference.json`. The app icon is the exact original vector tile, copied unchanged from `frontend/public/brand/sorted-logo-tile.svg` to the C41 pack. Its original lower-bar gradient remains part of that existing asset; no new gradient is introduced.

The native icon boxes remain 600 × 600 in Header, at x 2103 and y 523.5, and 900 × 900 in Search Results, at x 2044 and y 830. The decorative field retains its original full-bleed viewBox and crop. No wording, financial figures, dates, small print or product screenshot is added.

## Palette comparison

| Candidate | Background | Surrounding tones |
| --- | --- | --- |
| A, Deep navy | `#1e293b` | `#28374c`, `#374a60`, `#425366` |
| B, Slate | `#334155` | `#3d4f66`, `#4c627a`, `#576b80` |
| C, Blue slate | `#3c4664` | `#465475`, `#556789`, `#60708f` |

Only those colours vary. The icon is unchanged across every candidate. Each candidate is one opaque image used unchanged on both a white and a black App Store page. Light and Dark controls affect the surrounding review page only; the two page-background examples remain visible together.

The preview at `/design/app-store-creative` compares the palettes side by side on desktop and as paired rows on a phone. The smaller icon below each artwork belongs to the page context. The larger icon inside the header belongs to the restored design. These are background comparisons, not an App Store device simulator.

## Reference proof

`layout-reference.json` records the original Git commit, source hashes, geometry, icon hash, native icon boxes, original palette and golden-master PNG hashes. The exporter renders a private reference with that original dark palette, then compares it pixel for pixel with both original native masters. The captures stay in the ignored review directory. `layout-proof.json` records the result; neither reference capture is a downloadable creative option.

The same exporter checks frozen geometry and icon boxes for every new candidate and captures both review modes to prove identical image pixels. This distinguishes a colour refinement from another layout change.

## Formats

| Placement | Export | Art safe area |
| --- | --- | --- |
| Header | 3840 × 1646 | x 1097, y 493, width 1646, height 661 |
| Search Results | 3840 × 2560 | x 836, y 765, width 2168, height 1030 |
| Search alternative | 1920 × 1280 | Half the master coordinates |

The app icon remains entirely within the art safe area. The surrounding field deliberately extends beyond it, exactly as in the original design. There are nine opaque RGB PNGs: six native masters and three Search alternatives, plus a ZIP and provenance manifest. No Light/Dark artwork copies are supplied.

Apple’s [specifications](https://developer.apple.com/help/app-store-connect/reference/app-information/creative-assets-specifications/) and [asset guidance](https://developer.apple.com/app-store/asset-best-practices/) were checked on 3 December 2026. Historical November PSD hashes in `specs.json` identify the original safe-area measurements. The optional universal 5244 × 2950 format is not supplied.

## Reproduction and evidence

With an isolated local Next preview on port 3151, run from the worktree root:

```sh
python3 marketing/c41-app-store/export_assets.py --base http://127.0.0.1:3151
python3 marketing/c41-app-store/validate_assets.py
python3 marketing/c41-app-store/verify_gallery.py --base http://127.0.0.1:3151
```

The reference proof reads historical files from Git using the pinned commit; it does not change Git state. All screenshots wait for the icon image to decode. A first production export introducing a new public filename requires restarting only the isolated preview server before gallery checks, never a UAT service.

After an isolated production build and server start on that port, run `python3 marketing/c41-app-store/verify_production.py`. It checks all six native masters in both review-page themes and restores saved theme preferences. Unexpected APIs and external requests are refused; app-shell responses use local fixtures.

The current root inspection, fresh independent fidelity review, geometry and reference proof, exact downloads and G474 heading/identity clearance are indexed in `review.json`, `layout-proof.json`, `browser-review.json` and `production-review.json`. A previous round’s evidence does not certify this round.

PRODUCT.md, DESIGN.md and production components remain unchanged. Finish with `scripts/session.sh finish C41 --uat-review` so the coordinator publishes the colour refinement for Kevin’s choice. Kevin retains App Store upload. No UAT service restart or store publication is part of this session.

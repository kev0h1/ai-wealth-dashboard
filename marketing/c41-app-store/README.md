# C41: one header colour for both pages

Rework from Kevin’s 3 December 2026 App Store comments. Each candidate is one opaque image, used unchanged on both a white and a black App Store page. Page theme is a review context, not a second exported artwork.

## Colour comparison

All three candidates use identical enlarged, wordless artwork. Only the background changes:

| Candidate | Background | Source |
| --- | --- | --- |
| A, Deep navy | `#1e293b` | Existing dark surface |
| B, Slate | `#334155` | Existing dark hairline/slate |
| C, Blue slate | `#3c4664` | A blue slate derived from the same neutral palette |

Two angled bars echo Sorted’s existing falling-stacks identity; one flat Penny-violet bar completes the composition. These are three deliberately placed vector bars, without the icon tile. There are no background pills, placeholder-like boxes, slogans, dates, small print, financial figures, outcome claims, generated scenes or new gradients. The optional line from the comments is not needed for this wordless comparison.

The original app icon appears below the image only in the review-page context, as it would below the header. It is not part of any exported PNG. Candidate colours, shapes and source hashes are recorded in the manifest. The shapes are hand-authored vector composition, not a byte-identical logo or a product screenshot. The exact existing app tile is referenced as the source for the falling-bar identity and used unchanged outside the artwork.

## Reviewing the candidates

The preview at `/design/app-store-creative` displays all three colours side by side on desktop, with each candidate shown against both white and black pages. Phone layouts stack those same paired comparisons. Each pair uses the identical image URL and file bytes. Light and Dark controls affect the surrounding review page only; the two page-background examples remain visible together.

Use Full artwork for the complete band, Safe-area close-up for the central crop or At 390 px for a small complete-image sample. The plain icon/name row is context, not a replica App Store listing. These are background comparisons, not an App Store device simulator. Kevin checks the selected colour in App Store Connect’s own Preview tool before upload.

## Formats

| Placement | Export | Art safe area |
| --- | --- | --- |
| Header | 3840 × 1646 | x 1097, y 493, width 1646, height 661 |
| Search Results | 3840 × 2560 | x 836, y 765, width 2168, height 1030 |
| Search alternative | 1920 × 1280 | Half the master coordinates |

All three primary bars remain within the art safe area. There are nine opaque RGB PNGs: six native masters and three Search alternatives, plus a ZIP and provenance manifest. No Light/Dark copies are supplied. Apple’s [specifications](https://developer.apple.com/help/app-store-connect/reference/app-information/creative-assets-specifications/) and [asset guidance](https://developer.apple.com/app-store/asset-best-practices/) were rechecked on 3 December 2026. Historical November PSD hashes in `specs.json` identify the original safe-area measurements; PSDs are not redistributed. The optional universal 5244 × 2950 format is not supplied.

## Reproduction and evidence

With an isolated local Next preview on port 3151, run from the worktree root:

```sh
python3 marketing/c41-app-store/export_assets.py --base http://127.0.0.1:3151
python3 marketing/c41-app-store/validate_assets.py
python3 marketing/c41-app-store/verify_gallery.py --base http://127.0.0.1:3151
```

When making the first exports against a production build, start the isolated preview server again after exporting so Next recognises the new public filenames. This applies only to the local preview, never a UAT service.

After an isolated production build and server start on that port, run `python3 marketing/c41-app-store/verify_production.py`. It checks each of six native masters in both review-page themes, plus saved-theme restoration. Browser traffic uses shell fixtures; unexpected APIs and external requests are refused.

Current root inspection, fresh independent review, native bounds, identical-context images, exact downloads and measured G474 heading/identity divider clearance are indexed in `review.json`, `browser-review.json` and `production-review.json`. A previous round’s evidence does not certify this round.

PRODUCT.md, DESIGN.md and production components remain unchanged. Finish with `scripts/session.sh finish C41 --uat-review` so the coordinator publishes the colour comparison for Kevin’s choice. Kevin retains App Store upload. No UAT service restart or store publication is part of this session.

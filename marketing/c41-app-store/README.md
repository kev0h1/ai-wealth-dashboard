# C41: Header without icon

Revision: `header-without-icon`, following Kevin's feedback: “Almost there, I don’t think we need the icon in the header”.

## Scope

Only the Header artwork's app-icon subtree is removed. The Header retains its full ten-bar-and-outline Fall into place composition, all transforms, crop, spacing, CSS and the existing Deep navy, Slate and Blue slate palettes. There is no redesign, new copy or additional colour change.

Search Results are unchanged. Its icon, geometry and all six Search PNGs must remain pixel-identical to baseline `7818086b4da30597240d08818cacc4ebb15a6a80`. The genuine contextual app icon below each artwork sample remains in the review page; it is not part of an exported PNG.

## Evidence boundary

Historical original-`84635` proof retains full Search equality. Header fidelity applies outside the approved removed-icon bounds `[2101,521,2705,1126]`; inside those bounds the Header must be a uniform, otherwise unchanged background. Current verification passed: all nine RGB assets and ZIP, zero Header differences outside the removed icon, and all six Search exports pixel-identical to the accepted baseline. Root and fresh independent review inspected the native sheets and six complete responsive captures; the independent disposition is ship. The gallery passed 24 cases, 11 exact downloads and 168 measured G474 bands. Production passed 12 native pixel matches and both saved-theme restorations. Mandatory repository finish is recorded separately on the C41 board.

The gallery remains at `/design/app-store-creative`, with Header and Search Results, all three palettes, white and black external App Store page contexts, and safe-area, full-artwork and 390px views. The contextual icon remains below the image only. The pack retains nine RGB assets: six native masters and three Search derivatives, plus manifest and ZIP. Kevin checks a selected asset in App Store Connect Preview before upload.

PRODUCT.md, DESIGN.md and production components remain unchanged. Root owns QA reports, final board state, Git and session finish.

## Formats and reproduction

| Placement | Export | Art safe area |
| --- | --- | --- |
| Header | 3840 × 1646 | x 1097, y 493, width 1646, height 661 |
| Search Results | 3840 × 2560 | x 836, y 765, width 2168, height 1030 |
| Search alternative | 1920 × 1280 | Half the master coordinates |

With an isolated production preview on port 3151, run from the worktree root:

```sh
python3 marketing/c41-app-store/export_assets.py --base http://127.0.0.1:3151
python3 marketing/c41-app-store/validate_assets.py
python3 marketing/c41-app-store/verify_gallery.py --base http://127.0.0.1:3151
python3 marketing/c41-app-store/verify_production.py
```

The exporter reads pinned historical assets from Git without changing Git state. It checks every surrounding shape and palette value, verifies Header pixels outside the former icon, and compares all six Search exports in full. Light and Dark affect the review shell only, and each pair of external white and black page contexts uses the same opaque PNG. The original source tile remains unchanged for Search and the contextual identity rows.

Evidence is recorded in `layout-proof.json`, `browser-review.json`, `production-review.json` and `review.json`; private reference and responsive captures live under `.impeccable/review/c41/`. Finish with `scripts/session.sh finish C41 --uat-review` for coordinator deployment. Never restart a UAT service from the worktree.

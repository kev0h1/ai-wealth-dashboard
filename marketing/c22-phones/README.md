# C22 phone marketing round

Revised store artwork for Kevin's 24 and 25 November feedback. Review at
`/design/marketing-phones`. This is a design round for choosing a composition,
with downloadable assets, not permission to publish to either store.

The 30 November revision adds a separate Android Play portrait option at
1080 × 1920. Its eight core stories have light and dark sets and A/B
compositions, with four new ZIPs. The corrected set surrounds the product with
a complete Pixel 9 Pro XL illustration. The chassis and display keep their native
proportions inside the 9:16 canvas. A uses a 412-pixel logical product width and
B uses 400 pixels, uniformly scaled into the display and captured at 3x. The
camera has a clear safe strip beneath it, with no clock or system status icons. The original four phone formats,
144 PNGs, 16 ZIPs and earlier films remain byte for byte unchanged.

The C53 copy revision updates the store listing for the approved B65, B67 and
B69 plan reshape. It leads with the payday promise and read-only boundary,
introduces Penny as Sorted's assistant, and explains the free Statements plan,
current paid tiers and picked-plan trials. Connector benefits and plan
contrasts are deliberately absent from published copy pending Finexer approval.
Download it from the phone gallery footer. Regenerated field counts,
entitlement sources and the pending Finexer approval are recorded in
`listing-copy-review.md`.

The latest content revision shows two genuine current-account Available figures
under Home's Spend from. It gives Upcoming's payment and account groupings their
own images, rather than inventing a new product tab control. Give your money a
purpose now shows Penny reviewing a new one-off, with its amount, date, source
account and confirmation actions. All three changes use existing product
renderers and one reconciled fictional household.

The 25 November fidelity correction restores Spend's production period controls,
pace hero, Changes/Spending/Charts navigation, pay-arrived event and continuous
journey rail. Its example shows one real pace chart, using the same authoritative
pace series as the hero. Optional transfer reviews remain absent because this
fictional example has none. The app's own financial typography and components
are retained.

The handset status area has no clock, signal or battery glyphs. The light safe
strip extends below the whole camera cutout: its top inset is 48 pixels on the
iPhones and 36 pixels on Pixel, including clearance below the Pixel camera ring.
The dark version uses the corresponding dark screen fill. The physical camera
cutout, bottom safe area and app navigation retain their existing geometry. Upcoming now leads
with “See what’s coming up and what needs attention.” The named Monzo current
account makes the source of the planned car-service payment explicit.

The handset now has an in-flow navigation footer, so the complete goal proposal,
Create goal, Cancel and Edit schedule remain visible at the initial position.
The model body and its display have separate fixed proportions; the app is laid
out at canonical logical widths of 402, 440, 414 and 412 pixels and uniformly
scaled into the display. Content cannot widen a short handset stage. Both A
and B retain the complete phone, including its navigation and gesture area.

The continuous lines in the earlier images came from a one-pixel border around
the whole captured product image in `marketing-kit/store/store.module.css`.
That rectangle continued through the gaps between the product's own cards.
This round renders production components directly inside a handset. There is
no captured-image wrapper around the groups of cards. The cards retain their
own production borders and dividers.

## Review directions and exports

- Retained A, Full phone: a compact headline and the complete handset.
- Retained B, Close view: a smaller heading and a closer view of the complete handset.

The additional Play format uses A, Full phone and B, Close view. Both keep
the complete Pixel handset within the 9:16 canvas. B uses a slightly larger
handset and a closer logical viewport. The full goal card, all actions and the
bottom navigation remain visible. Only Play download URLs receive the
`pixel-frame-2026-11-30` revision query, so cached frameless images are replaced.

Each direction has one ordered set per format and theme. Themes never alternate
within a set. The eight stories are Left to spend, Upcoming payments, Upcoming
by account, Cover the gap, Spending changes, Plan a one-off, Plan with Penny and
Change a planned payment. The Penny chart story is omitted. The stable `aside`
story URL now opens the one-off creation story.

The retained phone gallery contains 144 RGB PNGs: 128 core images and 16 additional 50/30/20
images. Its 16 ZIPs still contain the eight ordered core images each. The
additional comparison is downloaded separately and can replace another image
when selecting a final eight-image store set. Individual files and the selected
ZIP are linked from the gallery.
The manifest and assets live at `/design-media/c22/phones/`.

Android Play adds 32 RGB PNGs and four ZIPs, giving 176 phone images and 20
ZIPs in total. Choose Android Play portrait (9:16) in Device export. It has
the same eight-story upload order, displayed above the individual PNG links
and recorded in each ZIP's `order-and-provenance.json`. The selected pack's
files all use one theme and direction. Its separate `play-manifest.json`
download records every set and its order. The optional 50/30/20 image stays
available in the original formats; the Play pack has eight core stories.
Unzip the selected pack and upload its eight PNGs in filename order, 01 to 08.

C58 adds **Android Play portrait with headline (9:16)** to Device export.
It places the catalogue headline above the full Pixel frame, with direction A
giving the headline more room and direction B giving the handset more room.
Each direction has an eight-image ZIP in both light and dark. Download order,
fictional data and source checksums are recorded in `play-headline-manifest.json`.
The Spend image ends the journey at the payday arrival so it fits above the
navigation. The 32 full-height Play PNGs and their original ZIPs are still available.

| Format | Pixels | Illustrative model |
| --- | --- | --- |
| iPhone with Dynamic Island, medium | 1206 × 2622 | iPhone 16 Pro |
| iPhone with Dynamic Island, large | 1320 × 2868 | iPhone 16 Pro Max |
| iPhone with Face ID, large | 1242 × 2688 | iPhone 11 Pro Max |
| Android phone, 20:9 | 1080 × 2400 | Pixel 9 Pro XL |
| Android Play portrait, 9:16 | 1080 × 1920 | Pixel 9 Pro XL |

The surrounds are coded hardware illustrations with model-specific cutouts and
proportions. They are not simulator captures or photographs of physical devices.
The Android composition uses a taller 20:9 export canvas. Its illustrated Pixel
display keeps the model's own resolution ratio; that display is distinct from
the physical chassis ratio.

The retained iPhone options are supplied without alpha channels. Select the
category required by the submitted build in App Store Connect.
[Apple screenshot specifications](https://developer.apple.com/help/app-store-connect/reference/app-information/screenshot-specifications/).
Google Play's phone screenshot rules, checked on 30 November 2026, require
JPEG or 24-bit PNG without alpha, dimensions from 320 to 3840 pixels, and a
longest side no more than twice the shortest. Portrait recommendation surfaces
use at least 1080 × 1920 at 9:16. The new set meets that requested image format.
The retained 1080 × 2400 Android artwork is marketing material and falls outside
the current two-to-one upload limit. The earlier README's 2.3:1 claim was wrong.
[Google Play preview asset requirements](https://support.google.com/googleplay/android-developer/answer/9866151?hl=en).
Device proportions were checked against Apple's
[iPhone 16 Pro](https://support.apple.com/en-us/121031),
[iPhone 16 Pro Max](https://support.apple.com/en-us/121032) and
[iPhone 11 Pro Max](https://support.apple.com/en-us/111878) specifications,
and [Google's Pixel specifications](https://support.google.com/pixelphone/answer/7158570).

## One fictional example

Alex Taylor's current pay period is 30 October to 29 November 2026, following
the same monthly payday rhythm as the pure-engine goal preview. The capture date
is 17 November, day 19, with 13 days until payday. All figures are invented and
local to the preview.

| Figure | Reconciliation |
| --- | --- |
| Current accounts | Monzo current account £555 + Starling Spending £150 + Bills £68 = £773 |
| Upcoming payments | Energy £188 on 20 Nov + Broadband £38 on 23 Nov + Boiler service £95 on 26 Nov = £321 |
| Accounts after those payments | £773 − £321 = £452 |
| Groceries still reserved | £250 period target − £220 already matched = £30 |
| Left to spend, estimated | £452 − £30 reserved − £110 buffer = £312 |
| Suggested cover move | £120 from Monzo current account to Bills; £68 + £120 − £188 = £0 on Bills |
| Monzo Available before that move | £555 − £133 own bills − £30 reserve = £392 |
| Monzo Available after that suggested move | £392 − £120 = £272 |
| Starling Available | £150, with no payments or plans leaving it this period |
| Bills Available after that suggested move | £68 − £188 + £120 = £0 |
| Global buffer stays global | £272 + £150 + £0 − £110 = £312 pooled Left to spend |
| Spend this period | £860 Out, including £240 Eating Out and £620 in the other categories |
| Usual by day 19 | £740, including £120 Eating Out; the £120 difference is entirely Eating Out |
| Cash history | Monzo opening £15 + £1,800 income − £860 Out − £400 moved to savings = £555; Starling stays at its opening £150 |
| Savings, excluded from Left to spend | Opening £100 + £400 moved in = £500 |

Only the unfilled grocery remainder is reserved from current cash. An earlier
draft wrongly treated a completed £250 set-aside as another £250 reservation;
that draft was corrected before export. This follows the production allocation
contract, which reserves `max(0, amount_per_period - filled_this_period)`.

Spend from and By account use the same production Available reading. An account
figure is its own balance after payments, plans and suggested moves. The £110
buffer is deducted once from the pooled headline, never allocated across the
account rows. Home keeps its existing scope sentence and visible How we got
£312 disclosure. Opening that disclosure shows £452 after payments, less £30
set-aside and £110 buffer. Its meaning is not changed for a neater screenshot.
Suggested cover is a recommendation: November's Energy payment still needs
£120 moved in, and the account row explicitly says Move suggested.

The car-insurance goal is a prospective plan: three £200 contributions on
30 November, 30 December and 30 January, with nothing reserved in this current
period. Its schedule preview uses the existing pure-engine fixture. The Boiler
service conversation demonstrates reviewing a change from £90 on 24 November
to £95 on 26 November. The Upcoming story shows the resulting £95 plan. Neither
confirmation nor the cover suggestion moves money in a bank.

Give your money a purpose shows a pending, unsaved Car service one-off for £120
on 12 December 2026, paid from Monzo current account. This uses Penny's existing `add_planned`
contract and real confirmation card. It does not show a manual set-aside feature
that Penny cannot currently create. The future payment is absent from November's
£321 due and £30 reserve, so the current £312 estimate is unchanged. Its real
Confirm and Cancel actions remain wholly above the navigation.

The additional 50/30/20 image uses the production SpendShapeCard and its compact comparison with
a separate, completed pay period, 30 September to 29 October 2026. Its £1,800
income funded Fixed £900, Moved £300 and Free £450, leaving £150. The example
amounts are £900, £360 and £540 respectively, so the signed differences are
£0, −£60 and −£90. This neutral reference is not a target or the current £312
left-to-spend forecast. There is one completed period and no invented average
or trend. Each image records its own period in the provenance manifest.

## Rendering and validation

The source is `frontend/app/design/marketing-phones/`. Real production renderers
supply the financial UI. The small page headers and fixture host provide context;
the phone hardware belongs only to the marketing composition. There is no
authenticated account data and no feature API call.

Run from the worktree root with a local preview on port 3158:

```sh
python3 marketing/c22-phones/export_assets.py --play
python3 marketing/c22-phones/validate_assets.py --current-source
python3 marketing/c22-phones/verify_gallery.py
python3 marketing/c22-phones/verify_play_gallery.py
```

For the C58 headline format, run these against the same local preview:

```sh
python3 marketing/c22-phones/export_assets.py --play-headline
python3 marketing/c22-phones/validate_assets.py --current-source android-play-headline
python3 marketing/c22-phones/verify_play_gallery.py --format android-play-headline
```

The headline capture writes only its own PNGs, ZIPs and manifest. Browser
measurements and renders are saved under `frontend/.screens/c58/`.

The exporter captures the final CSS artboard at device scale factor 3. There is
no screenshot intermediate and no raster enlargement. It checks artboard size,
visible screen height, excluded Penny-chart and obsolete payday copy, and unexpected
network requests. Every PNG has source metadata and a checksum. The manifest
records the checked-in component and formatter source hashes; each ZIP records
its exact sequence and provenance.

`manifest.json` keeps the retained handset exports and their historical source
fingerprint. It is not evidence that those earlier images were recaptured from
today's components. `play-manifest.json` records the new Play exports, the current
source dependency snapshot and a pinned reference to the preserved manifest.
`retained-asset-hashes.json` pins all 707 existing marketing files outside the
37 replaced Play outputs. C53 subsequently regenerates `listing-copy.json`
for the approved B65/B67/B69 plan reshape and updates its preservation pin; the
other 706 files stay unchanged. No preservation exemption is added. See
`listing-copy-review.md` for the release dependency, copy hashes and reproduction
command. The earlier frameless pixel-equivalence report is retired;
this correction intentionally changes those 32 images. It also checks every new PNG's IHDR dimensions,
8-bit RGB colour type, absent alpha, byte size below 8,000,000, embedded source
metadata and checksum, plus all four ordered ZIPs. The per-file result is
`play-validation.json`.

The normal `check:c22-play-assets` gate checks asset integrity, preservation and
upload constraints without changing evidence or freezing unrelated application
source. Explicit `--current-source` additionally checks the captured dependency
snapshot against the current checkout and writes the release evidence. Run that
strict profile when exporting or reviewing C22; an earlier captured image is
historical after its render dependencies change.

The new Play gallery verifier covers 320, 390 and 1440-pixel viewports in both
themes, keyboard direction changes, the native format selector, actual ZIP
downloads, current download bytes, filtered core stories and invalid or retained
extra-story query values. Its captures are under `frontend/.screens/c22-play/`,
with results in `play-gallery-review.json`. Export geometry and financial/action
checks are recorded in `play-export-review.json`.

Browser review covers phone and desktop galleries, both themes, all handset
formats, controls, downloads, readable content, model cutouts and balanced
divider clearance. The independent review and export measurements are recorded
beside this brief. A preview capture proves the marketing composition only.
The focused `layout_checks.py` acceptance gate additionally checks body/display
ratios, uniform scaling, camera clearance, the absence of a handset clock,
the visible Spend hero/navigation/rail, and the full
goal card plus action text ranges above the actual navigation. Document-level
scroll metrics alone are insufficient evidence for action visibility.
The gallery verifier writes its captures to the ignored
`frontend/.screens/c22-phones/` directory.

The earlier social images and films remain at `/design/marketing-kit`. C41's
separate App Store Header and Search Results artwork remains at
`/design/app-store-creative`. Those are earlier deliverables and are not this
revised phone screenshot pack.

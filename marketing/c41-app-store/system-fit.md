# C41 icon-led artwork: system fit

## Scope and current direction

C41 is a temporary App Store creative round, not a production-surface redesign. It keeps Sorted's Calm Cockpit restraint while allowing the Header to be more imaginative than an in-app screen: A, **Fall into place**, and B, **The stack, up close**, are wordless; C, **Simply Sorted**, contains only the name Sorted. There are no financial figures, product claims, screenshots, customer data or invented interface states.

The artboards use the established Mist Canvas / Midnight Canvas pair (`#f0f2f7` / `#0f172a`), Ink / Paper Ink (`#0f172a` / `#f1f5f9`), slate-derived surroundings and Figtree. C uses the same Figtree family as the product wordmark. No money figure occurs, so the JetBrains Mono rule does not apply. The surrounding forms are neutral hand-authored vectors based on the original bars' proportions and opposing angles; they are explicitly a field, not a second logo.

## Brand-source boundary

`frontend/public/brand/sorted-logo-tile.svg` is the authoritative app tile. `frontend/public/design-media/c41-app-store/brand-icon.svg` is a byte-identical copy on the original 1024 × 1024 canvas (both currently resolve to SHA-256 `997f17906fc43afbf19f76ff9d76ea21a360bb3c8b7430ac9c045b18e891bc99`). Every option uses that same original dark tile in both light and dark modes. It is neither inverted, recoloured, cropped nor replaced with an icon-library approximation.

The tile's existing lower-bar gradient is a user-pinned logo exception: it is part of the approved source artwork, not a new decorative gradient. C41 introduces no gradients in its canvas, type or vector surroundings. This preserves the Penny Gradient Rule for production AI surfaces while honestly retaining the original app icon.

## Gallery and accessibility fit

The gallery separates Placement, Artwork theme and Artwork view into labelled `nav` groups. Its URL-backed links expose the selected item with `aria-current`, the skip link reaches the options, download links name their files and control faces have a 44px minimum height. Within each gallery image, the embedded icon is hidden from assistive technology because the complete image carries the meaningful option description; that avoids repeating the same brand name.

The gallery's indigo link and keyboard-focus treatment support review navigation only. They do not turn the brand-art artwork into a Penny or advice surface. The design preview may use its own generous review layout because it is not a production financial workflow.

## Required review boundary

G474 still applies to the gallery's bounded placement-heading band. Before delivery, measure the complete rendered heading block, including padding, line height, child margins and the next sibling gap, above and below its dividers in both themes at phone and desktop widths. The two clearances must be within 1px, and a following section must not add a second boundary or asymmetric space.

The current evidence is recorded in `review.json`, `browser-review.json` and `production-review.json`: all 18 assets, 24 gallery cases and 20 downloads passed; the placement-heading band measured 20/20px at 320px and 390px, and 19/20px at 1440px, in both themes, with zero child margins and a 12px next-sibling gap. The production build and TypeScript passed, all 12 native artboards matched their exported pixels, and saved theme preferences restored unchanged. A fresh review found no material visual defects after the required stale-evidence-record correction and returned a ship verdict for that correction scope. Root removed reviewed uploads `75789` and `75790`.

The mandatory normal repository finish remains pending and will be recorded on the board after commit. App Store Connect Preview remains Kevin's upload-stage check.

## Preserved sidecars and observed drift

PRODUCT.md, DESIGN.md and production components remain outside this round's scope. Existing DESIGN.md frontmatter still names a system-ui typography stack while its normative prose and the current application use Figtree. That pre-existing documentation drift is recorded here without repair.

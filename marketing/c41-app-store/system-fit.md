# C41 universal header band: system fit

## Scope and direction

C41 is a temporary App Store creative comparison, not a production-surface redesign. It asks one practical question: which single header colour works on both white and black external App Store pages? Candidates A, B and C use identical, wordless three-bar artwork on `#1e293b`, `#334155` and `#3c4664` respectively. The two page contexts are user-pinned review examples of external App Store pages, not a change to the product's Mist Canvas or Midnight Canvas.

Each candidate is one universal PNG per placement, used unchanged in both contexts. There are six native masters, Header and Search Results for each candidate, plus three Search derivatives, for nine assets total. There are no light/dark artwork variants, words, dates, fine print, figures, financial claims, screenshots, generated scenes, placeholder-like boxes, full icon tiles or new gradients in the native exports.

## Brand and palette boundary

The artwork is a hand-authored SVG composition, not a byte-identical logo. Its top `#cbd5e1` and middle `#94a3b8` bars retain the original falling-stacks identity through opposing `6.86°` and `-6.84°` angles, while being scaled and repositioned for the Apple art safe area. The third, settled bar is flat Penny Violet `#7c3aed`.

The flat violet accent is explicitly permitted by the latest C41 brief. It is not a new decorative gradient and does not extend the Penny Gradient Rule beyond production advice surfaces. The three candidate backgrounds and neutral bars inherit C22's slate family; the review interface inherits C22 Figtree and neutral/slate treatment. No currency figure occurs, so the JetBrains Mono rule does not apply.

`frontend/public/brand/sorted-logo-tile.svg` remains the actual original app icon. It appears only below the native image in the review-page identity context, exactly to show that the real listing icon would sit below the header. It never appears inside, or is exported with, any C41 native artwork.

## Gallery and accessibility fit

Placement, review page and artwork view are separate labelled navigation groups with URL-backed selected states. The gallery retains its skip link, visible keyboard focus, named downloads and 44px minimum control faces. Each complete exported artwork has an option-specific alternative; the preview-only icon is hidden from assistive technology because its adjacent name supplies that context.

White and black contexts display the exact same candidate URL and bytes side by side. The Light and Dark review controls change only the gallery surround, never the export. This makes the comparison legible without claiming to simulate an App Store device preview.

## Required review boundary

G474 applies to the bounded placement-heading band and to all six preview-only context identity rows, three candidates by two external page contexts. Each must be measured at phone and desktop widths in both review themes: include padding, line height, child margins and the next sibling gap, and confirm the complete content block has balanced 20px top and bottom clearance within 1px. The owning row must supply its own boundaries, with no duplicate divider or extra following gap.

The current `review.json`, `browser-review.json` and `production-review.json` record a pass for all nine RGB assets, current source hashes and ZIP; all six masters are pixel-identical in both review modes; 24 gallery cases and 11 exact downloads also pass. Both white and black contexts use the same PNG URL. Across 168 measured bands, the heading measured 20/20px at 320px and 390px and 19/20px at 1440px in both shell themes; all six context identity rows measured 20/20px at every width and theme, with zero margins, a 12px heading following gap and no identity-row following gap. The production build and TypeScript passed, 12 native mode comparisons matched, and both saved themes restored unchanged.

A fresh full independent review returned ship with no material findings and recommends B, Slate (`#334155`). No new user image was supplied this turn, so there was no input image to remove. Mandatory repository finish remains root-owned, pending after commit, and its outcome will be recorded on the board. App Store Connect Preview remains Kevin's upload-stage check.

## Preserved sidecars and observed drift

PRODUCT.md, DESIGN.md and production components remain outside this round's scope. The Impeccable launcher and detector were previously unavailable, so this comparison uses the supplied product and design context with standard reviewer/documenter substitution. Existing DESIGN.md frontmatter still names a system-ui typography stack while its normative prose and the current application use Figtree; that pre-existing documentation drift is recorded without repair.

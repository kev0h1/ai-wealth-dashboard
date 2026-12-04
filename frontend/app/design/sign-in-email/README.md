# A201 sign-in email design round

Impeccable, Operate mode, code-led extension of Sorted's Calm Cockpit identity. Preserve A197's wording, subject, six contiguous digits and plain-text part. Use the existing Sorted icon, native email-safe fonts, neutral code text, no marketing or Penny gradient.

- A, Quiet card: branded identity row, one bounded message and a centred code surface.
- B, Plain letter: identity and code separated by hairlines, with a single reading edge.

Review at `/design/sign-in-email?variant=a|b&mode=light|dark&state=email|images-off|plain`. The page uses the same fixed-fixture HTML generator as its HTML downloads. Downloads include automatic dark-mode CSS and Outlook conditional layout. The browser's dark view explicitly selects the intended palette; it does not emulate Gmail or Outlook's automatic inversion. The images-hidden view is an image-free fallback, not an exact mail-client blocked-image placeholder.

The icon already exists at `/icons/icon-192.png`. HTML downloads reference `https://wealth.auriqltd.co.uk/icons/icon-192.png`; the gallery uses the local copy. An unauthenticated HEAD request returned `200 image/png` on 4 December 2026. Recheck before enabling the chosen sender template. No recipient or code appears in an asset URL.

This phase does not change the production sender. After Kevin's choice, port the chosen template into the backend provider. Extend `EmailProvider.send` and both Resend and Postmark payloads to carry HTML alongside the exact plain-text body, with provider-payload coverage in the A197 tests. Test the delivered multipart message in Gmail, Apple Mail and Outlook in both appearances. Confirm tracking is disabled in Resend's sending-domain settings. Use a disposable fixture code, never a real person's active code, in saved evidence. The sender-avatar plan is in `docs/ops/A201_EMAIL_BRANDING.md`.

QA inventory: both designs, both themes, true 320/390 px phone and 1440 px desktop widths, all three views, keyboard navigation and visible focus, URL state retention, both downloads, selectable six-digit text, missing images, inline-style baseline, automatic dark CSS, narrow-screen wrapping, and measured top/bottom clearance for sender, logo identity and code bands. Real-client delivery testing remains pending.

Verified on 4 December 2026 in headless Chrome with device-metrics viewport overrides: all 36 combinations of width, theme, design and view fit without horizontal overflow. All review controls have 44px targets. Touch navigation retains the query state, keyboard focus is visible, and both downloaded files match their generators. Plain text matches A197's `code_email` byte for byte. Exported HTML selects the intended automatic dark palette and retains a readable light baseline when head styles are removed. No runtime exceptions were recorded. The sender-avatar comparison also fits at both phone widths after its mobile layout correction.

Rendered divider clearances, measured from each boundary to the complete content block: sender 20/20px, code 20/20px, logo identity 23.5/23.5px or 24/23.5px due to collapsed table borders. Maximum asymmetry is 0.5px in both themes across phone and desktop, within the 1px rule. Screenshots were inspected directly; they are evidence of the previews only.

Delete this preview and its index entry when the chosen design ships, subject to AGENTS.md's retained-reference exceptions.

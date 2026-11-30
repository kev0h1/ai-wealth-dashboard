# C22 store listing copy review

Reviewed 30 November 2026. This is upload copy only, not a store submission
or publication approval.

## Platform fields and limits

The shared fields in `frontend/app/design/marketing-kit/content.json` and
`frontend/public/design-media/c22/listing-copy.json` are intentionally the
same so the downloadable hand-off and preview cannot drift.

| Platform | Field | Count | Limit |
| --- | --- | ---: | ---: |
| Apple | Name | 21 characters | 30 characters |
| Apple | Subtitle | 26 characters | 30 characters |
| Apple | Promotional text | 167 characters | 170 characters |
| Apple and Google Play | Description | 2,354 characters | 4,000 characters |
| Google Play | Short description | 74 characters | 80 characters |
| Apple | Keywords | 71 UTF-8 bytes | 100 UTF-8 bytes |
| Apple and Google Play | What's new | `First release of Sorted` | Required release text |

Apple source: [Platform version information](https://developer.apple.com/help/app-store-connect/reference/app-information/platform-version-information/).
Google Play source: [Create and set up your app](https://support.google.com/googleplay/android-developer/answer/9859152).

## Claim sources

| Listing claim | Source of truth |
| --- | --- |
| Statements is free, is statement-upload only and has no open banking | `backend/app/core/subscription.py`, `Tier.STATEMENTS` and `TIER_LIMITS` |
| Statements limits: 10 uploads a month, 90 days history, 10 Penny messages | `backend/app/core/subscription.py`, `TIER_LIMITS[STATEMENTS]` |
| Paid plans include all features and differ in connected-account and Penny-message limits | `backend/app/core/subscription.py` module contract; `frontend/components/Onboarding.tsx` plan copy |
| Lite, Standard and Plus limits | `backend/app/core/subscription.py`, `TIER_LIMITS`; `frontend/components/PlanPicker.tsx`, `TIERS` |
| Sorted never transfers money | `PRODUCT.md`, payday-plan boundary; `docs/compliance/finexer-agent-controls-2026-09.md` section 33 |
| Finexer agency wording | `frontend/lib/regulatoryCopy.ts`, `TRADING_NAME_DISCLOSURE` followed by the fixed `AGENT_DISCLOSURE` |

The Finexer wording is included once, verbatim from the approved constants. It
names Finexer LTD as the authorised firm and does not state or imply that
Sorted or AURIQ LTD is authorised. Kevin's final confirmation with Finexer
remains pending outside the upload copy; this document does not create or
claim that confirmation.

## Copy checks

- One opening promise is paired with the read-only, manual-transfer boundary.
- Penny is introduced as Sorted's assistant. The listing does not promote a
  Penny chart.
- The retired `adapted 50/30/20 reference` and the internal permissions term
  have been removed.
- Investment wording describes tracking only. `Capital at risk` is absent.
- Disclaimers appear once, at the end of the description.

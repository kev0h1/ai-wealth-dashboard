# C22 store listing copy review

Updated 8 December 2026 for C53's approved plan reshape. This is upload copy
only, not a store submission or publication approval. Release with or after
B65, B67 and B69, never before the matching entitlements and terms. Connector
benefits and plan contrasts are hidden from published copy pending Finexer
approval.

## Platform fields and limits

The shared fields in `frontend/app/design/marketing-kit/content.json` and
`frontend/public/design-media/c22/listing-copy.json` are intentionally the
same so the downloadable hand-off and preview cannot drift.

The generator is authoritative for current field counts. Regenerate the
download before recording final counts or hashes; the limits are:

| Platform | Field | Limit |
| --- | --- | ---: |
| Apple | Name | 30 characters |
| Apple | Subtitle | 30 characters |
| Apple | Promotional text | 170 characters |
| Apple and Google Play | Description | 4,000 characters |
| Google Play | Short description | 80 characters |
| Apple | Keywords | 100 UTF-8 bytes |
| Apple and Google Play | What's new | Required release text |

Apple source: [Platform version information](https://developer.apple.com/help/app-store-connect/reference/app-information/platform-version-information/).
Google Play source: [Create and set up your app](https://support.google.com/googleplay/android-developer/answer/9859152).

## Claim sources

| Listing claim | Source of truth |
| --- | --- |
| Statements is free, is statement-upload only, has no connected banks and no trial | `backend/app/core/subscription.py`, `Tier.STATEMENTS` and `TIER_LIMITS` |
| Statements limits: 10 uploads a month, 90 days history, 10 Penny messages | `backend/app/core/subscription.py`, `TIER_LIMITS[STATEMENTS]` |
| Lite: £5.99 monthly or £59.99 yearly, 5 accounts and 40 Penny messages a month | B65 and C53 plan facts in `docs/pricing/trial-reshape-b65.md` |
| Standard: £9.99 monthly or £99.99 yearly, 25 accounts and 150 Penny messages a month | B65 and C53 plan facts in `docs/pricing/trial-reshape-b65.md` |
| Plus: £12.99 monthly or £129.99 yearly, unlimited accounts and 300 Penny messages a month | B65 and C53 plan facts in `docs/pricing/trial-reshape-b65.md` |
| Eligible Lite or Standard pick: 14 days with Standard entitlement; eligible Plus pick: 14 days with Plus entitlement; renewal is on the picked plan unless changed or cancelled | B65 and B69 trial rules in `docs/pricing/trial-reshape-b65.md` |
| One trial per person across plans and platforms, subject to store eligibility; Statements has no trial | B65 and B69 trial rules in `docs/pricing/trial-reshape-b65.md` |
| Connector entitlement is internal only and must not appear in published store copy until Finexer approves it | B65 `TIER_LIMITS`; Finexer approval pending |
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
- Prices are labelled as UK monthly or yearly prices, with no savings claim.
- The trial paragraph explains the picked plan, its 14-day entitlement and
  renewal on that picked plan unless changed or cancelled. Native purchases use
  the picked product directly; no Standard-product crossgrade is required. The
  checkout supplies the actual price and billing period before subscription.
- Published store copy contains no connector benefit, availability or
  plan-comparison claim pending Finexer approval. The internal entitlement row
  above is not publication copy.

## Copy-only regeneration and preservation

Run from the worktree root:

```sh
/usr/bin/python3 frontend/app/design/marketing-kit/export_stills.py --copy-only
cd frontend
npm run check:c22-play-assets
```

C53 regenerates `listing-copy.json` from `content.json.store` and updates only
that file's digest in `retained-asset-hashes.json`, plus the validator's pin of
the baseline itself. The other 706 pinned files retain their exact hashes and
`authorisedChanges` stays empty. The gate now also checks that the downloadable
copy equals the source and fits the existing platform field limits.

Regenerated listing SHA-256: `f73f2e4b874d1356b6ddf86cc7fbb4695b84d0adf471d6eeeb730941d74d7945`.

Verified field counts: name 21, subtitle 26, promotionalText 167, shortDescription 74, keywords 71, description 2845, whatsNew 23.
Counts are characters, except Keywords which is measured in UTF-8 bytes.
No image, film, ZIP or capture manifest is regenerated: none contains the
changed plan copy. Existing capture fingerprints remain historical evidence,
not a claim that the artwork was captured again for C53. In particular, do not
rewrite `play-manifest.json` to claim current-source verification after changing
the listing baseline or validator.

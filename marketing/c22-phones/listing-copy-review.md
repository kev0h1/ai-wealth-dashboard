# C22 store listing copy review

Updated 6 December 2026 for C53's approved plan reshape. This is upload copy
only, not a store submission or publication approval. Release with or after
B65 and B67, never before the matching entitlements and terms.

## Platform fields and limits

The shared fields in `frontend/app/design/marketing-kit/content.json` and
`frontend/public/design-media/c22/listing-copy.json` are intentionally the
same so the downloadable hand-off and preview cannot drift.

| Platform | Field | Count | Limit |
| --- | --- | ---: | ---: |
| Apple | Name | 21 characters | 30 characters |
| Apple | Subtitle | 26 characters | 30 characters |
| Apple | Promotional text | 167 characters | 170 characters |
| Apple and Google Play | Description | 3,015 characters | 4,000 characters |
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
| Lite: £5.99 monthly or £59.99 yearly, 5 accounts, 40 Penny messages a month, no connector | Kevin's approved C53 facts and B65/B67 release dependency on `TODO.md` |
| Standard: £9.99 monthly or £99.99 yearly, 25 accounts, 150 Penny messages a month, connector included | Kevin's approved C53 facts and B65/B67 release dependency on `TODO.md` |
| Plus: £12.99 monthly or £129.99 yearly, unlimited accounts, 300 Penny messages a month, connector included | Kevin's approved C53 facts and B65/B67 release dependency on `TODO.md` |
| One eligible 14-day Standard trial per person, no separate Lite or Plus trial, no Statements trial | Kevin's approved C53 facts and B65/B67 release dependency on `TODO.md` |
| Connector reads information with permission through a compatible AI assistant | `backend/app/routers/mcp.py`; Standard and Plus entitlement follows B65 |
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
- The trial paragraph explains eligibility, Standard renewal and the option to
  cancel or choose another plan for renewal. The checkout supplies the actual
  price and billing period before subscription.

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

The listing SHA-256 changes from
`984f3dc4e9dfb7f85c271eaecc84c9a40ba9cf2622beefe928788c8971ed4ddf` to
`74a311f94a9d96fe4d92f292f68e7d3a94f78bf4d432fa0700454bc35ed18284`.
No image, film, ZIP or capture manifest is regenerated: none contains the
changed plan copy. Existing capture fingerprints remain historical evidence,
not a claim that the artwork was captured again for C53. In particular, do not
rewrite `play-manifest.json` to claim current-source verification after changing
the listing baseline or validator.

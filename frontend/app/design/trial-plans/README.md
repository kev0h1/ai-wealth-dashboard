# B66 approval preview

This temporary, fictional preview demonstrates B66's 7 December 2026 trial contract. It is not production billing, is approval-gated, and is removed when the approved work is folded in under H113.

Open `/design/trial-plans`. The controls expose new checkout, returning, active-trial, day-12 choice and account-limit screens on Web, iOS and Android, in both themes. They also expose usage failure/retry, a failed save and a Lite account-cap consequence. The preview makes no API, checkout, native-store SDK or notification request.

Kevin approved the design on 7 December 2026 with one amendment: hide all
connector references until Finexer approves it. `CONNECTOR_APPROVED` defaults
to false independently of the UAT connector testing flag. This hides feature
lines, plan-choice descriptions, the comparison row and all trial copy,
including review sheets. Carry this restriction into the production fold-in;
enabling the internal testing flag is not approval to advertise the feature.

## Fixture query contract

`state=paywall|returning|trial|choice|limit`, `platform=web|ios|android`, `mode=light|dark`, `period=monthly|annual` and `scenario=ready|over-cap|unavailable|save-error` select the screen fixture. `plan=lite|standard|plus|statements` is the editable draft. `trial=standard|plus` is the fixed active entitlement, defaulting to Standard. `renewal=lite|standard|plus|statements` is the independently saved renewal choice; on an active screen an omitted `plan` defaults to that renewal. `renewal_source=choice` represents a confirmed Web choice. For example:

```text
/design/trial-plans?state=choice&platform=ios&trial=standard&renewal=standard&plan=plus&period=annual
```

Navigation and confirmed Web changes preserve `trial`; a later renewal pick must never infer or reset it. Changing the trial control is the one fixture-control action that sets its initial trial and renewal together. An unconfirmed App Store or Google Play continuation changes neither.

## Trial and choice rules

Lite and Standard checkout picks create a 14-day Standard entitlement. A Plus checkout pick creates a 14-day Plus entitlement, with 300 Penny messages and unlimited connected accounts. The selected paid pick is the renewal plan. This is the same on Web, iOS and Android. Statements is free, has 10 Penny messages and no connected accounts, and never offers a trial or bank connection.

There is one free trial per person across all plans and platforms. The returning screen must not present a second offer, including for Plus. `trial.tier` is the entitled tier and `trial.renewal_plan` stores the paid choice independently. The choice list is all four plans, including Statements; obsolete `apple_plus_upgrade` and `APPLE_PLUS_NO_TRIAL` concepts do not exist in this contract.

All Web and Android active-trial choices take effect at renewal. On iOS, a customer on a Standard trial choosing Plus is the sole exception: it is a paid upgrade, with `effective_at: now` and `ends_trial: true`. The review sheet says that Plus starts and charges now, gives the Plus price clearly, ends the existing Standard trial, and does not offer another free trial. An iOS Plus trial changing to Lite, Standard or Statements remains Plus until renewal.

## Fold-in mapping

The prices mirror the agreed target rates; subscription state, usage, dates and eligibility are fictional. Annual savings are Lite £11.89, Standard £19.89 and Plus £25.89, and Penny allowances remain monthly on yearly plans. The live fold-in must use live SKU prices, trial eligibility and expiry, current subscription state, and confirmed Web/store results. Map Lite and Standard trial checkout to the Standard product; map Plus trial checkout to the Plus product. Store offers must surface Standard and Plus products, one-per-person eligibility, expiry and store confirmation. Preserve live account-ownership, restore and purchase guards. Nothing here is production-ready before approval.

## Manual acceptance

From `frontend`, run against an isolated preview server:

```sh
B66_ORIGIN=http://127.0.0.1:3046 B66_QA_OUTPUT=../.b66-review \
  node app/design/trial-plans/verify.browser.mjs
```

The Chrome harness blocks API and external requests, waits for hydration and uses true phone viewports. It checks monthly and yearly trial mapping and returning anti-repeat behaviour on every platform; fixed Plus entitlement, 47/300 usage and persisted renewal drafts; iOS's Standard-to-Plus immediate exception and Plus-to-lower-plan renewal-only behaviour; Statements; price/savings; keyboard, sheet/Escape/focus, usage retry, account cap, save error, cancellation and limit states. It records overflow, 44px targets and dynamically selected `data-trial-card` divider balance. The bounded evidence set captures the changed Plus checkout, Plus day-12 downgrade, Apple Standard-to-Plus sheet and Apple Plus-to-Lite choice at 390px and 1440px in both themes, plus 320px Plus and sheet routes and the five basic states. Evidence is untracked under `B66_QA_OUTPUT` (default `../.b66-review`).

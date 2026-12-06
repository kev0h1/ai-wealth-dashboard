# Trial and plan reshape, backend (B65, Kevin 2026-12-06)

Prices are unchanged: Lite 5.99, Standard 9.99, Plus 12.99 a month, yearly 59.99, 99.99, 129.99. Monthly and yearly only (B62); an existing six-month subscriber is untouched.

## Plan table (`app/core/subscription.py`, `TIER_LIMITS`)

| Plan | Accounts | Penny a month | Connector calls | Trial |
|---|---|---|---|---|
| Statements | none (no bank) | 10 | 0 | never |
| Lite | 5 (was 10) | 40 | 0 (was 5000) | via Standard |
| Standard | 25 | 150 | 5000 | 14 days |
| Plus | unlimited | 300 | 5000 | via Standard |

Connector gate: `routers/mcp.py` `check_mcp_allowance`, on `tools/call` only, so OAuth and `initialize` are unaffected. Lite and Statements get JSON-RPC error `-32002` "The connector is included in Standard and Plus", with `upgrade_prompt` in `data`.

## Trial rules

- Every trial is 14 days of Standard. The plan picked at checkout (Lite, Standard or Plus) is stored as the renewal plan (Kevin 2026-12-06) and the trial renews on it at day 14, unless the user changes it with `POST /subscription/trial-choice`. Stripe checkout bills the picked plan's price with a 14-day trial (entitlement is Standard through `trial_tier`) and the webhook stores `plan_choice` with source `checkout`. Apple and Play trial offers exist only on the Standard products, so the client sends `renewal_plan {tier, billing_period}` with the purchase verification (`/billing/apple/verify`, `/billing/play/purchase`); the server records it and returns `renewal.store_action` (crossgrade or deferred replacement at renewal, `none` when it is Standard).
- A trial document carries `trial_tier: "standard"`, so it is entitled as Standard even if billed on another tier. A trial already running before B65 has no marker and keeps its tier.
- Never twice: `services/trial_plan.trial_block_reason` refuses the same user, the same person (Gmail spelling or a linked identity alias) and another Sorted account on the same store subscription (B64 already refuses the second Apple account). A store trial the store grants anyway to someone who has had one is entitled but flagged (`trial_repeat`, `ops_note`).
- Day 12: `task_trial_reminder` (hourly, `sync_worker.py`) sends push and email (the transactional provider, Resend or Postmark) with real usage and the three prices. Idempotent through the atomic `trial_reminder_sent_at` claim; a failed push clears it. The in-app card is derived (`trial.reminder_due`), never stored, nothing runs at page load. The Stripe `trial_will_end` webhook sends nothing now.
- Day 14: renews on the stored renewal plan (Standard when nothing else was picked). Lite or Plus apply at renewal. Statements is cancel at period end.
- Downgrades happen at the next renewal. Stripe: price swap during a trial, a subscription schedule for a paying subscriber (`billing.apply_stripe_plan_choice`). Apple: the store's DOWNGRADE renewal-preference is recorded as `plan_choice` and the DID_RENEW with the new product applies it. Google: deferred replacement, applied by the renewal's new purchase token.
- Known store limit: Apple applies an upgrade (Plus) at once and bills it, so the server follows the paid product rather than under-serve. Confirm in sandbox whether a Plus upgrade during a free trial is acceptable; if Kevin wants it strictly at renewal that needs a client-side change.

## No Plus trial on iPhone (Kevin 2026-12-06)

On the App Store a trial can be picked with Lite or Standard only. Plus has no trial on iPhone: it is a paid upgrade charged immediately, which ends the trial now. Web (Stripe) and Android (Play) keep Plus pickable in the trial. Server behaviour: `/billing/apple/verify` refuses `renewal_plan.tier = plus` with 400 `APPLE_PLUS_NO_TRIAL` before verifying anything; `POST /subscription/trial-choice` refuses plus on an Apple trial with the same code; both carry `store_action {action: "upgrade", product_id, effective_at: "now", ends_trial: true}`. `trial.choices` omits Plus for an Apple trial and `trial.apple_plus_upgrade` carries that action instead. Any Apple Plus `store_action` says `effective_at: "now"`. The client should check before the purchase sheet, since a refusal after Apple has taken the trial leaves the trial on Standard.

## Lite cap

Lite is 5 accounts for everyone (there are no paying subscribers to grandfather, Kevin 2026-12-06). `check_connection_limit` refuses new connections at the plan's own limit; accounts above a cap follow the existing general over-cap behaviour (shown paused).

## Data contract for B66

- `GET /subscription` gains `trial` `{active, eligible, tier, days_left, ends_at, renewal_plan{tier, billing_period, price_gbp, source}, choice, reminder_due, reminder_sent_at, provider, usage{penny_used, penny_limit, accounts}, choices[{tier, billing_period, price_gbp, default, effective_at, ...}]}`, plus `billed_tier` and `plan_choice`.
- `POST /subscription/trial-choice {tier, billing_period}` records the choice. Stripe is changed server-side; for Apple and Google the response carries `store_action` (`crossgrade`, `deferred_replacement` or `cancel_in_store`, with `product_id`) for the client to perform.
- Limit hits carry `upgrade_prompt` `{kind, current_tier, suggested_tier, billing_period, price_gbp, suggested_limit, blocking: false, dismissible: true}`: on 402 `CONNECTION_LIMIT_REACHED`, 402 `PENNY_LIMIT_REACHED` and the connector error.

## Kevin's store console steps (not done by this item)

1. App Store Connect: keep one subscription group. Put the free-trial introductory offer (14 days) on the two Standard products only (`sorted.standard.monthly`, `sorted.standard.annual`); remove it from the Lite and Plus products. Group ranking Plus above Standard above Lite (Lite is a downgrade, applied at renewal).
2. Play Console: keep the `free-trial` offer (`PLAY_TRIAL_OFFER_ID`) on the Standard base plans only; remove it from the Lite and Plus base plans. Users switching plan use deferred replacement (client B66).
3. Stripe: nothing to change; checkout applies the 14-day trial to whichever price is picked, entitlement is Standard through `trial_tier`, and the Stripe prices stay as they are.
4. The app still shows "Up to 10 connected accounts" on Lite in `PlanPicker.tsx` and the marketing kit until B66 and B67 land.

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

- Every trial is 14 days on Standard, whichever paid plan the user later picks. Stripe checkout with `trial=true` always uses the Standard price. Apple and Play trial offers exist only on the Standard products.
- A trial document carries `trial_tier: "standard"`, so it is entitled as Standard even if billed on another tier. A trial already running before B65 has no marker and keeps its tier.
- Never twice: `services/trial_plan.trial_block_reason` refuses the same user, the same person (Gmail spelling or a linked identity alias) and another Sorted account on the same store subscription (B64 already refuses the second Apple account). A store trial the store grants anyway to someone who has had one is entitled but flagged (`trial_repeat`, `ops_note`).
- Day 12: `task_trial_reminder` (hourly, `sync_worker.py`) sends push and email (the transactional provider, Resend or Postmark) with real usage and the three prices. Idempotent through the atomic `trial_reminder_sent_at` claim; a failed push clears it. The in-app card is derived (`trial.reminder_due`), never stored, nothing runs at page load. The Stripe `trial_will_end` webhook sends nothing now.
- Day 14, nothing chosen: renews on Standard. Lite or Plus apply at renewal. Statements is cancel at period end.
- Downgrades happen at the next renewal. Stripe: price swap during a trial, a subscription schedule for a paying subscriber (`billing.apply_stripe_plan_choice`). Apple: the store's DOWNGRADE renewal-preference is recorded as `plan_choice` and the DID_RENEW with the new product applies it. Google: deferred replacement, applied by the renewal's new purchase token.
- Known store limit: Apple applies an upgrade (Plus) at once and bills it, so the server follows the paid product rather than under-serve. Confirm in sandbox whether a Plus upgrade during a free trial is acceptable; if Kevin wants it strictly at renewal that needs a client-side change.

## Existing Lite subscribers above 5 accounts

Connected accounts keep working. `check_connection_limit` refuses new connections at the plan's own limit (5), so leaving and returning never restores 10, and answers `over_limit: true`, `connected: N`. `task_lite_over_limit_notice` tells them once by push (`lite_over_limit_notice_at`).

## Data contract for B66

- `GET /subscription` gains `trial` `{active, eligible, tier, days_left, ends_at, choice, reminder_due, reminder_sent_at, provider, usage{penny_used, penny_limit, accounts}, choices[{tier, billing_period, price_gbp, default, effective_at, ...}]}`, plus `billed_tier` and `plan_choice`.
- `POST /subscription/trial-choice {tier, billing_period}` records the choice. Stripe is changed server-side; for Apple and Google the response carries `store_action` (`crossgrade`, `deferred_replacement` or `cancel_in_store`, with `product_id`) for the client to perform.
- Limit hits carry `upgrade_prompt` `{kind, current_tier, suggested_tier, billing_period, price_gbp, suggested_limit, blocking: false, dismissible: true}`: on 402 `CONNECTION_LIMIT_REACHED`, 402 `PENNY_LIMIT_REACHED` and the connector error.

## Kevin's store console steps (not done by this item)

1. App Store Connect: keep one subscription group. Put the free-trial introductory offer (14 days) on the three Standard products only (`sorted.standard.monthly`, `sorted.standard.annual`); remove it from the Lite and Plus products. Group ranking Plus above Standard above Lite (Lite is a downgrade, applied at renewal).
2. Play Console: keep the `free-trial` offer (`PLAY_TRIAL_OFFER_ID`) on the Standard base plans only; remove it from the Lite and Plus base plans. Users switching plan use deferred replacement (client B66).
3. Stripe: nothing to change; checkout applies the trial to the Standard price only.
4. The app still shows "Up to 10 connected accounts" on Lite in `PlanPicker.tsx` and the marketing kit until B66 and B67 land.

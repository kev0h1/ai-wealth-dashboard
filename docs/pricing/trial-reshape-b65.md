# Trial and plan reshape, backend (B65, Kevin 2026-12-06)

Prices are unchanged: Lite 5.99, Standard 9.99, Plus 12.99 a month, yearly 59.99, 99.99, 129.99. Monthly and yearly only (B62); an existing six-month subscriber is untouched.

## Plan table (`app/core/subscription.py`, `TIER_LIMITS`)

| Plan | Accounts | Penny a month | Connector calls | Trial |
|---|---|---|---|---|
| Statements | none (no bank) | 10 | 0 | never |
| Lite | 5 (was 10) | 40 | 0 (was 5000) | 14 days via Standard (pick Lite) |
| Standard | 25 | 150 | 5000 | 14 days |
| Plus | unlimited | 300 | 5000 | 14 days, Plus trial |

Connector gate: `routers/mcp.py` `check_mcp_allowance`, on `tools/call` only, so OAuth and `initialize` are unaffected. Lite and Statements get JSON-RPC error `-32002` "The connector is included in Standard and Plus", with `upgrade_prompt` in `data`.

## Trial rules

- Every trial is 14 days (Standard for a Lite or Standard pick, Plus for a Plus pick, see below). The plan picked at checkout (Lite, Standard or Plus) is stored as the renewal plan (Kevin 2026-12-06) and the trial renews on it at day 14, unless the user changes it with `POST /subscription/trial-choice`. Stripe checkout bills the picked plan's price with a 14-day trial (entitlement is the trial tier, Plus for a Plus pick) and the webhook stores `plan_choice` with source `checkout`. A Lite or Standard pick buys the Standard trial product and a Plus pick buys the Plus trial product; the client sends `renewal_plan {tier, billing_period}` with the purchase verification (`/billing/apple/verify`, `/billing/play/purchase`); the server records it and returns `renewal.store_action` (crossgrade or deferred replacement at renewal, `none` when the picked plan is the one bought).
- A trial document carries `trial_tier` (`standard` or `plus`), so it is entitled as that tier even if billed on another. A trial already running before B65 has no marker and keeps its tier.
- Never twice: `services/trial_plan.trial_block_reason` refuses the same user, the same person (Gmail spelling or a linked identity alias) and another Sorted account on the same store subscription (B64 already refuses the second Apple account). A store trial the store grants anyway to someone who has had one is entitled but flagged (`trial_repeat`, `ops_note`).
- Day 12: `task_trial_reminder` (hourly, `sync_worker.py`) sends push and email (the transactional provider, Resend or Postmark) with real usage and the three prices. Idempotent through the atomic `trial_reminder_sent_at` claim; a failed push clears it. The in-app card is derived (`trial.reminder_due`), never stored, nothing runs at page load. The Stripe `trial_will_end` webhook sends nothing now.
- Day 14: renews on the stored renewal plan (Standard when nothing else was picked). Lite or Plus apply at renewal. Statements is cancel at period end.
- Downgrades happen at the next renewal. Stripe: price swap during a trial, a subscription schedule for a paying subscriber (`billing.apply_stripe_plan_choice`). Apple: the store's DOWNGRADE renewal-preference is recorded as `plan_choice` and the DID_RENEW with the new product applies it. Google: deferred replacement, applied by the renewal's new purchase token.
- Known store limit: Apple applies an upgrade at once and bills it, so the server follows the paid product rather than under-serve. Confirm in sandbox whether a Plus upgrade during a free trial is acceptable; if Kevin wants it strictly at renewal that needs a client-side change.

## Which plan the trial is on (Kevin 2026-12-07, supersedes the iPhone Plus refusal)

A Lite or Standard pick is a 14-day Standard trial, then renewal on the pick. A Plus pick is a 14-day Plus trial (Plus entitlement and 300 Penny messages), then renewal on Plus. This is the same on web (Stripe checkout on the Plus price with `trial_period_days=14`), iPhone and Android, where the Plus trial is bought directly on the Plus product, so it needs no crossgrade and no immediate upgrade. `trial_tier` is fixed when the trial starts (`plus` for a Plus pick, otherwise `standard`) and later events never rewrite it, so a mid-trial change of renewal plan leaves today's entitlement alone. One trial per person across every plan and platform is unchanged.

Changing plan mid-trial: a Plus trial changed down to Lite or Standard, and a Standard trial changed on Stripe or Play, take effect at renewal (Stripe price swap, Apple crossgrade, Play deferred replacement). One App Store case cannot be deferred: Apple applies a move UP in the group (a Standard trial to Plus) at once, charges it and ends the trial. We do not refuse it. `POST /subscription/trial-choice` returns `store_action {action: "upgrade", product_id, effective_at: "now", ends_trial: true}`, records nothing (Apple's notification moves the plan), and `trial.choices` marks that Plus entry `effective_at: "now", ends_trial: true` so B66 can say so before the purchase sheet. The cleaner route is for the app to offer Plus as the trial pick at checkout.

## Lite cap

Lite is 5 accounts for everyone (there are no paying subscribers to grandfather, Kevin 2026-12-06). `check_connection_limit` refuses new connections at the plan's own limit; accounts above a cap follow the existing general over-cap behaviour (shown paused).

## Data contract for B66

- `GET /subscription` gains `trial` `{active, eligible, tier, days_left, ends_at, renewal_plan{tier, billing_period, price_gbp, source}, choice, reminder_due, reminder_sent_at, provider, usage{penny_used, penny_limit, accounts}, choices[{tier, billing_period, price_gbp, default, effective_at, ...}]}`, plus `billed_tier` and `plan_choice`.
- `POST /subscription/trial-choice {tier, billing_period}` records the choice. Stripe is changed server-side; for Apple and Google the response carries `store_action` (`crossgrade`, `deferred_replacement` or `cancel_in_store`, with `product_id`) for the client to perform.
- Limit hits carry `upgrade_prompt` `{kind, current_tier, suggested_tier, billing_period, price_gbp, suggested_limit, blocking: false, dismissible: true}`: on 402 `CONNECTION_LIMIT_REACHED`, 402 `PENNY_LIMIT_REACHED` and the connector error.

## Kevin's store console steps (not done by this item)

1. App Store Connect: keep one subscription group. Put the 14-day free-trial introductory offer on the Standard and Plus products (`sorted.standard.monthly`, `sorted.standard.annual`, `sorted.plus.monthly`, `sorted.plus.annual`); none on Lite, which is never a trial product (a Lite pick starts a Standard trial). Group ranking Plus above Standard above Lite (Lite is a downgrade, applied at renewal).
2. Play Console: keep the `free-trial` offer (`PLAY_TRIAL_OFFER_ID`) on the Standard and Plus base plans, not Lite. Users switching plan use deferred replacement (client B66).
3. Stripe: nothing to change; checkout applies the 14-day trial to whichever price is picked, entitlement is the trial tier (`trial_tier`), and the Stripe prices stay as they are.
4. The app still shows "Up to 10 connected accounts" on Lite in `PlanPicker.tsx` and the marketing kit until B66 and B67 land.

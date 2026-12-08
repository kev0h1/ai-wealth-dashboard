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

- Every trial is 14 days (Standard for a Lite or Standard pick, Plus for a Plus pick, see below). The plan picked at checkout (Lite, Standard or Plus) is stored as the renewal plan (Kevin 2026-12-06) and the trial renews on it at day 14, unless the user changes it with `POST /subscription/trial-choice`. Stripe checkout bills the picked plan's price with a 14-day trial (entitlement is the trial tier, Plus for a Plus pick) and the webhook stores `plan_choice` with source `checkout`. In the apps (B69, Kevin 2026-12-08) the trial is bought on the PICKED product: Lite, Standard and Plus each carry their own 14-day free-trial offer, so the renewal plan is simply the product bought and no store switch is needed. `renewal_plan` in `/billing/apple/verify` and `/billing/play/purchase` is no longer used: if an older client sends one it is ignored (and logged when it differs from the product), never persisted.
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
- `POST /subscription/trial-choice {tier, billing_period}`: on Stripe the server records the choice (it swaps the price itself). For Apple and Google nothing is recorded (B69): the response carries `store_action` (`crossgrade`, `upgrade`, `manage_subscription` or `cancel_in_store`, with `product_id`) and `pending_store_confirmation`, and the plan moves only when the store confirms it.
- Limit hits carry `upgrade_prompt` `{kind, current_tier, suggested_tier, billing_period, price_gbp, suggested_limit, blocking: false, dismissible: true}`: on 402 `CONNECTION_LIMIT_REACHED`, 402 `PENNY_LIMIT_REACHED` and the connector error.

## B69: store trials on every product (Kevin 2026-12-08)

- `trial_tier` comes from the PRODUCT bought: Lite gives `standard`, Standard gives `standard`, Plus gives `plus`. Renewal is that product.
- A store plan change is never recorded from the client. `POST /subscription/trial-choice` on an App Store or Play trial writes no `plan_choice`; it returns `store_action` (Apple `crossgrade` at renewal, or `upgrade` now for a move up, which ends the trial; Play `manage_subscription` with the target `product_id`, since the native plugin has no replacement mode) and `pending_store_confirmation: true`. The only write is a request marker (`store_change_requested`) that grants nothing and changes no plan.
- The plan moves only on the store's own word: Apple's renewal info (`autoRenewProductId` on DID_CHANGE_RENEWAL_PREF), Play's `deferredItemReplacement` on the purchase, or the replacement purchase itself (`linkedPurchaseToken`) at renewal. Any of these settles the marker, and an unconfirmed request stops showing as pending after 3 days.
- `GET /subscription` `trial.renewal_plan` is the CONFIRMED renewal plan (`source`: `purchase` for the product bought, `store` once confirmed, `checkout`/`choice` on Stripe). `trial.pending_store_confirmation` is `{tier, billing_period, requested_at}` while a requested change is unconfirmed, else null. The day-12 reminder uses the confirmed renewal plan.
- Stripe is unchanged: the server swaps the price itself, so the choice is confirmed and recorded at once.
- One trial per person across Lite, Standard, Plus and platforms is unchanged (`trial_block_reason`, including the B64 shared store account check). A store trial granted anyway is entitled but flagged `trial_repeat`.

## Kevin's store console steps (not done by this item)

1. App Store Connect: keep one subscription group. Add a 14-day free-trial introductory offer (new customers, free) to ALL six products: `sorted.lite.monthly`, `sorted.lite.annual`, `sorted.standard.monthly`, `sorted.standard.annual`, `sorted.plus.monthly`, `sorted.plus.annual`. Group ranking Plus above Standard above Lite. Apple allows one introductory offer per subscription group per Apple ID, which matches one trial per person.
2. Play Console: on every base plan (Lite, Standard, Plus, monthly and annual) add the free-trial offer with id `free-trial` (`PLAY_TRIAL_OFFER_ID`), 14 days, new customers only (eligibility: never had a subscription from this app). Play limits a user to one trial per subscription, so a person could still redeem one on a different product; Sorted flags that as `trial_repeat` for ops.
3. Eligibility note: both stores enforce their own once-per-account rule. Sorted additionally refuses a second trial per person across products, platforms and linked accounts (server side, `trial_block_reason`) and flags any store trial the store grants anyway.
4. Stripe: nothing to change; checkout applies the 14-day trial to whichever price is picked, entitlement is the trial tier (`trial_tier`), and the Stripe prices stay as they are.
5. The app still shows "Up to 10 connected accounts" on Lite in `PlanPicker.tsx` and the marketing kit until B66 and B67 land.

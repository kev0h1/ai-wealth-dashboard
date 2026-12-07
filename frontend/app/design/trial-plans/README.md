# B66 approval preview

This temporary, fictional preview demonstrates B66's returned renewal and
iOS rules. It is not production billing and remains approval-gated. It is
removed when the approved work is folded in, under H113.

Open `/design/trial-plans`. Preview controls expose the five screens, Web,
iOS and Android, both themes, usage failures, a failed save and an account
count above Lite's cap. No API, checkout, native store SDK or notification
operation runs from this preview.

`plan=lite|standard|plus|statements` is the editable draft selection.
`renewal=lite|standard|plus|statements` is the current saved renewal, and
`renewal_source=choice` marks a confirmed Web preview choice. Otherwise an
explicit `renewal` is a checkout pick; omitting it gives the Standard default.
`period=monthly|annual`, `platform=web|ios|android`,
`state=paywall|returning|trial|choice|limit` and `mode=light|dark` select the
remaining fixture state. For example:

```text
/design/trial-plans?state=choice&renewal=lite&plan=standard&period=annual
```

On an active trial screen, an omitted `plan` defaults to `renewal`. Editing
`plan` never changes the saved renewal or the no-action price. A Web choice
only updates the local preview after the confirmation sheet. Store
continuations remain unconfirmed and state plainly that no change or purchase
has been confirmed.

All eligible paid picks give a 14-day Standard entitlement. The selected plan
picked at checkout renews after the trial unless changed later. Statements is free
and has no trial. Web and Android can select Lite, Standard or Plus for the
trial renewal. iOS trial choices only offer Lite and Standard: stale iOS
`renewal=plus` values render as Standard. A stale `plan=plus` renders the
valid saved renewal instead. Neither shows a Plus trial-choice radio.

Plus on iPhone is a separate paid upgrade, exposed by `data-apple-upgrade` on
an active iOS trial. It starts Plus and charges now only after App Store
confirmation, ends the Standard trial then, and does not alter the separate
saved renewal while unconfirmed. An initial iOS Plus paywall is also paid now,
with no trial CTA. Web and Android Plus retain the Standard trial offer.

The fictional B65 final contract uses `trial.renewal_plan` with `tier`,
`billing_period`, `price_gbp` and `source`. `trial.choices` excludes Plus on
Apple. `trial.apple_plus_upgrade` is null except on Apple, where it contains
`provider: apple`, `action: upgrade`, `tier: plus`, `billing_period`,
`product_id`, `price_gbp`, `effective_at: now` and `ends_trial: true`.
Trial dates are preserved while moving between the trial and choice screens.
Annual savings use integer pence: Lite £11.89, Standard £19.89 and Plus
£25.89 compared with 12 monthly payments. Penny allowances remain monthly on
yearly plans. Usage failures stay unknown rather than displaying zero.

When folding in, use live subscription/store data, including actual
eligibility, prices, trial expiry, current renewal and confirmed store
results. Do not copy fixture prices or dates into production. Verify that
`usage.accounts` counts the connected accounts named by the copy. Keep
existing native account-ownership, restore and purchase guards, and the
Monthly/Yearly-only offer restriction. The preview does not exercise a native
SDK. Production billing remains approval-gated.

B65 checkout mapping matters at fold-in: Stripe receives the selected target
with `trial=true`. Store trials buy the Standard trial product and include
the selected `renewal_plan` in Apple verification or the Play purchase body;
perform the returned renewal store action and show the actual confirmed plan.
Check the Apple Plus restriction before opening a purchase sheet. Plus must
never be sent as an Apple trial renewal: `APPLE_PLUS_NO_TRIAL` is a refusal,
and its separate upgrade action starts and charges now, ending the trial.
Trial offers belong only to Standard store products. A cancelled or failed
renewal store action must leave the displayed renewal based on confirmed
subscription data, rather than claiming the original draft succeeded.

Manual browser acceptance check, from `frontend` with an isolated server:

```sh
B66_ORIGIN=http://127.0.0.1:3046 B66_QA_OUTPUT=../.b66-review/round2 \
  node app/design/trial-plans/verify.browser.mjs
```

The shared Chrome harness blocks API and external requests, uses true phone
viewports and waits for hydration. It checks supported trial picks, monthly
and yearly prices, saved-renewal versus draft separation, Web confirmation
persistence, iOS stale-Plus normalisation, the separate paid Apple upgrade,
unconfirmed store continuations and Statements cancellation. It retains
keyboard, sheet/Escape/focus, usage retry, account-cap, error and limit
checks. It captures a focused light/dark 390px/1440px set plus true 320px
paid-Plus, sheet and Statements paths, and measures overflow, 44px targets
and balanced divider clearances. Evidence is untracked under `B66_QA_OUTPUT`
(default `../.b66-review/round1`) and applies only to this preview.

Copy checks were informed by [Apple's subscription information rules](https://developer.apple.com/app-store/review/guidelines/#subscriptions),
[Apple's cancellation guidance](https://support.apple.com/en-gb/118428)
and [Google Play's subscription policy](https://support.google.com/googleplay/android-developer/answer/9900533?hl=en),
checked on 6 December 2026. This is a product approval preview, with store
sandbox validation still required when the live purchase flow is built.

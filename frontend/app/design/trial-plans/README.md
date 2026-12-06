# B66 approval preview

One proposal in the existing focused picker style, as Kevin requested on
6 December 2026. Production components and billing remain unchanged until
approval. This directory is temporary and is removed when the approved
proposal is folded in, under H113.

Open `/design/trial-plans`. Expand Preview controls for the five screens,
Web/iOS/Android, both themes, unavailable usage, a failed save and an account
count above Lite's cap. The selected plan and billing period also have URL
parameters, for example `?state=paywall&plan=standard&period=annual&mode=dark`.
All figures, dates and results are fictional. No API, checkout, store or
notification operation runs from this preview.

The trial fixture follows B65's proposed `trial` block, including
`usage`, `choices`, `reminder_due`, `days_left` and `ends_at`. New paid
trials are always Standard. Monthly copy preserves Kevin's requested
wording; Yearly copy uses the actual yearly total and renewal frequency.
Annual savings use integer pence: Lite £11.89, Standard £19.89 and
Plus £25.89 compared with 12 monthly payments. Penny allowances remain
monthly on yearly plans. Statements has no trial or paid subscription.

Day-12 choices require a separate review and explicit confirmation. Web
confirmation changes only local preview state. Store actions remain pending:
the preview never reports a change as confirmed by Apple or Google. Apple's
Plus upgrade may take effect and charge immediately, so that exception is
visible before confirmation. The account-limit prompt can be dismissed.
Usage failures stay unknown rather than displaying zero.

When folding in, use B65's final contract and live subscription/store data,
including actual eligibility, prices, trial expiry, current renewal and store
confirmation. Do not copy fixture prices or dates into production. Verify
that `usage.accounts` counts the connected accounts named by the copy.
Keep existing native account-ownership, restore and purchase guards, and
the Monthly/Yearly-only offer restriction. Store trial offers must exist
only on the Standard products. The preview does not exercise a native SDK.

Manual browser acceptance check, from `frontend` with an isolated server:

```sh
B66_ORIGIN=http://127.0.0.1:3046 node app/design/trial-plans/verify.browser.mjs
```

The shared Chrome harness blocks external and API requests, uses a real
viewport override for phone widths and waits for client hydration. It
checks price arithmetic, radio keyboard behaviour, shared sheet dismissal
and focus, explicit cancellation, retry, store-pending feedback and prompt
dismissal. Screenshot evidence and measured divider clearances stay in the
worktree's untracked `.b66-review` directory. They evidence this preview only.

Copy checks were informed by [Apple's subscription information rules](https://developer.apple.com/app-store/review/guidelines/#subscriptions),
[Apple's cancellation guidance](https://support.apple.com/en-gb/118428)
and [Google Play's subscription policy](https://support.google.com/googleplay/android-developer/answer/9900533?hl=en),
checked on 6 December 2026. This is a product approval preview, with store
sandbox validation still required when the live purchase flow is built.

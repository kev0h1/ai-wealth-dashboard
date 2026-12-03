// B63: current purchase choices stay separate from legacy subscriptions.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createElement as h } from "react";
import { renderToStaticMarkup as render } from "react-dom/server";
import PlanPicker from "../components/PlanPicker.tsx";
import YourPlanCard from "../components/YourPlanCard.tsx";
import { offeredSubscriptionProductIds } from "../lib/subscriptionOffers.ts";
import { executeRestore, executeSync, purchaseSubscription } from "../lib/storekit.ts";
import { purchasePlaySubscription } from "../lib/playBilling.ts";
import { api } from "../lib/api.ts";
import { planFixture } from "./fixtures/g296-settings.ts";

const tiers = ["lite", "standard", "plus"];
const oldPeriods = (info, tier) => [
  ["six_months", 6], ["monthly", 1], ["annual", 12], ["three_months", 3],
].map(([id, months]) => ({ id, label: id, months, total: info.billing_prices_gbp[tier][id], saving_gbp: 0, per_month_gbp: info.billing_prices_gbp[tier][id] / months }));
const infoFor = (tier, period = "six_months") => {
  const info = { ...planFixture("paid", "web"), tier, billing_period: period, has_paid_subscription: false };
  return { ...info, billing_periods: Object.fromEntries(tiers.map(t => [t, oldPeriods(info, t)])) };
};
const picker = (info, channelOverride = "stripe_web") => render(h(PlanPicker, { info, channelOverride, context: "settings", previewOnly: true }));
const periodButtons = html => html.match(/<div role="radiogroup" aria-label="Billing period"[\s\S]*?<\/div>/)?.[0] ?? "";

for (const tier of tiers) for (const channel of ["stripe_web", "storekit", "play"]) {
  for (const legacy of ["six_months", "three_months"]) {
    const info = infoFor(tier, legacy);
    for (const payload of [info, { ...info, billing_periods: undefined }]) {
      const html = picker(payload, channel);
      const controls = periodButtons(html);
      assert.equal((controls.match(/role="radio"/g) ?? []).length, 2, `${channel}/${tier}: exactly two billing choices`);
      assert.match(controls, />Monthly<\/button>/);
      assert.match(controls, />Yearly<\/button>/);
      assert.doesNotMatch(html, /6 months|3 months|six_months|three_months/, "legacy periods cannot leak into a new offer");
      assert.match(controls, /aria-checked="true"[^>]*>Monthly<\/button>/, "a legacy saved period starts on Monthly");
    }
  }
  const annual = picker(infoFor(tier, "annual"), channel);
  assert.match(periodButtons(annual), /aria-checked="true"[^>]*>Yearly<\/button>/, "an offered saved period stays selected");
  if (channel === "stripe_web") {
    assert.ok(annual.includes(`£${infoFor(tier).billing_prices_gbp[tier].annual.toFixed(2)}`));
    assert.match(annual, /every year/);
  }
  const retiredOnly = infoFor(tier);
  retiredOnly.billing_periods[tier] = retiredOnly.billing_periods[tier].filter(p => p.id === "six_months");
  const unavailable = picker(retiredOnly, channel);
  assert.equal(periodButtons(unavailable), "", "a retired-only API offer is not replaced with invented purchase options");
  assert.match(unavailable, /<button[^>]*disabled=""[^>]*>(?:Price unavailable|Loading plans…)<\/button>/, "no new purchase can start without an offered period");
}

for (const platform of ["web", "ios", "android"]) {
  for (const state of ["paid", "trial", "cancelled", "past-due"]) {
    const info = { ...planFixture(state, platform), billing_period: "six_months" };
    const html = render(h(YourPlanCard, { info }));
    if (state === "paid" || state === "trial") {
      assert.match(html, /£69\.99/);
      assert.match(html, /every 6 months/, "Your plan keeps the actual legacy renewal period");
      assert.doesNotMatch(html, /£12\.99|a month/, "a legacy subscription is not relabelled as monthly");
      const managedPicker = picker(info, platform === "ios" ? "storekit" : platform === "android" ? "play" : "stripe_web");
      const currentOffer = managedPicker.split('aria-label="Selected plan and offer"')[1].split("data-plan-comparison")[0];
      assert.match(currentOffer, /£69\.99/);
      assert.match(currentOffer, /every 6 months/, "opening Your plan keeps the managed legacy price and renewal truthful");
      assert.doesNotMatch(currentOffer, /every month|equivalent per month|price for comparison|Comparison price/);
    } else if (state === "cancelled") {
      assert.match(html, /Renewal is cancelled/);
      assert.doesNotMatch(html, /Renews |then £/);
    } else assert.match(html, /Payment is being retried/);
  }
}

// Store ids are opaque server data. Only current subscription keys are
// requested; restoring a legacy purchase does not consult this offer list.
const products = Object.fromEntries(tiers.flatMap(tier => [
  [tier, `server-id:${tier}:month`], [`${tier}_annual`, `server-id:${tier}:year`],
  [`${tier}_six_months`, `server-id:${tier}:legacy`], [`${tier}_three_months`, `server-id:${tier}:retired`],
]));
products.penny_small = "server-id:penny:small";
assert.deepEqual(offeredSubscriptionProductIds(products), tiers.flatMap(t => [`server-id:${t}:month`, `server-id:${t}:year`]));
assert.deepEqual(offeredSubscriptionProductIds(), []);
const apple = { enabled: true, app_account_token: "test-account", products, purchase_allowed: true, blocked_reason: null };
const play = { enabled: true, account_id: "test-account", products };
for (const tier of tiers) for (const suffix of ["six_months", "three_months"]) {
  const key = `${tier}_${suffix}`;
  for (const outcome of [await purchaseSubscription(key, apple), await purchasePlaySubscription(key, play, {})]) {
    assert.equal(outcome.ok, false);
    assert.match(outcome.message, /This plan cannot be bought in the app yet/, "retired purchases stop before the native plugin is called");
  }
}

const calls = [];
const transaction = { productIdentifier: products.lite_six_months, transactionId: "legacy-tx", jwsRepresentation: "signed-legacy", appAccountToken: "test-account" };
const sk = { subs: "subs", plugin: {
  restorePurchases: async () => {}, getPurchases: async () => ({ purchases: [transaction] }),
  getUnfinishedTransactions: async () => ({ transactions: [transaction] }),
  finishTransaction: async ({ transactionId }) => calls.push(transactionId),
} };
const verifyApple = api.verifyAppleTransaction;
api.verifyAppleTransaction = async jws => { calls.push(jws); return { ok: true, handled: true }; };
try {
  const offeredOnlyConfig = { ...apple, products: { lite: products.lite, lite_annual: products.lite_annual } };
  assert.deepEqual(await executeRestore(sk, offeredOnlyConfig), { restored: 1, failed: 0 });
  assert.equal(await executeSync(sk, offeredOnlyConfig), 1);
  assert.deepEqual(calls, ["signed-legacy", "legacy-tx", "signed-legacy", "legacy-tx"], "legacy restore and queued verification still reach the server");
} finally { api.verifyAppleTransaction = verifyApple; }

const onboarding = readFileSync(new URL("../components/Onboarding.tsx", import.meta.url), "utf8");
assert.match(onboarding, /Paid plans can renew monthly or yearly\./);
assert.doesNotMatch(onboarding, /every 6 months/);
console.log("B63: monthly/yearly offers, stale payloads, native purchase guards and legacy plan/restore compatibility passed");

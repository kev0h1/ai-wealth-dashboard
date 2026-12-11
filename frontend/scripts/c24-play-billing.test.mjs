// C24: Google Play Billing guard rails (docs/pricing/store-billing-c13.md
// section 9, B31, B40). Plain Node, no framework, same shape as
// scripts/c21-iap.test.mjs.
//
// What it proves:
//  1. Channel resolution: an Android build whose binary really contains the
//     plugin gets "play" (replacing "Paid plans are not available in this
//     app"); Android without it, any other native build and any uncertain
//     platform gets nothing; Stripe is reachable from the web channel only.
//  2. In the source, no Stripe checkout or portal call is reachable from the
//     Play path, a Google-sourced plan never opens the Stripe portal, and the
//     picker's Stripe branch sits behind the "stripe_web" channel.
//  3. Product ids come from the server's config response, never the client;
//     prices and the free-trial text come from the store's own offer data, and
//     "14 days free" is never written in the Play path.
//  4. The client never grants entitlement: it only posts the purchase token to
//     the server, purchases are made with auto-acknowledge off, and nothing is
//     consumed or acknowledged client-side.
//  5. Plugin hygiene: the Capacitor plugin proxy is never returned from an
//     async function, and the plugin is checked against PluginHeaders.
//  6. The B31 server backstop on the Stripe routes is still in place and
//     covers android.
//
// Run: npm run -s check:c24-play-billing

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { resolvePurchaseChannel } from "../lib/purchaseChannel.ts";
import { purchaseChannel, usePurchaseChannel, canPurchaseInApp } from "../lib/nativeAuth.ts";
import { describeFreeTrial, periodText, hasPlayPlugin, toProductViews, isCancellation, isAlreadyOwned, PURCHASE_FAILED_MESSAGE, PURCHASE_RECORDED_MESSAGE, checkPlayAccountHeldElsewhere, purchasePlaySubscription, PLAY_OTHER_ACCOUNT_MESSAGE, PLAY_CHECK_FAILED_MESSAGE } from "../lib/playBilling.ts";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "..");
const read = (rel) => fs.readFileSync(path.resolve(root, rel), "utf8");

let failures = 0;
function check(label, cond) {
  if (!cond) {
    failures += 1;
    console.error(`FAIL: ${label}`);
  } else {
    console.log(`PASS: ${label}`);
  }
}

// ── 1. Channel resolution ────────────────────────────────────────────────────
const ch = (native, platform, { play = false, storekit = false } = {}) =>
  resolvePurchaseChannel({ native, platform, storekitPluginPresent: storekit, playPluginPresent: play });
check("purchaseChannel on Android with the plugin is \"play\"", ch(true, "android", { play: true }) === "play");
check("Android WITHOUT the plugin resolves to none, never Stripe", ch(true, "android") === "none" && ch(true, "android", { play: false }) === "none");
check("the Play plugin flag alone never makes iOS or an unknown platform purchasable",
  ch(true, "ios", { play: true }) === "none" && ch(true, null, { play: true }) === "none" && ch(true, "weird", { play: true }) === "none");
check("iOS still resolves through StoreKit only", ch(true, "ios", { storekit: true }) === "storekit" && ch(true, "android", { storekit: true }) === "none");
check("web resolves to stripe_web whatever the plugin flags say", ch(false, null, { play: true }) === "stripe_web" && ch(false, "android", { play: true }) === "stripe_web");
check("Stripe is reachable from stripe_web only: no native input ever yields it",
  ["ios", "android", "web", null, "weird"].every((p) => [true, false].every((play) => [true, false].every((storekit) => ch(true, p, { play, storekit }) !== "stripe_web"))));
check("a build with no argument for the Play flag (older callers) never yields play", resolvePurchaseChannel({ native: true, platform: "android", storekitPluginPresent: true }) === "none");

check("plain Node (no Capacitor bridge) behaves as web", purchaseChannel() === "stripe_web" && canPurchaseInApp() === true);
check("the Play plugin is absent in plain Node", hasPlayPlugin() === false);
function Probe() {
  return React.createElement("span", null, usePurchaseChannel());
}
const ssr = renderToStaticMarkup(React.createElement(Probe));
check("usePurchaseChannel renders 'unknown' on an SSR pass, never a purchasable channel", ssr.includes(">unknown<") && !ssr.includes("stripe_web") && !ssr.includes("play<"));

// ── 3. Offer text follows the store ──────────────────────────────────────────
const phase = (units, unit, price = 0) => ({ price, subscriptionPeriod: { numberOfUnits: units, unitString: unit } });
check("a 14 day free phase the store reports is described as 14 days", describeFreeTrial({ introductoryPrice: phase(14, "day") })?.periodText === "14 days");
check("a 3 day phase is described as 3 days, not any fixed length", describeFreeTrial({ introductoryPrice: phase(3, "day") })?.periodText === "3 days");
check("a 1 week phase is singular", describeFreeTrial({ introductoryPrice: phase(1, "week") })?.periodText === "1 week");
check("no offer, no trial", describeFreeTrial({ introductoryPrice: null }) === null && describeFreeTrial({}) === null);
check("a paid introductory phase is not described as free", describeFreeTrial({ introductoryPrice: phase(1, "month", 1.99) }) === null);
check("a malformed period promises nothing", describeFreeTrial({ introductoryPrice: { price: 0, subscriptionPeriod: {} } }) === null && periodText({ numberOfUnits: 0, unitString: "day" }) === null && periodText(undefined) === null && periodText({ numberOfUnits: 2, unitString: "unknown" }) === null);
// The plugin's real Android shape (@capgo/native-purchases definitions.d.ts):
// for a subscription entry `identifier` is the BASE PLAN id and
// `planIdentifier` is the PRODUCT id; a one-time product has `identifier` =
// product id and no planIdentifier.
const sub = (productId, basePlan, price, intro, extra = {}) =>
  ({ identifier: basePlan, planIdentifier: productId, priceString: price, introductoryPrice: intro, ...extra });
const views = toProductViews([
  sub("sorted.lite.monthly", "monthly", "£5.99", null, { offerToken: "t1" }),
  sub("sorted.lite.monthly", "monthly", "£5.99", phase(14, "day"), { offerToken: "tok-trial" }),
  sub("sorted.lite.yearly", "yearly", "£49.99", null, { offerToken: "tok-y" }),
]);
check("a subscription entry is keyed by its product id (planIdentifier), not the base plan",
  Object.keys(views).sort().join(",") === "sorted.lite.monthly,sorted.lite.yearly" && !("monthly" in views) && !("yearly" in views));
check("a subscription view carries the base plan id (identifier) as planIdentifier", views["sorted.lite.monthly"].planIdentifier === "monthly" && views["sorted.lite.yearly"].planIdentifier === "yearly");
check("a subscription view's productId is the product id", views["sorted.lite.monthly"].productId === "sorted.lite.monthly");
check("the store's own price string is carried untouched", views["sorted.lite.monthly"].priceString === "£5.99" && views["sorted.lite.yearly"].priceString === "£49.99");
check("an entry carrying a free trial wins over the plain base plan, with its offer token", views["sorted.lite.monthly"].freeTrial?.periodText === "14 days" && views["sorted.lite.monthly"].offerToken === "tok-trial");
check("an entry with no trial promises none", views["sorted.lite.yearly"].freeTrial === null);
check("a plain subscription entry keeps its offer token",
  toProductViews([sub("sorted.lite.monthly", "monthly", "£5.99", null, { offerToken: "t1" })])["sorted.lite.monthly"].offerToken === "t1");
check("a trial entry listed first is not displaced by a later plain one",
  toProductViews([sub("a.p", "monthly", "£1", phase(7, "day"), { offerToken: "t" }), sub("a.p", "monthly", "£1", null, { offerToken: "p" })])["a.p"].offerToken === "t");
const oneTime = toProductViews([{ identifier: "sorted.penny.20", priceString: "£0.99" }]);
check("a one-time product is keyed by its identifier with no base plan", Object.keys(oneTime).join(",") === "sorted.penny.20" && oneTime["sorted.penny.20"].planIdentifier === null && oneTime["sorted.penny.20"].productId === "sorted.penny.20" && oneTime["sorted.penny.20"].priceString === "£0.99");
const shared = toProductViews([
  sub("sorted.lite.monthly", "monthly", "£5.99", null, { offerToken: "a" }),
  sub("sorted.plus.monthly", "monthly", "£12.99", null, { offerToken: "b" }),
]);
check("two products sharing the base plan id 'monthly' stay two separate views",
  Object.keys(shared).length === 2 && shared["sorted.lite.monthly"].priceString === "£5.99" && shared["sorted.plus.monthly"].priceString === "£12.99"
  && shared["sorted.lite.monthly"].planIdentifier === "monthly" && shared["sorted.plus.monthly"].planIdentifier === "monthly");

// C55: the @capgo/native-purchases 8.11.2 Android payload. A Play offer entry carries its own
// leading phase as introductoryPrice (price 0, numberOfUnits 14, unitString "day"); the base plan
// entry carries null. Offer tokens are per entry, and the trial offer is `two-weeks-free`.
const trialPhase = { identifier: "two-weeks-free", type: 0, price: 0, priceString: "£0.00", currencyCode: "GBP", currencySymbol: "£", paymentMode: 2, numberOfPeriods: 1, subscriptionPeriod: { numberOfUnits: 14, unit: 0, unitString: "day" } };
const payload = [
  { identifier: "monthly", planIdentifier: "sorted.lite.monthly", priceString: "£5.99", price: 5.99, currencyCode: "GBP", offerId: null, offerToken: "tok-base", introductoryPrice: null, discounts: [] },
  { identifier: "monthly", planIdentifier: "sorted.lite.monthly", priceString: "£5.99", price: 5.99, currencyCode: "GBP", offerId: "two-weeks-free", offerToken: "tok-two-weeks-free", introductoryPrice: trialPhase, discounts: [] },
];
const v8 = toProductViews(payload)["sorted.lite.monthly"];
check("8.11.2 payload: the trial offer entry gives freeTrial '14 days'", v8.freeTrial?.periodText === "14 days");
check("8.11.2 payload: the view buys with the trial offer's own offerToken, not the base plan's", v8.offerToken === "tok-two-weeks-free");
check("8.11.2 payload: the trial wins whichever order Play lists the entries", toProductViews([...payload].reverse())["sorted.lite.monthly"].offerToken === "tok-two-weeks-free");
const noTrial = toProductViews([payload[0]])["sorted.lite.monthly"];
check("8.11.2 payload: no trial offer gives freeTrial null and keeps the base offerToken", noTrial.freeTrial === null && noTrial.offerToken === "tok-base");
check("8.11.2 payload: a paid intro offer is not a trial", toProductViews([{ ...payload[1], introductoryPrice: { ...trialPhase, price: 1.99 } }])["sorted.lite.monthly"].freeTrial === null);
check("8.9.6 payload (null on every offer) still promises no trial", toProductViews([payload[0], { ...payload[1], introductoryPrice: null }])["sorted.lite.monthly"].freeTrial === null);

// Rejection codes: the string `code` on the rejected call (NativePurchasesAndroidErrorCode, 8.10.0).
check("cancel code in the 8.11.2 shape (Capacitor error with code)", isCancellation(Object.assign(new Error("User canceled"), { code: "USER_CANCELED" })) === true);
check("cancel code in the older plain-object shape", isCancellation({ code: "USER_CANCELED", message: "x" }) === true);
check("other 8.10.0 codes are not a cancellation", ["PURCHASE_PENDING", "ITEM_UNAVAILABLE", "NETWORK_ERROR", "ITEM_ALREADY_OWNED", "UNKNOWN_99"].every((code) => isCancellation({ code }) === false));
check("already-owned code in the 8.11.2 shape", isAlreadyOwned(Object.assign(new Error("owned"), { code: "ITEM_ALREADY_OWNED" })) === true);
check("already-owned code in the older plain-object shape", isAlreadyOwned({ code: "ITEM_ALREADY_OWNED" }) === true);
check("already-owned is not read from message text or other codes", isAlreadyOwned({ message: "ITEM_ALREADY_OWNED" }) === false && isAlreadyOwned({ code: "USER_CANCELED" }) === false && isAlreadyOwned(null) === false);

// ── Charged versus not charged (F1) ──────────────────────────────────────────
check("only the plugin's USER_CANCELED code is a user cancellation", isCancellation({ code: "USER_CANCELED" }) === true);
check("an error whose text contains 'cancel' is not a cancellation", isCancellation(new Error("Failed to cancel order, server error")) === false
  && isCancellation({ message: "cancelled", code: "ERROR" }) === false && isCancellation("cancel") === false && isCancellation(null) === false);
check("the recorded copy tells the user to tap Restore and the failed copy says not charged",
  /Tap Restore if it does not\.$/.test(PURCHASE_RECORDED_MESSAGE) && /not been charged/.test(PURCHASE_FAILED_MESSAGE) && !/not been charged/.test(PURCHASE_RECORDED_MESSAGE));
check("copy has no em dash or exclamation mark", ![PURCHASE_FAILED_MESSAGE, PURCHASE_RECORDED_MESSAGE].some((m) => /[—!]/.test(m)));

// ── 2/3/4/5. Source assertions ───────────────────────────────────────────────
const stripComments = (src) => src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
const play = stripComments(read("lib/playBilling.ts"));
const picker = stripComments(read("components/PlanPicker.tsx"));
const sheet = stripComments(read("components/MoreMessagesSheet.tsx"));
const yourPlan = stripComments(read("components/YourPlanCard.tsx"));
const api = read("lib/api.ts");
const nativeAuth = read("lib/nativeAuth.ts");

check("playBilling.ts reaches no Stripe checkout or portal", !/startCheckout|openBillingPortal|\/billing\/checkout|\/billing\/portal|stripe/i.test(play));
check("playBilling.ts never navigates the window (no hosted checkout redirect)", !/window\.location|Browser\.open/.test(play));
check("playBilling.ts writes no product id (ids come from the config response)", !/sorted\.(lite|standard|plus|max|penny)|co\.uk\.auriqltd|\.sub\.|\.pack\./.test(play));
check("playBilling.ts writes no price", !/£\s*\d|\d+\.\d\d/.test(play));
check("playBilling.ts writes no trial length", !/\b(2|two|14|fourteen)[- ]days?\b|14[- ]day|free for/i.test(play));
check("purchases read the product id from config.products", (play.match(/config\.products\?\.\[productKey\]/g) ?? []).length === 2);
check("the picker looks products up through playCfg.products, not a literal id", /playCfg\?\.products/.test(picker) && !/sorted\.(lite|standard|plus|max|penny)/.test(picker));
check("the sheet looks packs up through the config, not a literal id", /playCfg\?\.products\?\.\[`penny_\$\{packId\}`\]/.test(sheet) && !/sorted\.(lite|standard|plus|max|penny)/.test(sheet));
check("the config comes from the server's play config route", /getPlayBillingConfig:[\s\S]{0,200}\/billing\/play\/config/.test(api));
check("the purchase carries the obfuscated account id from that config", (play.match(/purchaseProduct\(\{[^}]*?appAccountToken:\s*config\.account_id as string/g) ?? []).length === 2);
check("the client sends the token to the server verify route", /verifyPlayPurchase:[\s\S]{0,300}\/billing\/play\/purchase/.test(api) && /api\.verifyPlayPurchase\(tx\.purchaseToken, tx\.productIdentifier\)/.test(play));
check("the verify route is not given the native-platform header the Stripe routes carry", !/verifyPlayPurchase:[\s\S]{0,400}platformHeaders/.test(api.split("openBillingPortal")[1].split("getIncomeStreams")[0]));
check("purchases are made with auto-acknowledge off, twice", (play.match(/autoAcknowledgePurchases: false/g) ?? []).length === 2);
check("both purchases go through runPurchase, which marks charged once the purchase resolves and then never says 'not charged'",
  (play.match(/return runPurchase\(/g) ?? []).length === 2 && /charged = true;\s*return \(await verify\(tx\)\)/.test(play)
  && /if \(charged \|\| isAlreadyOwned\(err\)\) return \{ ok: false, cancelled: false, message: PURCHASE_RECORDED_MESSAGE \}/.test(play)
  && /if \(!charged && isCancellation\(err\)\)/.test(play));
check("Your plan points at Google Play when a second Play subscription is flagged", /info\?\.double_play_subscription === true/.test(yourPlan));
check("a pack is never consumed client-side", /isConsumable: false/.test(play) && !/consumePurchase|acknowledgePurchase|finishTransaction/.test(play));
check("the plugin is told not to auto-finish, in code and in the native config", /configure\(\{ autoFinishTransactions: false \}\)/.test(play)
  && JSON.parse(read("../capacitor-spike/capacitor.config.json")).plugins?.NativePurchases?.autoFinishTransactions === false);
check("restore is verified server-side and filtered to this account", /export async function restorePlayPurchases/.test(play) && /getPurchases\(/.test(play) && /tx\.appAccountToken !== config\.account_id/.test(play));
check("cancel and plan change point at Google Play", /export async function openManagePlaySubscriptions/.test(play) && /plugin\.manageSubscriptions\(\)/.test(play));
check("the plugin proxy is never returned from an async function", !/return\s+(plugin|play\.plugin|mod\.NativePurchases|NativePurchases)\s*;/.test(play) && /plugin: mod\.NativePurchases/.test(play));
check("the plugin is gated on Capacitor.PluginHeaders before any call", /PluginHeaders/.test(play) && /hasPlayPlugin\(\)\)\s*throw/.test(play));
check("the plugin is imported dynamically so web bundles never load it", /await import\("@capgo\/native-purchases"\)/.test(play) && !/^import\s+\{[^}]*\}\s+from\s+"@capgo\/native-purchases"/m.test(play));
check("a live Play subscription is never stacked with a second purchase", /subscription_managed_in_play/.test(play) && /Change or cancel your plan in Google Play/.test(play));

const iStart = picker.indexOf("async function handlePrimary");
const iCheckout = picker.indexOf("api.startCheckout(");
const iPlayBuy = picker.indexOf("if (playBuy)", iStart);
const iPlayManaged = picker.indexOf("if (playManaged)", iStart);
const iGuard = picker.indexOf('if (!purchasingAllowed && (billingChangeInPortal || selected !== "statements"))', iStart);
check("the picker's Stripe checkout call still exists exactly once", iCheckout > 0 && picker.indexOf("api.startCheckout(", iCheckout + 1) === -1);
check("the Play branches return before the B26 guard, and the guard returns before checkout",
  iPlayManaged > iStart && iPlayBuy > iPlayManaged && iGuard > iPlayBuy && iCheckout > iGuard
  && /\{\s*setBusy\(false\);\s*return;\s*\}/.test(picker.slice(iGuard, iGuard + 240)));
check("purchasingAllowed (Stripe) is the stripe_web channel and nothing else", /const purchasingAllowed = nativeOverride === undefined \? channel === "stripe_web" : !nativeOverride;/.test(picker));
check("the Play flag cannot be enabled by the design preview override", /const play = nativeOverride === undefined && channel === "play";/.test(picker));
check("a Google-sourced plan never opens the Stripe portal", /billingChangeInPortal = context === "settings" && managedPaidSubscription && info\.billing_provider !== "apple" && info\.billing_provider !== "google";/.test(picker)
  && /if \(playManaged\) \{\s*if \(play\) await openManagePlaySubscriptions\(\)/.test(picker));
check("the picker has no \"14 days\" text in its Play branches", !/playBuy[^;\n]*14|14[- ]day[^;\n]*playBuy/.test(picker)
  && /\$\{trial\.periodText\} free, then \$\{selectedPlayView\.priceString\}/.test(picker));
check("the packs sheet buys through Play only on the play channel and keeps its Stripe path behind purchasingAllowed",
  /usePurchaseChannel\(\) === "play"/.test(sheet) && /onBuy=\{\(\) => \(play \? buyOnPlay\(pack\.id\) : storekit \? buyOnStoreKit\(pack\.id\) : buy\("pack", pack\.id\)\)\}/.test(sheet)
  && /if \(pendingId \|\| !purchasingAllowed\) return;/.test(sheet));
check("Your plan shows no Stripe fix-payment button for a Google plan", /channel === "stripe_web" && !appleSourced && !googleSourced/.test(yourPlan) && /googleManageLine/.test(yourPlan));
check("purchaseChannel in nativeAuth passes the Play plugin flag", /playPluginPresent: native && hasPlayPlugin\(\)/.test(nativeAuth));
check("the B26 canPurchaseInApp() gate is unchanged (still false on any native build)", /return !Capacitor\.isNativePlatform\(\);/.test(nativeAuth));
check("the legacy 'not available' sentence is still the fallback for no channel", /PURCHASE_UNAVAILABLE_SENTENCE = "Paid plans are not available in this app\."/.test(nativeAuth));

for (const rel of ["lib/playBilling.ts", "lib/purchaseChannel.ts"]) {
  check(`${rel} has no em dashes`, !read(rel).includes("—"));
}
check("the Google copy added to billingCopy has no em dashes", !/paymentFailedBodyGoogle[\s\S]{0,700}—/.test(read("lib/billingCopy.ts")));
check("the Play copy in the picker and sheet has no em dashes", !/PLAY_MANAGE_LINE[^\n]*—/.test(read("components/PlanPicker.tsx")) && !/Google Play[^\n]*—/.test(picker + sheet));

// ── Plugin pinned identically in the app and the native shell ────────────────
const pin = (rel) => JSON.parse(read(rel)).dependencies["@capgo/native-purchases"];
const lockVersion = (rel) => JSON.parse(read(rel)).packages["node_modules/@capgo/native-purchases"]?.version;
check("plugin is pinned to one exact version in frontend and capacitor-spike", /^\d+\.\d+\.\d+$/.test(pin("package.json")) && pin("package.json") === pin("../capacitor-spike/package.json"));
check("both lockfiles agree with the pin", lockVersion("package-lock.json") === pin("package.json") && lockVersion("../capacitor-spike/package-lock.json") === pin("package.json"));

// ── 6. B31 server backstop still in force ────────────────────────────────────
const billingRouter = read("../backend/app/routers/billing.py");
check("B31 backstop still guards checkout and portal and names android", /_reject_native_platform\(request, user, endpoint="POST \/billing\/checkout"\)/.test(billingRouter)
  && /_reject_native_platform\(request, user, endpoint="POST \/billing\/portal"\)/.test(billingRouter) && /_NATIVE_PLATFORM_VALUES = \{"ios", "android", "native"\}/.test(billingRouter));
check("the client still sends the platform header on the Stripe routes", /startCheckout:[\s\S]{0,400}platformHeaders\(\)/.test(api) && /openBillingPortal:[^\n]*platformHeaders\(\)/.test(api));
const playRouter = read("../backend/app/routers/play_billing.py");
check("the Play verify route grants nothing itself: it calls the server verifier", /play_billing\.verify_client_purchase\(/.test(playRouter) && !/subscriptions_col|grant_pack|upsert_store_subscription/.test(playRouter));

// C39: the server's blocked message is shown inline above the pack rows.
{
  const note = sheet.match(/const blockedNote[\s\S]*?: null;/)?.[0] ?? "";
  check("C39: the sheet derives one blockedNote from the server's purchase_blocked", /playCfg\?\.purchase_blocked/.test(note));
  check("C39: blockedNote is only set on the play channel, so the web branch never renders it", /: null;$/.test(note) && /play\s*\?/.test(note) && /storekit\s*\?/.test(note));
  check("C39: the message renders once, verbatim, only when present, before the pack rows",
    /\{blockedNote && \(\s*<p[^>]*>\{blockedNote\}<\/p>\s*\)\}/.test(sheet) && ((sheet.match(/\{blockedNote\}/g) ?? []).length === 1)
    && sheet.indexOf("{blockedNote && (") < sheet.indexOf("{plusLeads ? ("));
  check("C39: no copy is invented for the blocked note", !/blockedNote[^;]*"[A-Za-z ]{6,}"/.test(note));
}

// ── B64: a Google account that already pays for another Sorted account ──────
{
  const cfgB = { enabled: true, account_id: "acct-B", products: { lite: "sorted.lite.monthly" } };
  const handle = (purchases) => ({ subs: "subs", plugin: { getPurchases: async () => ({ purchases }) } });
  const throws = { subs: "subs", plugin: { getPurchases: async () => { throw new Error("billing unavailable"); } } };
  check("B64: another account's live subscription on this Google account is reported", (await checkPlayAccountHeldElsewhere(handle([{ appAccountToken: "acct-A", purchaseState: "1" }]), cfgB)) === "other");
  check("B64: the user's own purchase, or none, is clear", (await checkPlayAccountHeldElsewhere(handle([{ appAccountToken: "acct-B", purchaseState: "1" }]), cfgB)) === "clear"
    && (await checkPlayAccountHeldElsewhere(handle([]), cfgB)) === "clear");
  check("B64: a failing purchases query fails closed", (await checkPlayAccountHeldElsewhere(throws, cfgB)) === "unknown");
  check("B64: purchasePlaySubscription refuses with a calm message when no Play plugin can answer (fails closed, never opens the sheet)",
    (await purchasePlaySubscription("lite", cfgB, { productId: "sorted.lite.monthly", priceString: "", planIdentifier: null, offerToken: null, freeTrial: null })).ok === false);
  check("B64: the Play warning copy is calm, British, with no em dash or exclamation", ![PLAY_OTHER_ACCOUNT_MESSAGE, PLAY_CHECK_FAILED_MESSAGE].some((m) => /[\u2014!]/.test(m)));
}

if (failures > 0) {
  console.error(`\n${failures} check(s) failed`);
  process.exit(1);
} else {
  console.log("\nAll checks passed");
}

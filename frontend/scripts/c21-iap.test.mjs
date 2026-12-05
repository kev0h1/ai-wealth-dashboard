// C21: StoreKit in-app purchase guard rails (docs/pricing/store-billing-c13.md
// sections 6 and 9, B31, B40). Plain Node, no framework, same shape as
// scripts/purchase-availability-ssr.test.mjs.
//
// What it proves:
//  1. Channel resolution: Stripe Checkout is reachable from the web channel
//     only. A native iOS build gets StoreKit (and only when the plugin is
//     really in the binary), every other native build and every uncertain
//     platform gets nothing.
//  2. In the source, no Stripe checkout or portal call is reachable from the
//     StoreKit path, and the picker's Stripe branch sits behind the
//     "stripe_web" channel.
//  3. No product id, price or trial length is written in client code: ids come
//     from the server's config response, prices and the free-trial length
//     from the store's own product data.
//  4. The offer text follows the store: a 3 day or 1 month offer is described
//     as that, an ineligible or unknown user is promised nothing.
//  5. Plugin hygiene: the Capacitor plugin proxy is never returned from an
//     async function, and the plugin is checked against PluginHeaders.
//  6. The B31 server backstop on the Stripe routes is still in place.
//
// Run: npm run -s check:c21-iap

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { resolvePurchaseChannel } from "../lib/purchaseChannel.ts";
import { purchaseChannel, usePurchaseChannel, canPurchaseInApp } from "../lib/nativeAuth.ts";
import {
  describeFreeTrial, periodText, hasStoreKitPlugin, toProductView, purchasePack, executePackPurchase,
  executeSync, executeRestore, executeSubscriptionPurchase, findForeignEntitlement, STORE_CHECK_FAILED_MESSAGE, accountMismatchMessage, accountMismatchOf,
  APPLE_ACCOUNT_MISMATCH_CODE,
  PURCHASE_FAILED_MESSAGE, PURCHASE_RECORDED_MESSAGE, PURCHASE_NOT_RECORDED_MESSAGE, PURCHASE_REFUNDED_MESSAGE, PACK_REFUNDED_REASON,
} from "../lib/storekit.ts";
import { api as apiClient } from "../lib/api.ts";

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
const ch = (native, platform, plugin) => resolvePurchaseChannel({ native, platform, storekitPluginPresent: plugin });
check("web resolves to stripe_web", ch(false, null, false) === "stripe_web" && ch(false, "web", false) === "stripe_web");
check("native iOS with the plugin resolves to storekit", ch(true, "ios", true) === "storekit");
check("native iOS WITHOUT the plugin resolves to none, never Stripe", ch(true, "ios", false) === "none");
check("native Android resolves to none even if a plugin were present", ch(true, "android", true) === "none" && ch(true, "android", false) === "none");
check("an uncertain platform (native, platform unknown) resolves to none", ch(true, null, false) === "none" && ch(true, null, true) === "none");
check("Stripe is reachable from stripe_web only: no native input ever yields it",
  ["ios", "android", "web", null, "weird"].every((p) => [true].every((n) => ch(n, p, true) !== "stripe_web" && ch(n, p, false) !== "stripe_web")));

check("plain Node (no Capacitor bridge) behaves as web", purchaseChannel() === "stripe_web" && canPurchaseInApp() === true);
check("plugin absent in plain Node", hasStoreKitPlugin() === false);
function Probe() {
  return React.createElement("span", null, usePurchaseChannel());
}
const ssr = renderToStaticMarkup(React.createElement(Probe));
check("usePurchaseChannel renders 'unknown' on an SSR pass, never a purchasable channel", ssr.includes(">unknown<") && !ssr.includes("stripe_web") && !ssr.includes("storekit"));

// ── 4. Offer text follows the store ──────────────────────────────────────────
const offer = (units, unit, mode = 2, price = 0) => ({ price, paymentMode: mode, subscriptionPeriod: { numberOfUnits: units, unitString: unit } });
check("a 2 week free trial the store reports is described as 2 weeks", describeFreeTrial({ introductoryPrice: offer(2, "week"), introEligibility: 2 })?.periodText === "2 weeks");
check("a 3 day offer is described as 3 days, not as any fixed length", describeFreeTrial({ introductoryPrice: offer(3, "day"), introEligibility: 2 })?.periodText === "3 days");
check("a 1 month offer is described as 1 month (singular)", describeFreeTrial({ introductoryPrice: offer(1, "month"), introEligibility: 2 })?.periodText === "1 month");
check("an ineligible user is promised no trial", describeFreeTrial({ introductoryPrice: offer(2, "week"), introEligibility: 1 }) === null);
check("an unknown eligibility promises no trial", describeFreeTrial({ introductoryPrice: offer(2, "week"), introEligibility: 0 }) === null && describeFreeTrial({ introductoryPrice: offer(2, "week") }) === null);
check("no store offer, no trial", describeFreeTrial({ introductoryPrice: null, introEligibility: 2 }) === null);
check("a paid introductory offer is not described as free", describeFreeTrial({ introductoryPrice: offer(1, "month", 0, 1.99), introEligibility: 2 }) === null);
check("a malformed period promises nothing", describeFreeTrial({ introductoryPrice: { price: 0, paymentMode: 2, subscriptionPeriod: {} }, introEligibility: 2 }) === null && periodText({ numberOfUnits: 0, unitString: "day" }) === null && periodText(undefined) === null);
const view = toProductView({ identifier: "any.id.from.store", priceString: "£7.77", introductoryPrice: offer(2, "week"), introEligibility: 2 });
check("the product view carries the store's own price string untouched", view.priceString === "£7.77" && view.productId === "any.id.from.store" && view.freeTrial.periodText === "2 weeks");

// ── 2/3/5. Source assertions ─────────────────────────────────────────────────
// Code only: whole-line and block comments removed, so a comment that
// explains a rule ("never Stripe", "not 2 weeks") cannot trip the check on it.
const stripComments = (src) => src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
const storekit = stripComments(read("lib/storekit.ts"));
const picker = stripComments(read("components/PlanPicker.tsx"));
const api = read("lib/api.ts");
const nativeAuth = read("lib/nativeAuth.ts");

check("storekit.ts reaches no Stripe checkout or portal", !/startCheckout|openBillingPortal|\/billing\/checkout|\/billing\/portal|stripe/i.test(storekit));
check("storekit.ts never navigates the window (no hosted checkout redirect)", !/window\.location|Browser\.open/.test(storekit));
check("storekit.ts writes no product id (ids come from the config response)", !/sorted\.|co\.uk\.auriqltd|\.sub\.|\.pack\./.test(storekit));
check("storekit.ts writes no price", !/£\s*\d|\d+\.\d\d/.test(storekit));
check("storekit.ts writes no trial length", !/\b(2|two) weeks\b|14[- ]day|14 days|fourteen/i.test(storekit));
check("purchase reads the product id from config.products", /config\.products\[productKey\]/.test(storekit));
check("the picker looks products up through iap.products, not a literal id", /iap\.products\[/.test(picker) && !/sorted\.(lite|standard|plus|max|penny)/.test(picker));
check("the config comes from the server's account-token route", /getAppleIapConfig:[\s\S]{0,200}\/billing\/apple\/account-token/.test(api));
check("the purchase carries the appAccountToken from that config", /appAccountToken:\s*config\.app_account_token/.test(storekit));
check("a purchase is verified by the server before it is finished", /verifyAppleTransaction\(tx\.jwsRepresentation\)[\s\S]{0,200}finishTransaction/.test(storekit));
check("restore purchases exists and is verified server-side", /export async function restorePurchases/.test(storekit) && /restorePurchases\(\)/.test(storekit) && /verifyAndFinish/.test(storekit));
check("the picker offers Restore purchases on the StoreKit channel only", /storekit && iap\?\.enabled && \(\s*<button[\s\S]{0,1600}Restore purchases/.test(picker));
check("the plugin proxy is never returned from an async function", !/return\s+(plugin|sk\.plugin|mod\.NativePurchases|NativePurchases)\s*;/.test(storekit) && /plugin: mod\.NativePurchases/.test(storekit));
check("the plugin is gated on Capacitor.PluginHeaders before any call", /PluginHeaders/.test(storekit) && /hasStoreKitPlugin\(\)\)\s*throw/.test(storekit));
check("the plugin is imported dynamically so web bundles never load it", /await import\("@capgo\/native-purchases"\)/.test(storekit) && !/^import\s+\{[^}]*\}\s+from\s+"@capgo\/native-purchases"/m.test(storekit));

const iStart = picker.indexOf("async function handlePrimary");
const iCheckout = picker.indexOf("api.startCheckout(");
const iStoreBuy = picker.indexOf("if (storeBuy)", iStart);
const iGuard = picker.indexOf('if (!purchasingAllowed && (billingChangeInPortal || selected !== "statements"))', iStart);
check("the picker's Stripe checkout call exists exactly once", iCheckout > 0 && picker.indexOf("api.startCheckout(", iCheckout + 1) === -1);
check("the StoreKit branch returns before the B26 guard, and the guard returns before checkout", iStoreBuy > iStart && iGuard > iStoreBuy && iCheckout > iGuard
  && /\{\s*setBusy\(false\);\s*return;\s*\}/.test(picker.slice(iGuard, iGuard + 240)));
check("purchasingAllowed is the stripe_web channel and nothing else", /const purchasingAllowed = nativeOverride === undefined \? channel === "stripe_web" : !nativeOverride;/.test(picker));
check("the picker no longer decides from canPurchaseInApp()", !/canPurchaseInApp\(/.test(picker));
check("the StoreKit flag cannot be enabled by the design preview override", /const storekit = nativeOverride === undefined && channel === "storekit";/.test(picker));
check("an Apple-sourced plan never opens the Stripe portal", /billingChangeInPortal = context === "settings" && managedPaidSubscription && info\.billing_provider !== "apple"/.test(picker) && /if \(appleManaged\) \{\s*if \(storekit\) await openManageSubscriptions\(\)/.test(picker));
check("manage copy for an Apple plan points at iOS Settings", /iOS Settings, under Subscriptions/.test(picker));
check("channel hook lives in nativeAuth and resolves through the pure function", /resolvePurchaseChannel\(\{[\s\S]{0,120}storekitPluginPresent: native && hasStoreKitPlugin\(\)/.test(nativeAuth));
check("the B26 canPurchaseInApp() gate is unchanged (still false on any native build)", /return !Capacitor\.isNativePlatform\(\);/.test(nativeAuth));

for (const rel of ["lib/storekit.ts", "lib/purchaseChannel.ts"]) {
  check(`${rel} has no em dashes`, !read(rel).includes("—"));
}
check("the Apple copy added to billingCopy has no em dashes", !/paymentFailedBodyApple[\s\S]{0,700}—/.test(read("lib/billingCopy.ts")));

// ── Plugin pinned identically in the app and the native shell ────────────────
const pin = (rel) => JSON.parse(read(rel)).dependencies["@capgo/native-purchases"];
const lockVersion = (rel) => JSON.parse(read(rel)).packages["node_modules/@capgo/native-purchases"]?.version;
check("plugin is pinned to one exact version in frontend and capacitor-spike", /^\d+\.\d+\.\d+$/.test(pin("package.json")) && pin("package.json") === pin("../capacitor-spike/package.json"));
check("both lockfiles agree with the pin", lockVersion("package-lock.json") === pin("package.json") && lockVersion("../capacitor-spike/package-lock.json") === pin("package.json"));

// ── 6. B31 server backstop still in force ────────────────────────────────────
const billingRouter = read("../backend/app/routers/billing.py");
check("B31 backstop still guards checkout and portal and still names ios", /_reject_native_platform\(request, user, endpoint="POST \/billing\/checkout"\)/.test(billingRouter)
  && /_reject_native_platform\(request, user, endpoint="POST \/billing\/portal"\)/.test(billingRouter) && /_NATIVE_PLATFORM_VALUES = \{"ios", "android", "native"\}/.test(billingRouter));
check("the client still sends the platform header on the Stripe routes", /startCheckout:[\s\S]{0,400}platformHeaders\(\)/.test(api) && /openBillingPortal:[^\n]*platformHeaders\(\)/.test(api));

// ── C38: Penny pack consumables ──────────────────────────────────────────────
const cfg = (over = {}) => ({
  enabled: true, app_account_token: "tok-1", products: { penny_small: "store.pack.small" },
  purchase_allowed: true, blocked_reason: null, blocked_message: null, ...over,
});
const refused = async (c, key = "penny_small") => {
  const out = await purchasePack(key, c);
  return out.ok === false && out.cancelled === false && out.message.length > 0 ? out.message : null;
};
check("a pack is refused when billing is not enabled", (await refused(cfg({ enabled: false }))) !== null);
check("a pack is refused with no app account token", (await refused(cfg({ app_account_token: null }))) !== null);
check("a pack is refused when its product id is missing", (await refused(cfg(), "penny_large")) !== null);
check("a pack is refused while purchase_allowed is false and says the server's blocked message",
  (await refused(cfg({ purchase_allowed: false, blocked_message: "Blocked by the server." }))) === "Blocked by the server.");
check("a pack refusal with no blocked message still gives a message", (await refused(cfg({ purchase_allowed: false }))) !== null);

const fakeSk = ({ purchase, finish }) => ({
  subs: "subs", inapp: "inapp",
  plugin: {
    purchaseProduct: purchase,
    finishTransaction: finish,
  },
});
const realVerify = apiClient.verifyAppleTransaction;
async function runPack({ purchase, verify }) {
  const calls = { purchase: [], finished: [], order: [] };
  apiClient.verifyAppleTransaction = async (jws) => { calls.order.push("verify"); return verify(jws); };
  const sk = fakeSk({
    purchase: async (args) => { calls.purchase.push(args); return purchase(args); },
    finish: async (args) => { calls.finished.push(args); calls.order.push("finish"); },
  });
  const out = await executePackPurchase(sk, "store.pack.small", cfg());
  apiClient.verifyAppleTransaction = realVerify;
  return { out, calls };
}
const goodTx = async () => ({ jwsRepresentation: "jws-1", transactionId: "t-1" });
{
  const { out, calls } = await runPack({ purchase: goodTx, verify: async () => ({ ok: true, handled: true }) });
  check("a handled pack verify finishes the transaction after the verify, and succeeds", out.ok === true && calls.order.join(",") === "verify,finish" && calls.finished[0].transactionId === "t-1");
  check("a pack is bought as an in-app product with the account token and auto-acknowledge off",
    calls.purchase[0].productType === "inapp" && calls.purchase[0].appAccountToken === "tok-1" && calls.purchase[0].autoAcknowledgePurchases === false && calls.purchase[0].productIdentifier === "store.pack.small");
}
{
  const { out, calls } = await runPack({ purchase: goodTx, verify: async () => ({ ok: true, handled: false }) });
  check("a not-handled pack verify leaves the transaction unfinished and returns the not-recorded copy, not 'will show shortly'",
    out.ok === false && out.cancelled === false && out.message === PURCHASE_NOT_RECORDED_MESSAGE && out.message !== PURCHASE_RECORDED_MESSAGE && calls.finished.length === 0);
}
{
  const { out, calls } = await runPack({ purchase: goodTx, verify: async () => { throw new Error("network down"); } });
  check("a verify that throws after the charge leaves it unfinished and says recorded, never 'not charged'",
    out.ok === false && out.message === PURCHASE_RECORDED_MESSAGE && calls.finished.length === 0);
}
{
  const { out } = await runPack({ purchase: async () => { throw new Error("User cancelled the purchase"); }, verify: async () => ({ ok: true, handled: true }) });
  check("a cancelled pack purchase returns cancelled with no message", out.ok === false && out.cancelled === true && out.message === "");
}
{
  const { out, calls } = await runPack({ purchase: async () => { throw new Error("store unavailable"); }, verify: async () => ({ ok: true, handled: true }) });
  check("a failure before the charge returns the failed copy and finishes nothing", out.ok === false && out.cancelled === false && out.message === PURCHASE_FAILED_MESSAGE && calls.finished.length === 0);
}
{
  const { out, calls } = await runPack({ purchase: goodTx, verify: async () => ({ ok: true, handled: true, duplicate: true }) });
  check("a duplicate handled pack verify finishes the transaction", out.ok === true && calls.finished.length === 1);
}
{
  const { out, calls } = await runPack({ purchase: goodTx, verify: async () => ({ ok: true, handled: false, reason: "transaction was refunded" }) });
  check("a refunded pack (terminal) is finished and returns the refunded copy",
    PACK_REFUNDED_REASON === "transaction was refunded" && out.ok === false && out.message === PURCHASE_REFUNDED_MESSAGE && calls.finished.length === 1);
}
{
  const { out, calls } = await runPack({ purchase: goodTx, verify: async () => ({ ok: true, handled: false, reason: "unknown product" }) });
  check("a not-handled pack verify with any other reason stays unfinished", out.ok === false && calls.finished.length === 0);
}
{
  const declined = Object.assign(new Error("400 Bad Request"), { status: 400 });
  const { out, calls } = await runPack({ purchase: goodTx, verify: async () => { throw declined; } });
  check("C46: a server 400 after the charge shows the not-recorded copy and finishes nothing",
    out.ok === false && out.message === PURCHASE_NOT_RECORDED_MESSAGE && calls.finished.length === 0);
  const mismatch = Object.assign(new Error("403"), { status: 403 });
  const r2 = await runPack({ purchase: goodTx, verify: async () => { throw mismatch; } });
  check("C46: a server 403 shows the not-recorded copy", r2.out.message === PURCHASE_NOT_RECORDED_MESSAGE);
  const fault = Object.assign(new Error("503"), { status: 503 });
  const r3 = await runPack({ purchase: goodTx, verify: async () => { throw fault; } });
  check("C46: a 503 (retried later) keeps the 'will show shortly' copy", r3.out.message === PURCHASE_RECORDED_MESSAGE);
}
{
  const { out, calls } = await runPack({ purchase: goodTx, verify: async () => ({ ok: true, handled: true, reason: "a real purchase is live, a test purchase cannot replace it", unchanged: true }) });
  check("C46: a declined sandbox purchase beside a live real subscription (handled, unchanged) is finished and shows no error",
    out.ok === true && calls.finished.length === 1 && calls.order.join(",") === "verify,finish");
  const rec = (() => { const finished = []; return { finished, sk: { subs: "subs", inapp: "inapp", plugin: {
    getUnfinishedTransactions: async () => ({ transactions: [{ jwsRepresentation: "j", transactionId: "t-u" }] }),
    finishTransaction: async (a) => { finished.push(a.transactionId); } } } }; })();
  apiClient.verifyAppleTransaction = async () => ({ ok: true, handled: true, unchanged: true });
  check("C46: sync finishes that transaction so it is not re-posted on every sync", (await executeSync(rec.sk, cfg())) === 1 && rec.finished.join(",") === "t-u");
  apiClient.verifyAppleTransaction = realVerify;
}
check("C46: the not-recorded copy is plain: British, no em dash, no exclamation mark, no money promise, names Restore purchases",
  !/[—!]/.test(PURCHASE_NOT_RECORDED_MESSAGE) && /Restore purchases/.test(PURCHASE_NOT_RECORDED_MESSAGE)
  && !/(refund|charged|money|pay back|credit)/i.test(PURCHASE_NOT_RECORDED_MESSAGE) && !/shortly/.test(PURCHASE_NOT_RECORDED_MESSAGE)
  && !/[—!]/.test(PURCHASE_REFUNDED_MESSAGE));
check("C46: storekit.ts no longer uses 'will show here shortly' for a server decline",
  /notAppliedOutcome[\s\S]{0,700}PURCHASE_NOT_RECORDED_MESSAGE/.test(storekit) && !/message: PURCHASE_RECORDED_MESSAGE \} as const\)\s*;/.test(storekit));

// C46: recovery paths post to the server and finish only what the server accepted.
function recoverySk({ unfinished = [], purchases = [] }) {
  const finished = [];
  return {
    finished,
    sk: { subs: "subs", inapp: "inapp", plugin: {
      getUnfinishedTransactions: async () => ({ transactions: unfinished }),
      restorePurchases: async () => {},
      getPurchases: async () => ({ purchases }),
      finishTransaction: async (a) => { finished.push(a.transactionId); },
    } },
  };
}
{
  const posted = [];
  apiClient.verifyAppleTransaction = async (jws) => { posted.push(jws); return { ok: true, handled: jws !== "jws-bad" }; };
  const rec = recoverySk({ unfinished: [
    { jwsRepresentation: "jws-good", transactionId: "t-good", appAccountToken: "TOK-1" },
    { jwsRepresentation: "jws-bad", transactionId: "t-bad", appAccountToken: "tok-1" },
    { jwsRepresentation: "jws-other", transactionId: "t-other", appAccountToken: "someone-else" },
  ] });
  const synced = await executeSync(rec.sk, cfg());
  check("C46: sync posts each of this user's queued transactions to the server and finishes only the accepted one",
    synced === 1 && posted.join(",") === "jws-good,jws-bad" && rec.finished.join(",") === "t-good");
  const rec2 = recoverySk({ purchases: [
    { jwsRepresentation: "jws-good", transactionId: "t-1" }, { jwsRepresentation: "jws-bad", transactionId: "t-2" },
  ] });
  const out = await executeRestore(rec2.sk, cfg());
  check("C46: Restore purchases posts to the server, finishes the accepted transaction and counts the declined one as failed",
    out.restored === 1 && out.failed === 1 && rec2.finished.join(",") === "t-1");
  apiClient.verifyAppleTransaction = async () => { throw new Error("network down"); };
  const rec3 = recoverySk({ unfinished: [{ jwsRepresentation: "jws-good", transactionId: "t-9" }] });
  check("C46: sync leaves a transaction queued when the server cannot be reached", (await executeSync(rec3.sk, cfg())) === 0 && rec3.finished.length === 0);
  apiClient.verifyAppleTransaction = realVerify;
}
check("C46: no registerPlugin proxy is returned (A133): the new exports take the handle and return plain data",
  /export async function executeSync\(sk: StoreKitHandle, config: AppleIapConfig\): Promise<number>/.test(storekit)
  && /export async function executeRestore\(sk: StoreKitHandle, config: AppleIapConfig\): Promise<RestoreResult>/.test(storekit)
  && /return withStoreKit\(\(sk\) => executeSync\(sk, config\)\)/.test(storekit));
check("C46: the plan picker shows the not-recorded copy when a restore finds purchases the server declined",
  /failed > 0\) setError\(PURCHASE_NOT_RECORDED_MESSAGE\)/.test(read("components/PlanPicker.tsx")));

check("purchasePack without the plugin (plain Node) fails before charge, not as a crash", (await purchasePack("penny_small", cfg())).message === PURCHASE_FAILED_MESSAGE);

const sheetSrc = stripComments(read("components/MoreMessagesSheet.tsx"));
check("storekit.ts loads packs as INAPP and finishes a pack only through verifyAndFinish", /export async function loadStorePackProducts/.test(storekit) && /inapp: mod\.PURCHASE_TYPE\.INAPP/.test(storekit)
  && (storekit.match(/finishTransaction/g) ?? []).length === 3); // C48: applied, refunded and mismatch, all inside verifyOutcome
check("the sheet's StoreKit branch keys on the storekit channel and reads pack ids from config.products",
  /usePurchaseChannel\(\) === "storekit"/.test(sheetSrc) && /iapCfg\?\.products\?\.\[`penny_\$\{packId\}`\]/.test(sheetSrc) && !/sorted\.(lite|standard|plus|max|penny)/.test(sheetSrc));
check("the sheet is ready on StoreKit only when enabled, purchase_allowed and products loaded", /storekitReady = Boolean\(storekit && iapCfg\?\.enabled && iapCfg\.purchase_allowed && iapState === "ready"\)/.test(sheetSrc));
check("the sheet row is unavailable on StoreKit when the config failed or is disabled", /iapState === "failed" \|\| \(iapCfg && !iapCfg\.purchase_allowed\) \? "unavailable"/.test(sheetSrc) && /if \(!config\.enabled\) \{ setIapState\("failed"\); return; \}/.test(sheetSrc));
check("the sheet syncs unfinished transactions once and refreshes usage if it synced any", /syncUnfinishedTransactions\(config\)\) void refreshPennyUsage\(\)/.test(sheetSrc));
check("no Move to Plus row on StoreKit, and the unknown channel still fails closed", /const plusRow = !onPlus && !play && !storekit &&/.test(sheetSrc) && /const purchasingAllowed = usePurchaseAvailability\(\) === "web"/.test(sheetSrc));
check("the StoreKit buy handler is gated on storekitReady and adds the messages notice", /async function buyOnStoreKit[\s\S]{0,200}!storekitReady[\s\S]{0,500}Your messages have been added\./.test(sheetSrc));
check("the sheet never reaches Stripe from the StoreKit branch", /storekit \? buyOnStoreKit\(pack\.id\) : buy\("pack", pack\.id\)/.test(sheetSrc));

// C39: the server's blocked message is shown inline above the pack rows.
{
  const note = sheetSrc.match(/const blockedNote[\s\S]*?: null;/)?.[0] ?? "";
  check("C39: the sheet derives one blockedNote from the server's blocked_message when purchase_allowed is false", /iapCfg && !iapCfg\.purchase_allowed[\s\S]*iapCfg\.blocked_message/.test(note));
  check("C39: blockedNote is only set on the storekit channel, so the web branch never renders it", /: null;$/.test(note) && /play\s*\?/.test(note) && /storekit\s*\?/.test(note));
  check("C39: the message renders once, verbatim, only when present, before the pack rows",
    /\{blockedNote && \(\s*<p[^>]*>\{blockedNote\}<\/p>\s*\)\}/.test(sheetSrc) && ((sheetSrc.match(/\{blockedNote\}/g) ?? []).length === 1)
    && sheetSrc.indexOf("{blockedNote && (") < sheetSrc.indexOf("{plusLeads ? ("));
  check("C39: no copy is invented for the blocked note", !/blockedNote[^;]*"[A-Za-z ]{6,}"/.test(note));
}


// ── C48: a purchase already owned by another Sorted account ─────────────────
{
  const HINT = "k\u2022\u2022\u2022@g\u2022\u2022\u2022.com";
  const mismatchErr = (hint = HINT) => Object.assign(new Error("403"), { status: 403, detail: { code: APPLE_ACCOUNT_MISMATCH_CODE, message: "x", owner_hint: hint } });
  const msg = accountMismatchMessage(HINT);
  check("C48: the mismatch copy names the other account by its masked hint and says what to do",
    msg.includes(`(${HINT})`) && /belongs to another Sorted account/.test(msg) && /Sign in with that account/.test(msg) && /iPhone Settings/.test(msg));
  check("C48: the mismatch copy never suggests Restore purchases, and is plain (no em dash, no exclamation mark, no money talk)",
    !/restore/i.test(msg) && !/[\u2014!]/.test(msg) && !/(refund|charged|money|pay back|credit)/i.test(msg)
    && !/Restore purchases/.test(accountMismatchMessage(null)) && !/\(/.test(accountMismatchMessage(null)));
  check("C48: accountMismatchOf recognises only a 403 carrying the server's code",
    accountMismatchOf(mismatchErr())?.ownerHint === HINT && accountMismatchOf(mismatchErr(null))?.ownerHint === null
    && accountMismatchOf(Object.assign(new Error("403"), { status: 403 })) === undefined
    && accountMismatchOf(Object.assign(new Error("400"), { status: 400, detail: { code: APPLE_ACCOUNT_MISMATCH_CODE } })) === undefined);

  const mk = ({ purchase, entitlements = [] }) => {
    const finished = [], bought = [];
    return { finished, bought, sk: { subs: "subs", inapp: "inapp", plugin: {
      getPurchases: async () => ({ purchases: entitlements }),
      purchaseProduct: async (a) => { bought.push(a); return purchase ? purchase() : { jwsRepresentation: "jws-1", transactionId: "t-1" }; },
      finishTransaction: async (a) => { finished.push(a.transactionId); },
      restorePurchases: async () => {},
    } } };
  };
  // Post-purchase mismatch (the production case): the new copy, not "Try Restore purchases".
  apiClient.verifyAppleTransaction = async () => { throw mismatchErr(); };
  const a = mk({});
  const out = await executeSubscriptionPurchase(a.sk, "store.lite", cfg());
  check("C48: a purchase the server refuses as another account's shows the mismatch copy, not the not-recorded copy",
    out.ok === false && out.message === msg && out.accountMismatch === true && out.message !== PURCHASE_NOT_RECORDED_MESSAGE && !/Restore purchases/.test(out.message));
  check("C48: that transaction is finished (the answer is final, it must not be re-posted or block the sheet) and nothing else is", a.finished.join(",") === "t-1");
  // Restore hitting the same mismatch.
  const r = mk({}); r.sk.plugin.getPurchases = async () => ({ purchases: [{ jwsRepresentation: "j", transactionId: "t-r" }] });
  const rr = await executeRestore(r.sk, cfg());
  check("C48: Restore purchases reports the mismatch with the hint, counts no failure, and finishes the transaction",
    rr.restored === 0 && rr.failed === 0 && rr.accountMismatch?.ownerHint === HINT && r.finished.join(",") === "t-r");
  // Sync: a tokenless mismatched transaction is finished once, not retried forever.
  const sy = mk({}); sy.sk.plugin.getUnfinishedTransactions = async () => ({ transactions: [{ jwsRepresentation: "j", transactionId: "t-s" }] });
  check("C48: sync finishes a mismatched transaction so it is not re-posted every launch", (await executeSync(sy.sk, cfg())) === 0 && sy.finished.join(",") === "t-s");
  // Other 403s and other failures keep their C46 behaviour.
  apiClient.verifyAppleTransaction = async () => { throw Object.assign(new Error("403"), { status: 403 }); };
  const o = mk({});
  const oo = await executeSubscriptionPurchase(o.sk, "store.lite", cfg());
  check("C48: a 403 without the mismatch code keeps the not-recorded copy and finishes nothing", oo.message === PURCHASE_NOT_RECORDED_MESSAGE && o.finished.length === 0);

  // Pre-purchase detection.
  const posted = [];
  apiClient.verifyAppleTransaction = async (jws) => { posted.push(jws); throw mismatchErr(); };
  const p = mk({ entitlements: [
    { jwsRepresentation: "mine", transactionId: "t-m", appAccountToken: "TOK-1" },
    { jwsRepresentation: "theirs", transactionId: "t-t", appAccountToken: "someone-else" },
  ] });
  const pre = await executeSubscriptionPurchase(p.sk, "store.lite", cfg());
  check("C48: an active entitlement carrying another account's token stops the purchase before the sheet opens, with the mismatch copy",
    pre.ok === false && pre.message === msg && pre.accountMismatch === true && p.bought.length === 0 && p.finished.length === 0);
  check("C48: only the foreign entitlement is sent to the server for the owner hint (the user's own is not)", posted.join(",") === "theirs");
  const own = mk({ entitlements: [{ jwsRepresentation: "mine", transactionId: "t-m", appAccountToken: "tok-1" }] });
  apiClient.verifyAppleTransaction = async () => ({ ok: true, handled: true });
  const ok = await executeSubscriptionPurchase(own.sk, "store.lite", cfg());
  check("C48: the user's own entitlement does not block a purchase", ok.ok === true && own.bought.length === 1);
  apiClient.verifyAppleTransaction = async () => { throw new Error("network down"); };
  const down = mk({ entitlements: [{ jwsRepresentation: "theirs", transactionId: "t-t", appAccountToken: "someone-else" }] });
  const closed = await findForeignEntitlement(down.sk, cfg());
  check("B64: if the check cannot reach the server it fails closed (unverified), never open", closed?.unverified === true);
  const downBuy = await executeSubscriptionPurchase(down.sk, "store.lite", cfg());
  check("B64: an unverifiable account check stops the purchase before the sheet with a calm message",
    downBuy.ok === false && downBuy.message === STORE_CHECK_FAILED_MESSAGE && down.bought.length === 0 && !/[\u2014!]/.test(STORE_CHECK_FAILED_MESSAGE));
  const broken = mk({}); broken.sk.plugin.getPurchases = async () => { throw new Error("storekit down"); };
  const brokenBuy = await executeSubscriptionPurchase(broken.sk, "store.lite", cfg());
  check("B64: getPurchases failing fails closed, no purchase sheet", brokenBuy.ok === false && brokenBuy.message === STORE_CHECK_FAILED_MESSAGE && broken.bought.length === 0);
  apiClient.verifyAppleTransaction = realVerify;

  const picker = read("components/PlanPicker.tsx");
  check("C48: the plan picker shows the mismatch copy on a restore mismatch and keeps the not-recorded copy otherwise",
    /if \(accountMismatch\) setError\(accountMismatchMessage\(accountMismatch\.ownerHint\)\);\s*\/\/ C46[^\n]*\n\s*else if \(failed > 0\) setError\(PURCHASE_NOT_RECORDED_MESSAGE\)/.test(picker));
  check("C48: the ops person detail shows the mismatch count and masked owner",
    /appleMismatchLabel\(sub\)/.test(read("app/ops/people/SubscriptionSection.tsx")));
}

if (failures > 0) {
  console.error(`\n${failures} check(s) failed`);
  process.exit(1);
} else {
  console.log("\nAll checks passed");
}

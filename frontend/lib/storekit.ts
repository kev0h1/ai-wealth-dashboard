// C21: StoreKit 2 in-app purchase for the iOS build (docs/pricing/store-billing-c13.md
// sections 4, 6, 7). Everything the plugin does is reached through
// withStoreKit() below, and everything the server needs comes from
// GET /billing/apple/account-token: the appAccountToken, the product ids and
// whether a purchase may start. No product id, price or trial length is
// written in this file. The plan picker shows the store's own price strings
// and describes the introductory offer from the store's own offer data.
//
// Stripe is never reachable from here. This module imports no checkout or
// portal call, and lib/purchaseChannel.ts is what decides a build may use it.
//
// Two Capacitor rules this file is built around:
//  1. A registerPlugin() proxy is not thenable. Returning it from an async
//     function or resolving a promise with it makes the runtime call .then on
//     it and the call spins forever, so the plugin object never leaves
//     withStoreKit(); callers only ever receive plain data.
//  2. A plugin call with no native implementation also spins forever, so
//     hasStoreKitPlugin() checks Capacitor.PluginHeaders (what the native
//     side registered) before anything is called.

import { Capacitor } from "@capacitor/core";
import type { NativePurchasesPlugin, Product, Transaction } from "@capgo/native-purchases";
import { api } from "./api";
import { isOfferedSubscriptionProductKey } from "./subscriptionOffers";

const PLUGIN_NAME = "NativePurchases";

export type AppleIapConfig = {
  enabled: boolean;
  app_account_token: string | null;
  /** key (lite, lite_annual, ..., penny_small) -> store product id */
  products: Record<string, string>;
  trial_days?: number;
  purchase_allowed: boolean;
  blocked_reason: string | null;
  blocked_message?: string | null;
};

/** True only when the binary really contains the plugin's native side. */
export function hasStoreKitPlugin(): boolean {
  try {
    if (!Capacitor.isNativePlatform() || Capacitor.getPlatform() !== "ios") return false;
    const headers = (Capacitor as unknown as { PluginHeaders?: { name: string }[] }).PluginHeaders;
    return Array.isArray(headers) && headers.some((h) => h?.name === PLUGIN_NAME);
  } catch {
    return false;
  }
}

type StoreKitProductType = Parameters<NativePurchasesPlugin["getProducts"]>[0]["productType"];
export type StoreKitHandle = { plugin: NativePurchasesPlugin; subs: StoreKitProductType; inapp: StoreKitProductType };

let configured = false;

/** Runs `fn` with the plugin. The plugin proxy is passed in a plain object
 *  and never returned: see rule 1 above. */
async function withStoreKit<T>(fn: (sk: StoreKitHandle) => Promise<T>): Promise<T> {
  if (!hasStoreKitPlugin()) throw new Error("In-app purchase is not available in this build.");
  const mod = await import("@capgo/native-purchases");
  const sk: StoreKitHandle = { plugin: mod.NativePurchases, subs: mod.PURCHASE_TYPE.SUBS, inapp: mod.PURCHASE_TYPE.INAPP };
  if (!configured) {
    // Finish a transaction only after the server has verified it, so a
    // dropped connection leaves it queued for the next launch instead of
    // lost (see syncUnfinishedTransactions).
    await sk.plugin.configure({ autoFinishTransactions: false });
    configured = true;
  }
  return fn(sk);
}

export function loadIapConfig(): Promise<AppleIapConfig> {
  return api.getAppleIapConfig();
}

// ── Store offer data ─────────────────────────────────────────────────────────

/** What the plan picker may say about a product, taken from the store only. */
export type StoreProductView = {
  productId: string;
  /** The store's own formatted price, e.g. "£5.99". */
  priceString: string;
  price?: number;
  currencyCode?: string;
  /** Set only when the store says this user is eligible for the introductory
   *  free trial. Never inferred. */
  freeTrial: { periodText: string } | null;
};

// INTRO_ELIGIBILITY_STATUS in @capgo/native-purchases: 0 unknown, 1 ineligible, 2 eligible.
const INTRO_ELIGIBLE = 2;
// StoreKit payment mode of an introductory offer: 2 is a free trial.
const PAYMENT_MODE_FREE_TRIAL = 2;

type OfferLike = {
  introductoryPrice?: {
    price?: number;
    paymentMode?: number;
    subscriptionPeriod?: { numberOfUnits?: number; unitString?: string };
  } | null;
  introEligibility?: number;
};

/** "2 weeks" from the store's own period, or null. Singular and plural only. */
export function periodText(period: { numberOfUnits?: number; unitString?: string } | undefined): string | null {
  const n = period?.numberOfUnits;
  const unit = period?.unitString;
  if (typeof n !== "number" || n < 1 || !unit || unit === "unknown") return null;
  return `${n} ${unit}${n === 1 ? "" : "s"}`;
}

/** The introductory free trial the store is offering THIS user, or null. The
 *  trial length is read from the store's offer, never written here: if the
 *  store offers 2 weeks the picker says "2 weeks", if it offers nothing the
 *  picker says nothing. Conservative on purpose: unknown or ineligible
 *  shows no trial, because promising a free trial that is then charged is
 *  the worse error. */
export function describeFreeTrial(product: OfferLike): { periodText: string } | null {
  const offer = product.introductoryPrice;
  if (!offer || product.introEligibility !== INTRO_ELIGIBLE) return null;
  const free = offer.paymentMode === PAYMENT_MODE_FREE_TRIAL || offer.price === 0;
  if (!free) return null;
  const text = periodText(offer.subscriptionPeriod);
  return text ? { periodText: text } : null;
}

export function toProductView(product: Pick<Product, "identifier" | "priceString"> & Partial<Pick<Product, "price" | "currencyCode">> & OfferLike): StoreProductView {
  return { productId: product.identifier, priceString: product.priceString, freeTrial: describeFreeTrial(product),
    ...(typeof product.price === "number" && product.currencyCode ? { price: product.price, currencyCode: product.currencyCode } : {}) };
}

/** Loads the given store products by id. Returns plain views keyed by id. */
export async function loadStoreProducts(productIds: string[]): Promise<Record<string, StoreProductView>> {
  if (productIds.length === 0) return {};
  return withStoreKit(async ({ plugin, subs }) => {
    const { products } = await plugin.getProducts({ productIdentifiers: productIds, productType: subs });
    const out: Record<string, StoreProductView> = {};
    for (const p of products) out[p.identifier] = toProductView(p);
    return out;
  });
}

/** C38: loads the consumable Penny pack products (one-time, INAPP) by id. */
export async function loadStorePackProducts(productIds: string[]): Promise<Record<string, StoreProductView>> {
  if (productIds.length === 0) return {};
  return withStoreKit(async ({ plugin, inapp }) => {
    const { products } = await plugin.getProducts({ productIdentifiers: productIds, productType: inapp });
    const out: Record<string, StoreProductView> = {};
    for (const p of products) out[p.identifier] = toProductView(p);
    return out;
  });
}

// ── Purchase, restore, manage ────────────────────────────────────────────────

export const PURCHASE_FAILED_MESSAGE = "The purchase did not go through. You have not been charged.";
/** The connection dropped (or our server faulted) after Apple took the
 *  purchase: the transaction stays queued and syncUnfinishedTransactions
 *  sends it again, so "shortly" is true here and only here. */
export const PURCHASE_RECORDED_MESSAGE = "Your purchase is recorded with Apple and will show here shortly.";
/** C46: our server ANSWERED and declined to record the purchase (it replaced
 *  "will show here shortly", which was untrue for a decline: nothing was
 *  going to appear). Apple holds the purchase, and an active subscription is
 *  never charged for twice, so buying again is not needed; Restore purchases
 *  asks the server again. No promise about money. */
export const PURCHASE_NOT_RECORDED_MESSAGE =
  "We couldn't record this purchase on your account. Apple has it, so you do not need to buy it again. Try Restore purchases in a moment.";
/** C48: the server's 403 code when the Apple ID's subscription belongs to a
 *  different Sorted account (backend/app/routers/billing.py). */
export const APPLE_ACCOUNT_MISMATCH_CODE = "APPLE_ACCOUNT_MISMATCH";

/** C48: the plain explanation of an account mismatch. `ownerHint` is the
 *  server's masked hint ("k•••@g•••.com"), the only thing ever known about the
 *  other account. Restore purchases is deliberately not suggested: it can
 *  never fix this, because the subscription belongs to the other account. No
 *  promise about money. */
export function accountMismatchMessage(ownerHint?: string | null): string {
  const who = ownerHint ? ` (${ownerHint})` : "";
  return `This Apple ID's Sorted subscription belongs to another Sorted account${who}. Sign in with that account to use it, or manage or cancel it in iPhone Settings.`;
}

/** A refunded consumable pack: terminal, nothing to restore. */
export const PURCHASE_REFUNDED_MESSAGE = "Apple has refunded this purchase, so there is nothing to record.";

/** An HTTP answer from our server that says no (400 failed verification, 403
 *  another account's purchase). A thrown error without such a status is a
 *  dropped connection or a server fault, which is retried and so is "shortly". */
function isServerDecline(err: unknown): boolean {
  const status = (err as { status?: unknown } | null)?.status;
  return status === 400 || status === 403;
}
export type PurchaseOutcome =
  | { ok: true }
  | { ok: false; cancelled: boolean; message: string; accountMismatch?: boolean };

/** C48: the owner hint of a mismatch refusal, or undefined when `err` is not
 *  one. A 403 with the server's APPLE_ACCOUNT_MISMATCH code; the hint is null
 *  when the server could not name the owner. */
export function accountMismatchOf(err: unknown): { ownerHint: string | null } | undefined {
  const e = err as { status?: unknown; detail?: { code?: unknown; owner_hint?: unknown } | null } | null;
  if (e?.status !== 403 || e.detail?.code !== APPLE_ACCOUNT_MISMATCH_CODE) return undefined;
  return { ownerHint: typeof e.detail.owner_hint === "string" ? e.detail.owner_hint : null };
}

function isCancellation(err: unknown): boolean {
  const text = err instanceof Error ? err.message : String(err ?? "");
  return /cancel/i.test(text);
}

/** COUPLING: this exact string is the backend's reason for a refunded pack,
 *  backend/app/services/apple_billing.py (`"reason": "transaction was
 *  refunded"`, in the pack branch near line 424). If the backend wording
 *  changes, change this too, or refunded packs stay queued. */
export const PACK_REFUNDED_REASON = "transaction was refunded";

type VerifyOutcome = "applied" | "refunded" | "declined" | "mismatch";
type VerifyResult = { outcome: VerifyOutcome; ownerHint?: string | null };

/** Posts the signed transaction to the server and finishes it ONLY when the
 *  server accepted it (C46). Used by the purchase, Restore purchases and
 *  syncUnfinishedTransactions, so a stuck transaction recovers through the
 *  same server call and finish on every path. Throws when the server cannot
 *  be reached. */
async function verifyOutcome(sk: StoreKitHandle, tx: Pick<Transaction, "jwsRepresentation" | "transactionId">): Promise<VerifyResult> {
  if (!tx.jwsRepresentation) return { outcome: "declined" };
  let res;
  try {
    res = await api.verifyAppleTransaction(tx.jwsRepresentation);
  } catch (err) {
    // C48: the server said, finally, that this subscription belongs to another
    // Sorted account. Unlike every other decline this one is FINISHED: the
    // answer will never change for this transaction (restore cannot fix it),
    // the owning account already holds the entitlement, and leaving it queued
    // would re-post it on every launch and make StoreKit skip the purchase
    // sheet. Finishing only clears Apple's local queue; it does not touch the
    // subscription, and nothing is granted to this account.
    const mismatch = accountMismatchOf(err);
    if (!mismatch) throw err;
    try {
      await sk.plugin.finishTransaction({ transactionId: tx.transactionId });
    } catch {
      /* already finished */
    }
    return { outcome: "mismatch", ownerHint: mismatch.ownerHint };
  }
  // Finish only once the server has actually applied it; an unhandled answer
  // leaves the transaction queued for syncUnfinishedTransactions. The one
  // exception is a refunded pack, which is terminal: finish it so it is not
  // re-posted on every launch, but still report not-applied (false).
  if (res.ok && !res.handled && res.reason === PACK_REFUNDED_REASON) {
    try {
      await sk.plugin.finishTransaction({ transactionId: tx.transactionId });
    } catch {
      /* already finished */
    }
    return { outcome: "refunded" };
  }
  if (!res.ok || !res.handled) return { outcome: "declined" };
  try {
    await sk.plugin.finishTransaction({ transactionId: tx.transactionId });
  } catch {
    /* already finished: the server has the entitlement either way */
  }
  return { outcome: "applied" };
}

async function verifyAndFinish(sk: StoreKitHandle, tx: Pick<Transaction, "jwsRepresentation" | "transactionId">): Promise<boolean> {
  return (await verifyOutcome(sk, tx)).outcome === "applied";
}

/** The copy for a purchase whose verification did not apply. */
function notAppliedOutcome(result: VerifyResult): PurchaseOutcome {
  if (result.outcome === "mismatch") {
    return { ok: false, cancelled: false, message: accountMismatchMessage(result.ownerHint), accountMismatch: true };
  }
  return { ok: false, cancelled: false, message: result.outcome === "refunded" ? PURCHASE_REFUNDED_MESSAGE : PURCHASE_NOT_RECORDED_MESSAGE };
}

/** C48: before the purchase sheet opens, is this Apple ID already holding an
 *  active Sorted subscription that carries ANOTHER account's appAccountToken?
 *  Apple allows one subscription per Apple ID per group, so buying would only
 *  return that transaction and the server would refuse it. Each such current
 *  entitlement goes through the existing verify route (Apple's signed
 *  transaction, so no token lookup endpoint exists to probe): the server's
 *  APPLE_ACCOUNT_MISMATCH answer carries the masked owner hint. Anything
 *  else, including an unreachable server, lets the purchase proceed, because
 *  the post-purchase check still refuses it. Nothing is finished here. */
export async function findForeignEntitlement(sk: StoreKitHandle, config: AppleIapConfig): Promise<{ ownerHint: string | null; unverified?: boolean } | null> {
  const mine = (config.app_account_token ?? "").toLowerCase();
  let purchases: Transaction[];
  try {
    ({ purchases } = await sk.plugin.getPurchases({ productType: sk.subs, onlyCurrentEntitlements: true }));
  } catch {
    // B64: fail closed. A crossgrade of another Sorted account's plan is
    // refused after the money has moved, so when we cannot look, we do not
    // open the sheet.
    return { ownerHint: null, unverified: true };
  }
  for (const tx of purchases) {
    if (!tx.appAccountToken || tx.appAccountToken.toLowerCase() === mine || !tx.jwsRepresentation) continue;
    try {
      await api.verifyAppleTransaction(tx.jwsRepresentation);
    } catch (err) {
      const mismatch = accountMismatchOf(err);
      if (mismatch) return mismatch;
      return { ownerHint: null, unverified: true };
    }
  }
  return null;
}

/** B64: shown when the pre-purchase account check could not be completed.
 *  Nothing has been charged and nothing has started. */
export const STORE_CHECK_FAILED_MESSAGE =
  "We could not check this Apple ID just now, so the purchase has not started. Please try again in a moment.";

/** The copy for a failure AFTER Apple took the purchase. */
function chargedFailureMessage(err: unknown): string {
  return isServerDecline(err) ? PURCHASE_NOT_RECORDED_MESSAGE : PURCHASE_RECORDED_MESSAGE;
}

/** Buys one subscription product, carrying the user's appAccountToken, then
 *  has the server verify the signed transaction. The server, not this
 *  function, decides what the user is entitled to. */
export async function purchaseSubscription(productKey: string, config: AppleIapConfig): Promise<PurchaseOutcome> {
  const productIdentifier = config.products[productKey];
  if (!isOfferedSubscriptionProductKey(productKey) || !config.enabled || !config.app_account_token || !productIdentifier) {
    return { ok: false, cancelled: false, message: "This plan cannot be bought in the app yet." };
  }
  if (!config.purchase_allowed) {
    return { ok: false, cancelled: false, message: config.blocked_message || "You already have a plan." };
  }
  try {
    return await withStoreKit((sk) => executeSubscriptionPurchase(sk, productIdentifier, config));
  } catch (err) {
    if (isCancellation(err)) return { ok: false, cancelled: true, message: "" };
    return { ok: false, cancelled: false, message: PURCHASE_FAILED_MESSAGE };
  }
}

/** The subscription purchase step once the plugin is in hand (exported for
 *  the guard-rail test). Two failure copies. Before Apple completes the
 *  purchase nothing was charged; once Apple has charged and only our server
 *  step fails, the purchase exists and will be picked up, so the user must not
 *  be told they were not charged. C48: an Apple ID that already holds another
 *  Sorted account's subscription is told so BEFORE the sheet opens. */
export async function executeSubscriptionPurchase(sk: StoreKitHandle, productIdentifier: string, config: AppleIapConfig): Promise<PurchaseOutcome> {
  let charged = false;
  try {
    const foreign = await findForeignEntitlement(sk, config);
    if (foreign?.unverified) {
      return { ok: false, cancelled: false, message: STORE_CHECK_FAILED_MESSAGE };
    }
    if (foreign) {
      return { ok: false, cancelled: false, message: accountMismatchMessage(foreign.ownerHint), accountMismatch: true };
    }
    const tx = await sk.plugin.purchaseProduct({
      productIdentifier,
      productType: sk.subs,
      appAccountToken: config.app_account_token as string,
      autoAcknowledgePurchases: false,
    });
    charged = true;
    const result = await verifyOutcome(sk, tx);
    return result.outcome === "applied" ? { ok: true } : notAppliedOutcome(result);
  } catch (err) {
    if (isCancellation(err)) return { ok: false, cancelled: true, message: "" };
    if (charged) return { ok: false, cancelled: false, message: chargedFailureMessage(err) };
    return { ok: false, cancelled: false, message: PURCHASE_FAILED_MESSAGE };
  }
}

/** The purchase step of a Penny pack once the plugin is in hand. Exported so
 *  the guard-rail test can drive it with a fake handle. A pack is a
 *  consumable: the server grants the messages on verify (deduped on the
 *  transaction id) and the transaction is finished only after that. */
export async function executePackPurchase(sk: StoreKitHandle, productIdentifier: string, config: AppleIapConfig): Promise<PurchaseOutcome> {
  let charged = false;
  try {
    const tx = await sk.plugin.purchaseProduct({
      productIdentifier,
      productType: sk.inapp,
      appAccountToken: config.app_account_token as string,
      autoAcknowledgePurchases: false,
    });
    charged = true;
    const result = await verifyOutcome(sk, tx);
    return result.outcome === "applied" ? { ok: true } : notAppliedOutcome(result);
  } catch (err) {
    if (!charged && isCancellation(err)) return { ok: false, cancelled: true, message: "" };
    if (charged) return { ok: false, cancelled: false, message: chargedFailureMessage(err) };
    return { ok: false, cancelled: false, message: PURCHASE_FAILED_MESSAGE };
  }
}

/** Buys one Penny pack (a consumable), carrying the user's appAccountToken,
 *  then has the server verify the signed transaction. Refused while
 *  purchase_allowed is false, the same rule as the Play pack flow.
 *
 *  Consumables never appear in current entitlements, so restorePurchases()
 *  (which reads current entitlements) cannot recover a pack. The recovery path
 *  for a pack whose verification was interrupted is
 *  syncUnfinishedTransactions(), which has no product-type filter. */
export async function purchasePack(productKey: string, config: AppleIapConfig): Promise<PurchaseOutcome> {
  const productIdentifier = config.products[productKey];
  if (!config.enabled || !config.app_account_token || !productIdentifier) {
    return { ok: false, cancelled: false, message: "This pack cannot be bought in the app yet." };
  }
  if (!config.purchase_allowed) {
    return { ok: false, cancelled: false, message: config.blocked_message || "Packs cannot be bought right now." };
  }
  try {
    return await withStoreKit((sk) => executePackPurchase(sk, productIdentifier, config));
  } catch (err) {
    if (isCancellation(err)) return { ok: false, cancelled: true, message: "" };
    return { ok: false, cancelled: false, message: PURCHASE_FAILED_MESSAGE };
  }
}

/** Restore purchases: asks the store for this Apple ID's current
 *  subscriptions that carry this user's token and has the server verify each.
 *  Idempotent. */
export type RestoreResult = {
  restored: number;
  failed: number;
  /** C48: set when a purchase belongs to another Sorted account. Shown as its
   *  own explanation, never as "try Restore purchases again". */
  accountMismatch?: { ownerHint: string | null };
};

export async function restorePurchases(config: AppleIapConfig): Promise<RestoreResult> {
  if (!config.enabled || !config.app_account_token) return { restored: 0, failed: 0 };
  return withStoreKit((sk) => executeRestore(sk, config));
}

/** The restore step once the plugin is in hand (exported for the guard-rail
 *  test): every purchase goes to the server, and only the ones it accepts are
 *  finished and counted. */
export async function executeRestore(sk: StoreKitHandle, config: AppleIapConfig): Promise<RestoreResult> {
  await sk.plugin.restorePurchases();
  const { purchases } = await sk.plugin.getPurchases({
    productType: sk.subs,
    appAccountToken: config.app_account_token as string,
    onlyCurrentEntitlements: true,
  });
  let restored = 0;
  let failed = 0;
  let accountMismatch: { ownerHint: string | null } | undefined;
  for (const tx of purchases) {
    try {
      const result = await verifyOutcome(sk, tx);
      if (result.outcome === "applied") restored += 1;
      else if (result.outcome === "mismatch") accountMismatch = { ownerHint: result.ownerHint ?? null };
      else failed += 1;
    } catch {
      failed += 1;
    }
  }
  return accountMismatch ? { restored, failed, accountMismatch } : { restored, failed };
}

/** Transactions StoreKit still has queued because an earlier verification
 *  never completed (dropped connection, app closed mid-purchase). */
export async function syncUnfinishedTransactions(config: AppleIapConfig): Promise<number> {
  if (!config.enabled || !config.app_account_token) return 0;
  return withStoreKit((sk) => executeSync(sk, config));
}

/** The sync step once the plugin is in hand (exported for the guard-rail
 *  test). A queued transaction is posted to the server and finished only if
 *  the server accepts it, so one the server declines stays queued and one it
 *  accepts leaves the queue (C46: an unfinished active subscription makes
 *  StoreKit skip the purchase sheet on the next attempt). */
export async function executeSync(sk: StoreKitHandle, config: AppleIapConfig): Promise<number> {
  const { transactions } = await sk.plugin.getUnfinishedTransactions();
  let synced = 0;
  for (const tx of transactions) {
    if (tx.appAccountToken && tx.appAccountToken.toLowerCase() !== config.app_account_token!.toLowerCase()) continue;
    try {
      if (await verifyAndFinish(sk, tx)) synced += 1;
    } catch {
      /* left queued: tried again next time */
    }
  }
  return synced;
}

/** Opens iOS's own subscription management sheet (change plan, cancel). */
export async function openManageSubscriptions(): Promise<void> {
  await withStoreKit(async ({ plugin }) => {
    await plugin.manageSubscriptions();
  });
}

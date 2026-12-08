// Test-only browser host for B66's real production plan components. It never
// calls a customer endpoint or starts a real checkout/store flow.
import { createRoot } from "react-dom/client";
import { useState } from "react";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { Capacitor } from "@capacitor/core";
import type { SubscriptionBillingPeriod, SubscriptionInfo, SubscriptionPlanChoiceResult, SubscriptionTier } from "@wealth/shared";
import { api } from "@/lib/api";
import PlanPicker from "@/components/PlanPicker";
import TrialPlanChoices from "@/components/TrialPlanChoices";
import YourPlanCard from "@/components/YourPlanCard";
import TrialReminderCard from "@/components/TrialReminderCard";
import AccountLimitPrompt from "@/components/AccountLimitPrompt";
import BankConnectionFlow from "@/components/bank-connect/BankConnectionFlow";
import { b66Fixture } from "./b66-trial-plans";

const params = new URLSearchParams(location.search);
const view = params.get("view") ?? "paywall";
const providerParam = params.get("provider");
const provider: "stripe" | "apple" | "google" = providerParam === "apple" || providerParam === "google" ? providerParam : "stripe";
const plan = (params.get("plan") ?? "standard") as SubscriptionTier;
const trialTier = params.get("trial") === "plus" ? "plus" : "standard";
const billed = (["lite", "standard", "plus"] as string[]).includes(params.get("billed") ?? "") ? params.get("billed") as SubscriptionTier : undefined;
const renewal = (["lite", "standard", "plus", "statements"] as string[]).includes(params.get("renewal") ?? "") ? params.get("renewal") as SubscriptionTier : undefined;
const period: "monthly" | "annual" = params.get("period") === "annual" ? "annual" : "monthly";
const scenario = params.get("scenario") ?? "ready";
const native = provider === "apple" || provider === "google";

const calls = { checkout: 0, choose: 0, purchase: 0, restore: 0, manage: 0, reads: 0 };
Object.assign(window, { b66Calls: calls });

function fresh(active: boolean): SubscriptionInfo {
  const info = b66Fixture({ provider, active, trialTier, billedTier: billed, renewalTier: renewal, period, eligible: view !== "returning", usage: scenario !== "usage-error" });
  if (scenario === "over-cap" && info.trial?.usage) info.trial.usage.accounts = 7;
  if (view === "bank-limit") { info.tier = "lite"; info.billed_tier = "lite"; info.billing_provider = provider; info.has_paid_subscription = true; info.status = "active"; info.trial_eligible = false; if (info.trial) info.trial.eligible = false; }
  if (scenario === "price-error") {
    for (const tier of Object.keys(info.billing_prices_gbp ?? {})) {
      if (info.billing_prices_gbp?.[tier]) info.billing_prices_gbp[tier][period] = Number.NaN;
    }
    if (info.billing_periods) for (const choices of Object.values(info.billing_periods)) for (const choice of choices) if (choice.id === period) choice.total = Number.NaN;
  }
  return info;
}

let server = fresh(view === "trial" || view === "choice" || view === "reminder");
let saveFailed = false;
let readFailsAfterWrite = scenario === "read-error";
let wroteChoice = false;
let requestedChoice: { tier: SubscriptionTier; period: SubscriptionBillingPeriod | null; immediate: boolean } | null = null;
const clone = () => structuredClone(server);

function choiceResult(tier: SubscriptionTier, billingPeriod: SubscriptionBillingPeriod | null): SubscriptionPlanChoiceResult {
  if (provider === "stripe") return { tier, billing_period: billingPeriod, effective_at: "period_end", provider: "stripe" };
  const choice = server.trial?.choices.find(item => item.tier === tier);
  const same = server.trial?.renewal_plan?.tier === tier && server.trial.renewal_plan.billing_period === billingPeriod;
  const immediate = choice?.ends_trial === true;
  return {
    tier, billing_period: billingPeriod, effective_at: "period_end", provider,
    pending_store_confirmation: !same && !immediate,
    store_action: { provider, action: same ? "none" : tier === "statements" ? "cancel_in_store" : provider === "apple" ? immediate ? "upgrade" : "crossgrade" : "manage_subscription", effective_at: immediate ? "now" : "renewal", ends_trial: immediate },
  };
}

function confirmStore() {
  const pending = requestedChoice;
  if (!pending || !server.trial) return;
  const existing = server.trial.choices.find(choice => choice.tier === pending.tier);
  if (!existing) return;
  server.trial.renewal_plan = { tier: pending.tier, billing_period: pending.period, price_gbp: existing.price_gbp, source: "store" };
  if (pending.immediate) { server.tier = pending.tier; server.billed_tier = pending.tier; server.status = "active"; server.trial.active = false; }
  server.cancel_at_period_end = pending.tier === "statements";
  server.trial.pending_store_confirmation = null;
  requestedChoice = null;
}
Object.assign(window, { b66ConfirmStore: confirmStore, b66ResetReadError: () => { readFailsAfterWrite = false; } });

api.getSubscription = async () => {
  calls.reads++;
  if (wroteChoice && readFailsAfterWrite) { readFailsAfterWrite = false; throw Error("Test read failed"); }
  if (scenario === "usage-error" && server.trial?.active && !server.trial.usage) server.trial.usage = { penny_used: 47, penny_limit: trialTier === "plus" ? 300 : 150, accounts: 3 };
  return clone();
};
api.chooseTrialPlan = async (tier, billingPeriod) => {
  calls.choose++;
  wroteChoice = true;
  const result = choiceResult(tier, billingPeriod ?? null);
  if (native) {
    requestedChoice = { tier, period: billingPeriod ?? null, immediate: result.store_action?.ends_trial === true };
    if (server.trial && result.pending_store_confirmation) server.trial.pending_store_confirmation = { tier, billing_period: billingPeriod ?? null, requested_at: "2026-12-20T12:00:00Z" };
    return result;
  }
  if (scenario === "save-error" && !saveFailed) { saveFailed = true; throw Error("Test save failed"); }
  const choice = server.trial?.choices.find(item => item.tier === tier);
  if (server.trial && choice) {
    server.trial.renewal_plan = { tier, billing_period: billingPeriod ?? null, price_gbp: choice.price_gbp, source: "choice" };
    server.cancel_at_period_end = tier === "statements";
  }
  if (scenario === "lost-response" && !saveFailed) { saveFailed = true; throw Error("Response lost after applying"); }
  return result;
};
api.startCheckout = async () => { calls.checkout++; throw Error("Checkout is disabled in this test host."); };
api.openBillingPortal = async () => { calls.manage++; throw Error("Billing management is disabled in this test host."); };
api.selectFreePlan = async () => ({ ok: true, tier: "statements" });
api.getAppleIapConfig = async () => ({ enabled: true, app_account_token: "b66-account-token", purchase_allowed: !server.has_paid_subscription, blocked_reason: null, trial_days: 14, products: productIds() });
api.getPlayBillingConfig = async () => ({ enabled: true, account_id: "b66-account-token", products: productIds(), purchase_blocked: null, subscription_managed_in_play: server.has_paid_subscription });
api.verifyAppleTransaction = async () => ({ ok: true, handled: true, reason: null, tier: null, status: null });
api.verifyPlayPurchase = async () => ({ handled: true });
api.reportPushDiagnostic = async () => ({ ok: true });

function productIds() {
  return Object.fromEntries((["lite", "standard", "plus"] as const).flatMap(tier => ([
    [tier, `b66.${tier}.monthly`], [`${tier}_annual`, `b66.${tier}.annual`],
  ])));
}

const storePrice: Record<string, string> = { lite: "£5.99", standard: "£9.99", plus: "£12.99" };
const annualPrice: Record<string, string> = { lite: "£59.99", standard: "£99.99", plus: "£129.99" };
function nativeProduct(identifier: string) {
  const tier = identifier.includes("plus") ? "plus" : identifier.includes("standard") ? "standard" : "lite";
  const annual = identifier.endsWith("annual");
  const price = annual ? { lite: 59.99, standard: 99.99, plus: 129.99 }[tier] : { lite: 5.99, standard: 9.99, plus: 12.99 }[tier];
  return { identifier: provider === "apple" ? identifier : annual ? "annual" : "monthly", ...(provider === "google" ? { planIdentifier: identifier } : {}), offerToken: "b66-free-trial", priceString: annual ? `£${price}` : storePrice[tier], price, currencyCode: "GBP", introEligibility: 2, introductoryPrice: { price: 0, paymentMode: 2, subscriptionPeriod: { numberOfUnits: 14, unitString: "day" } } };
}

// Use Capacitor's actual proxy transport instead of PlanPicker preview props.
// The native-purchases plugin is registered after this script loads, so these
// bridge methods are read by its ordinary registerPlugin proxy.
Object.assign(Capacitor as object, {
  getPlatform: () => native ? (provider === "apple" ? "ios" : "android") : "web",
  isNativePlatform: () => native,
  PluginHeaders: native ? [{ name: "NativePurchases", methods: ["configure", "getProducts", "getPurchases", "getUnfinishedTransactions", "manageSubscriptions", "purchaseProduct", "finishTransaction"].map(name => ({ name, rtype: "promise" })) }] : [],
  nativePromise: async (plugin: string, method: string, options: { productIdentifiers?: string[]; productIdentifier?: string }) => {
    if (plugin !== "NativePurchases") throw Error("Unexpected test bridge plugin");
    if (method === "configure" || method === "finishTransaction") return {};
    if (method === "getProducts") return { products: scenario === "price-error" ? [] : (options.productIdentifiers ?? []).map(nativeProduct) };
    if (method === "getPurchases" || method === "getUnfinishedTransactions") { calls.restore++; return method === "getPurchases" ? { purchases: [] } : { transactions: [] }; }
    if (method === "manageSubscriptions") { calls.manage++; return {}; }
    if (method === "purchaseProduct") { calls.purchase++; Object.assign(window, { b66LastPurchase: options.productIdentifier }); throw Object.assign(Error("Purchase cancelled in test host"), { code: "USER_CANCELED" }); }
    throw Error(`Unexpected NativePurchases method: ${method}`);
  },
});

const router = { bfcacheId: "b66-browser", push: () => {}, replace: () => {}, refresh: () => {}, back: () => {}, forward: () => {}, prefetch: async () => {} };
const accountPrompt = { kind: "accounts" as const, current_tier: "lite" as const, suggested_tier: "standard" as const, billing_period: period, price_gbp: period === "annual" ? 99.99 : 9.99, suggested_limit: 25, blocking: false as const, dismissible: true as const };

function Host() {
  const [snapshot, setSnapshot] = useState(() => clone());
  const [dismissed, setDismissed] = useState(false);
  const openStore = async (result: SubscriptionPlanChoiceResult) => {
    if (result.store_action && result.store_action.action !== "none") calls.manage++;
  };
  const bank = { id: "b66-bank", name: "Sorted Test Bank", logo: "", health_status: "operational" as const };
  const common = <PlanPicker info={snapshot} context="settings" initialTier={plan} initialPeriod={period} onPlanUpdated={() => setSnapshot(clone())} />;
  return <AppRouterContext.Provider value={router}><main data-b66-production className="mx-auto max-w-[500px] px-5 py-5 text-slate-900 dark:text-slate-100">
    {view === "paywall" || view === "returning" ? common : null}
    {view === "trial" ? <YourPlanCard info={snapshot} onRetry={() => void api.getSubscription().then(setSnapshot)} /> : null}
    {view === "reminder" ? <TrialReminderCard /> : null}
    {view === "choice" ? <TrialPlanChoices info={snapshot} channel={provider === "apple" ? "storekit" : provider === "google" ? "play" : "stripe_web"} initialTier={plan} storePrices={period === "annual" ? annualPrice : storePrice} onOpenStore={openStore} onManageCurrent={native ? async () => { calls.manage++; } : undefined} onUpdated={() => setSnapshot(clone())} /> : null}
    {view === "limit" && !dismissed ? <AccountLimitPrompt prompt={accountPrompt} onSeePlan={() => location.hash = "paywall"} onDismiss={() => setDismissed(true)} busy={false} /> : null}
    {view === "limit" && dismissed ? <p role="status">Prompt dismissed.</p> : null}
    {view === "bank-limit" && !dismissed ? <BankConnectionFlow banks={[bank]} loading={false} loadError={null} connectionError={null} connecting={null} upgradePrompt={accountPrompt} onDismissUpgrade={() => setDismissed(true)} onRetry={() => {}} onConnect={() => {}} onClose={() => setDismissed(true)} preselectName={bank.name} /> : null}
  </main></AppRouterContext.Provider>;
}

document.documentElement.classList.toggle("dark", params.get("mode") === "dark");
document.documentElement.style.colorScheme = params.get("mode") === "dark" ? "dark" : "light";
createRoot(document.getElementById("root")!).render(<Host />);

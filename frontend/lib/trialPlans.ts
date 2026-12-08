import type { SubscriptionBillingPeriod, SubscriptionInfo, SubscriptionPlanChoiceResult, SubscriptionTier, SubscriptionTrialChoice } from "@wealth/shared";

// Finexer approval is separate from the internal UAT MCP testing switch.
// Kevin, 7 December 2026: keep all plan connector copy hidden until approved.
export const CONNECTOR_COPY_APPROVED = false;

export const PLAN_ORDER: SubscriptionTier[] = ["lite", "standard", "plus", "statements"];
export const PLAN_DETAILS = {
  lite: { name: "Lite", lead: "For your main banks, checked daily", penny: 40, accounts: 5, connector: false },
  standard: { name: "Standard", lead: "Ask Penny whenever you need her", penny: 150, accounts: 25, connector: true },
  plus: { name: "Plus", lead: "Every account you've got, no counting", penny: 300, accounts: null, connector: true },
  statements: { name: "Statements", lead: "Statements only, free", penny: 10, accounts: 0, connector: false },
} as const;

export function planMoney(value: number): string {
  return Number.isFinite(value) ? new Intl.NumberFormat("en-GB", { style: "currency", currency: "GBP" }).format(value) : "Price unavailable";
}

export function planDate(value?: string | null): string | null {
  if (!value) return null;
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "Europe/London" }).format(date) : null;
}

export function periodUnit(period?: SubscriptionBillingPeriod | null): string {
  return period === "annual" ? "year" : period === "six_months" ? "6 months" : period === "three_months" ? "3 months" : "month";
}

export function offeredTrialTier(tier: SubscriptionTier): "standard" | "plus" {
  return tier === "plus" ? "plus" : "standard";
}

/** Use store amounts in the same currency. Never compare a web GBP price
 * with a native price string, or parse a localised string as a number. */
export function annualStoreSaving(monthly?: { price?: number; currencyCode?: string }, annual?: { price?: number; currencyCode?: string }): string | null {
  if (!monthly?.currencyCode || monthly.currencyCode !== annual?.currencyCode
    || !Number.isFinite(monthly.price) || !Number.isFinite(annual?.price)
    || (monthly.price ?? 0) <= 0 || (annual?.price ?? 0) <= 0) return null;
  const saving = Math.round(monthly.price! * 100) * 12 - Math.round(annual!.price! * 100);
  if (saving <= 0) return null;
  try { return new Intl.NumberFormat("en-GB", { style: "currency", currency: monthly.currencyCode }).format(saving / 100); }
  catch { return null; }
}

export function trialBenefits(tier: SubscriptionTier): string {
  const plan = PLAN_DETAILS[tier];
  const accounts = plan.accounts === null ? "unlimited connected accounts" : `up to ${plan.accounts} connected accounts`;
  return CONNECTOR_COPY_APPROVED && plan.connector
    ? `${plan.penny} Penny messages, ${accounts} and the assistant connector`
    : `${plan.penny} Penny messages and ${accounts}`;
}

/** Store upgrade timing follows the billed product, not trial entitlement.
 * A native Lite purchase can be entitled to Standard during its trial. */
export function isImmediateTrialChange(info: SubscriptionInfo, choice: SubscriptionTrialChoice): boolean {
  if (choice.tier === "statements") return false;
  if ((info.trial?.provider ?? info.billing_provider) !== "apple") return false;
  const rank: Record<SubscriptionTier, number> = { statements: 0, lite: 1, standard: 2, plus: 3 };
  return choice.ends_trial === true || choice.effective_at === "now"
    || rank[choice.tier] > rank[info.billed_tier ?? info.trial?.tier ?? info.tier];
}

export function trialRenewalSentence(info: SubscriptionInfo): string {
  const trial = info.trial;
  const renewal = trial?.renewal_plan;
  const end = planDate(trial?.ends_at ?? info.trial_ends_at);
  if (info.cancel_at_period_end || renewal?.tier === "statements") {
    return `You'll move to Statements for free ${end ? `on ${end}` : "when your trial ends"}.`;
  }
  if (!renewal || !Number.isFinite(renewal.price_gbp)) return "Your confirmed renewal details are unavailable. Refresh to check them.";
  return `${PLAN_DETAILS[renewal.tier].name} renews automatically ${end ? `on ${end}` : "when your trial ends"} at ${planMoney(renewal.price_gbp)} per ${periodUnit(renewal.billing_period)}, unless you change or cancel it.`;
}

export function renewalMatches(info: SubscriptionInfo, choice: Pick<SubscriptionTrialChoice, "tier" | "billing_period">): boolean {
  if (choice.tier === "statements") return info.cancel_at_period_end === true || info.trial?.renewal_plan?.tier === "statements";
  const renewal = info.trial?.renewal_plan;
  if (info.trial?.active && renewal) return renewal.tier === choice.tier && renewal.billing_period === choice.billing_period;
  // An Apple upgrade can end the trial. Only the fresh subscription, never
  // the successful handoff, is proof that the paid tier has taken effect.
  return info.status === "active" && info.has_paid_subscription === true
    && (info.billed_tier ?? info.tier) === choice.tier && info.billing_period === choice.billing_period;
}

/** A lost write response can still be a successful change. Always read back.
 * A store management sheet closing is never evidence of a saved renewal. */
export async function saveTrialPlanChoice(choice: SubscriptionTrialChoice, ports: {
  choose: (tier: SubscriptionTier, period: SubscriptionBillingPeriod | null) => Promise<SubscriptionPlanChoiceResult>;
  refresh: () => Promise<SubscriptionInfo>;
  openStore: (result: SubscriptionPlanChoiceResult) => Promise<void>;
}): Promise<{ kind: "confirmed" | "pending" | "rejected" | "unknown"; info?: SubscriptionInfo; storeOpenFailed?: boolean }> {
  let result: SubscriptionPlanChoiceResult | undefined;
  let storeOpenFailed = false;
  try { result = await ports.choose(choice.tier, choice.billing_period); } catch { /* read back before deciding */ }
  if (result?.store_action && result.store_action.action !== "none") {
    try { await ports.openStore(result); } catch { storeOpenFailed = true; }
  }
  let info: SubscriptionInfo;
  try { info = await ports.refresh(); } catch { return { kind: "unknown", storeOpenFailed }; }
  if (renewalMatches(info, choice)) return { kind: "confirmed", info };
  return { kind: result?.store_action && result.store_action.action !== "none" ? "pending" : "rejected", info, storeOpenFailed };
}

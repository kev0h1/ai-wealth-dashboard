// B66 approval preview only. Fictional B65-shaped subscription data, never
// imported by production. Prices are GBP pence so yearly savings reconcile.
export type Tier = "lite" | "standard" | "plus" | "statements";
export type Period = "monthly" | "annual";
export type Platform = "web" | "ios" | "android";
export type Screen = "paywall" | "returning" | "trial" | "choice" | "limit";
export type Scenario = "ready" | "over-cap" | "unavailable" | "save-error";
export type RenewalSource = "checkout" | "choice" | "default";
export type TrialTier = "standard" | "plus";

// Kevin, 7 December 2026: no connector claims until Finexer approves it.
// The UAT connector testing flag does not grant that approval. Keep this
// default off, including on UAT, and carry the restriction into production.
export const CONNECTOR_APPROVED = false;

export const PLANS = [
  { id: "lite", name: "Lite", lead: "For your main banks, checked daily", penny: 40, accounts: 5, connector: false, monthly: 599, annual: 5999 },
  { id: "standard", name: "Standard", lead: "Ask Penny whenever you need her", penny: 150, accounts: 25, connector: true, monthly: 999, annual: 9999 },
  { id: "plus", name: "Plus", lead: "Every account you've got, no counting", penny: 300, accounts: null, connector: true, monthly: 1299, annual: 12999 },
  { id: "statements", name: "Statements", lead: "Statements only, free", penny: 10, accounts: 0, connector: false, monthly: 0, annual: 0 },
] as const;

export function planFor(tier: Tier) { return PLANS.find(plan => plan.id === tier)!; }
export function money(pence: number) {
  return new Intl.NumberFormat("en-GB", { style: "currency", currency: "GBP" }).format(pence / 100);
}
export function price(tier: Tier, period: Period) { return money(planFor(tier)[period]); }
export function saving(tier: Tier) { const plan = planFor(tier); return money(plan.monthly * 12 - plan.annual); }
export function unit(period: Period) { return period === "annual" ? "year" : "month"; }
export function shortUnit(period: Period) { return period === "annual" ? "yr" : "mo"; }
export function date(iso: string) {
  return new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "Europe/London" }).format(new Date(iso));
}
export function manageWhere(platform: Platform) {
  return platform === "ios" ? "the App Store" : platform === "android" ? "Google Play" : "Settings, Your plan";
}
export function trialForPick(tier: Tier): TrialTier { return tier === "plus" ? "plus" : "standard"; }
export function trialBenefits(tier: TrialTier) {
  const plan = planFor(tier);
  const accounts = plan.accounts === null ? "unlimited connected accounts" : `up to ${plan.accounts} connected accounts`;
  return CONNECTOR_APPROVED && plan.connector
    ? `${plan.penny} Penny messages, ${accounts} and the assistant connector`
    : `${plan.penny} Penny messages and ${accounts}`;
}
export function trialCopy(tier: Tier, period: Period) {
  const suffix = shortUnit(period);
  return `Try ${planFor(trialForPick(tier)).name} free for 14 days, then ${planFor(tier).name} at ${price(tier, period)}/${suffix}. Change your renewal plan, or cancel, before your trial ends.`;
}

export function trialFixture(screen: Screen, period: Period, scenario: Scenario, platform: Platform, renewalTier: Tier, source: RenewalSource, trialTier: TrialTier) {
  // Your plan and its choice screen are the same existing subscription.
  const ends = "2026-12-08T12:00:00Z";
  return {
    active: true, eligible: false, tier: trialTier,
    provider: platform === "ios" ? "apple" : platform === "android" ? "google" : "stripe",
    days_left: 2, ends_at: ends,
    usage: scenario === "unavailable" ? null : { penny_used: 47, penny_limit: planFor(trialTier).penny, accounts: scenario === "over-cap" ? 7 : 3 },
    reminder_due: screen === "choice", reminder_sent_at: null,
    choice: source === "choice" ? { tier: renewalTier, billing_period: renewalTier === "statements" ? null : period, source } : null,
    renewal_plan: { tier: renewalTier, billing_period: renewalTier === "statements" ? null : period, price_gbp: planFor(renewalTier)[period] / 100, source },
    choices: PLANS.map(plan => ({
      tier: plan.id, billing_period: plan.id === "statements" ? null : period,
      price_gbp: plan[period] / 100, default: plan.id === "standard",
      effective_at: plan.id === "statements" ? "period_end" : platform === "ios" && trialTier === "standard" && plan.id === "plus" ? "now" : "renewal",
      ends_trial: platform === "ios" && trialTier === "standard" && plan.id === "plus",
      ...(plan.id === "statements" ? { action: "cancel_at_period_end" } : {
        max_accounts: plan.accounts, penny_messages_per_month: plan.penny, connector: plan.connector,
      }),
    })),
  };
}

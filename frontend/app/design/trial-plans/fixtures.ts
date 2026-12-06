// B66 approval preview only. Fictional B65-shaped subscription data, never
// imported by production. Prices are GBP pence so yearly savings reconcile.
export type Tier = "lite" | "standard" | "plus" | "statements";
export type Period = "monthly" | "annual";
export type Platform = "web" | "ios" | "android";
export type Screen = "paywall" | "returning" | "trial" | "choice" | "limit";
export type Scenario = "ready" | "over-cap" | "unavailable" | "save-error";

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
export function trialCopy(period: Period) {
  const suffix = shortUnit(period);
  const otherSuffix = period === "annual" ? "/yr" : "";
  return `Try Standard free for 14 days, then ${price("standard", period)}/${suffix}. Switch to Lite (${price("lite", period)}${otherSuffix}) or Plus (${price("plus", period)}${otherSuffix}), or cancel, any time before then.`;
}

export function trialFixture(screen: Screen, period: Period, scenario: Scenario, platform: Platform) {
  // Your plan and its choice screen are the same existing subscription.
  const ends = "2026-12-08T12:00:00Z";
  return {
    active: true, eligible: false, tier: "standard" as const,
    provider: platform === "ios" ? "apple" : platform === "android" ? "google" : "stripe",
    days_left: 2, ends_at: ends,
    usage: scenario === "unavailable" ? null : { penny_used: 47, penny_limit: 150, accounts: scenario === "over-cap" ? 7 : 3 },
    reminder_due: screen === "choice", choice: null,
    choices: PLANS.map(plan => ({
      tier: plan.id, billing_period: plan.id === "statements" ? null : period,
      price_gbp: plan[period] / 100, default: plan.id === "standard",
      effective_at: plan.id === "statements" ? "period_end" : "renewal",
    })),
  };
}

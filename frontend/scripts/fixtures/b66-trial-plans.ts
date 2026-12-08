// Test-only, independently specified B65/B69 facts. Never production data.
import type { SubscriptionBillingPeriod, SubscriptionInfo, SubscriptionTier } from "@wealth/shared";
import { planFixture } from "./g296-settings";

const facts = {
  statements: { monthly: 0, annual: 0, penny: 10, accounts: 0 },
  lite: { monthly: 5.99, annual: 59.99, penny: 40, accounts: 5 },
  standard: { monthly: 9.99, annual: 99.99, penny: 150, accounts: 25 },
  plus: { monthly: 12.99, annual: 129.99, penny: 300, accounts: null },
};
const tiers: SubscriptionTier[] = ["lite", "standard", "plus", "statements"];

export function b66Fixture({ provider = "stripe", active = true, trialTier = "standard", billedTier, renewalTier, period = "monthly", eligible = true, usage = true }: {
  provider?: "stripe" | "apple" | "google";
  active?: boolean;
  trialTier?: "standard" | "plus";
  billedTier?: SubscriptionTier;
  renewalTier?: SubscriptionTier;
  period?: "monthly" | "annual";
  eligible?: boolean;
  usage?: boolean;
} = {}): SubscriptionInfo {
  const billed = billedTier ?? trialTier;
  const renewal = renewalTier ?? billed;
  const info = planFixture(active ? "trial" : "free", provider === "apple" ? "ios" : provider === "google" ? "android" : "web")!;
  return {
    ...info, tier: active ? trialTier : "statements", billed_tier: active ? billed : "statements",
    billing_provider: active ? provider : null, billing_period: period,
    has_paid_subscription: active, status: active ? "trialing" : "active", trial_eligible: active ? false : eligible,
    billing_live: true, billing_channels: { stripe_web: true, apple: true, google: true },
    trial_days: 14, trial_periods: ["monthly", "annual"], trial_charge_on: "2026-12-22",
    cancel_at_period_end: active && renewal === "statements",
    billing_periods: Object.fromEntries(tiers.map(tier => [tier, (["monthly", "annual"] as const).map(id => ({
      id, label: id === "annual" ? "Yearly" : "Monthly", months: id === "annual" ? 12 : 1,
      total: facts[tier][id], saving_gbp: id === "annual" ? Math.round((facts[tier].monthly * 12 - facts[tier].annual) * 100) / 100 : 0,
      per_month_gbp: id === "annual" ? facts[tier].annual / 12 : facts[tier].monthly,
    }))])),
    trial: {
      active, eligible: active ? false : eligible, tier: active ? trialTier : "standard",
      provider, days_left: active ? 2 : null, ends_at: active ? "2026-12-22T12:00:00Z" : null,
      choice: null, reminder_due: active, reminder_sent_at: null,
      usage: active && usage ? { penny_used: 47, penny_limit: facts[trialTier].penny, accounts: 3 } : null,
      renewal_plan: active ? { tier: renewal, billing_period: renewal === "statements" ? null : period, price_gbp: facts[renewal][period], source: provider === "stripe" ? "checkout" : "purchase" } : undefined,
      pending_store_confirmation: null,
      choices: active ? tiers.map(tier => {
        const immediate = provider === "apple" && tier !== "statements" && tiers.indexOf(tier) > tiers.indexOf(billed);
        return { tier, billing_period: tier === "statements" ? null : period as SubscriptionBillingPeriod,
          price_gbp: facts[tier][period], default: tier === "standard", effective_at: tier === "statements" ? "period_end" : immediate ? "now" : "renewal", ends_trial: immediate,
          max_accounts: facts[tier].accounts, penny_messages_per_month: facts[tier].penny, connector: tier === "standard" || tier === "plus" };
      }) : [],
    },
  };
}

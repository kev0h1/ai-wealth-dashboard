import type { SubscriptionBillingPeriod, SubscriptionTier } from "@wealth/shared";

export type AccountUpgradePrompt = {
  kind: "accounts";
  current_tier: SubscriptionTier;
  suggested_tier: Exclude<SubscriptionTier, "statements">;
  billing_period: SubscriptionBillingPeriod;
  price_gbp: number;
  suggested_limit: number | null;
  blocking: false;
  dismissible: true;
};

/** Only the structured, non-blocking account-limit offer is an upsell.
 * Provider failures and missing/malformed prices remain ordinary errors. */
export function accountUpgradePrompt(detail: unknown): AccountUpgradePrompt | null {
  if (!detail || typeof detail !== "object" || (detail as { code?: string }).code !== "CONNECTION_LIMIT_REACHED") return null;
  const prompt = (detail as { upgrade_prompt?: Partial<AccountUpgradePrompt> }).upgrade_prompt;
  if (!prompt || prompt.kind !== "accounts" || prompt.blocking !== false || prompt.dismissible !== true
    || !["statements", "lite", "standard", "plus"].includes(prompt.current_tier ?? "")
    || !["lite", "standard", "plus"].includes(prompt.suggested_tier ?? "")
    || !["monthly", "annual"].includes(prompt.billing_period ?? "")
    || typeof prompt.price_gbp !== "number" || !Number.isFinite(prompt.price_gbp) || prompt.price_gbp <= 0
    || !(prompt.suggested_limit === null || (typeof prompt.suggested_limit === "number" && Number.isInteger(prompt.suggested_limit) && prompt.suggested_limit > 0))) return null;
  return prompt as AccountUpgradePrompt;
}

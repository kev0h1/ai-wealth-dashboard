import type { SubscriptionBillingPeriod } from "@wealth/shared";

// Purchase choices are narrower than historical subscription periods. Keep
// legacy periods available for account readings and purchase restoration.
export type OfferedBillingPeriod = Extract<SubscriptionBillingPeriod, "monthly" | "annual">;

export function isOfferedBillingPeriod(period: string | null | undefined): period is OfferedBillingPeriod {
  return period === "monthly" || period === "annual";
}

export function isOfferedSubscriptionProductKey(key: string): boolean {
  return /^(lite|standard|plus)(?:_annual)?$/.test(key);
}

// Product ids still come from the server. An older config may also carry
// retired subscriptions and Penny packs, neither of which belongs in this
// subscription product request. Restore uses the store's purchases instead.
export function offeredSubscriptionProductIds(products: Record<string, string> = {}): string[] {
  return Object.entries(products)
    .filter(([key]) => isOfferedSubscriptionProductKey(key))
    .map(([, id]) => id);
}

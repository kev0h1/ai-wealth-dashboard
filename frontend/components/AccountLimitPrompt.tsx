"use client";

import type { AccountUpgradePrompt } from "@/lib/subscriptionUpgrade";
import { PLAN_DETAILS, periodUnit, planMoney } from "@/lib/trialPlans";

/** A limit stops the new connection, never the rest of the money view. */
export default function AccountLimitPrompt({ prompt, onSeePlan, onDismiss, busy = false }: {
  prompt: AccountUpgradePrompt;
  onSeePlan: () => void;
  onDismiss: () => void;
  busy?: boolean;
}) {
  const next = PLAN_DETAILS[prompt.suggested_tier];
  const button = "min-h-11 touch-manipulation rounded-xl px-4 py-2.5 text-sm font-semibold transition-colors hover:opacity-80 active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 disabled:opacity-60 dark:focus-visible:ring-offset-slate-800 motion-reduce:transition-none";
  return <section className="space-y-3" data-account-limit-prompt aria-label="More connected accounts">
    <h3 className="text-base font-bold text-slate-900 dark:text-slate-100">Need another account?</h3>
    <p className="text-sm leading-6 text-slate-600 dark:text-slate-300">{next.name} has {next.penny} Penny messages a month and {prompt.suggested_limit === null ? "unlimited connected accounts" : `up to ${prompt.suggested_limit} connected accounts`} for <span className="money tabular-nums whitespace-nowrap">{planMoney(prompt.price_gbp)}</span> per {periodUnit(prompt.billing_period)}. Your existing data stays available while you decide.</p>
    <div className="flex flex-wrap gap-2"><button type="button" className={`${button} bg-indigo-600 text-white`} onClick={onSeePlan} disabled={busy}>{busy ? "Loading plan…" : `See ${next.name}`}</button><button type="button" className={`${button} border border-slate-300 text-slate-700 dark:border-slate-500 dark:text-slate-200`} onClick={onDismiss} disabled={busy}>Not now</button></div>
  </section>;
}

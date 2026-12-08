"use client";

import type { SubscriptionInfo } from "@/lib/api";
import { PLAN_DETAILS, planDate, trialRenewalSentence } from "@/lib/trialPlans";

function MoneyCopy({ text }: { text: string }) {
  return <>{text.split(/(£[\d,]+(?:\.\d+)?)/g).map((part, index) => part.startsWith("£") ? <span key={index} className="money tabular-nums whitespace-nowrap">{part}</span> : part)}</>;
}

function wholeNumber(value: number | null | undefined): string | null {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 ? String(value) : null;
}

export default function TrialPlanSummary({
  info,
  onChoose,
  onRetry,
  retrying = false,
}: {
  info: SubscriptionInfo;
  onChoose?: () => void;
  onRetry?: () => void;
  retrying?: boolean;
}) {
  const trial = info.trial;

  if (!trial?.active) return null;

  const plan = PLAN_DETAILS[trial.tier];
  const daysLeft = wholeNumber(trial.days_left);
  const endDate = planDate(trial.ends_at);
  const usage = trial.usage;
  const used = wholeNumber(usage?.penny_used);
  const limit = wholeNumber(usage?.penny_limit);
  const accounts = wholeNumber(usage?.accounts);
  const hasUsage = used !== null && limit !== null && accounts !== null;
  const renewalCancelled = info.cancel_at_period_end || trial.renewal_plan?.tier === "statements";

  return <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-700 dark:bg-slate-800 dark:shadow-none" aria-label={`Your ${plan.name} trial`} data-trial-card data-trial-tier={trial.tier}>
    <div data-divider="trial-identity"><div data-divider-content className="space-y-2">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="text-base font-bold text-slate-900 dark:text-slate-100">{plan.name} trial</h2>
      {daysLeft !== null && <span className="text-xs text-slate-600 dark:text-slate-300">{daysLeft === "0" ? "Ends today" : `${daysLeft} ${daysLeft === "1" ? "day" : "days"} left`}</span>}
    </div>
    <p className="text-sm text-slate-600 dark:text-slate-300">{endDate ? <>Free until {endDate}.</> : "Your trial end date is unavailable."}</p>
    </div></div>

    <div className="mt-4 border-y border-slate-200 py-4 dark:border-slate-600" data-divider="usage">
      <div className="space-y-2" data-divider-content aria-live="polite" aria-atomic="true">
        {hasUsage ? <>
          <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">You&apos;ve used {used} of {limit} Penny messages</p>
          <p className="text-sm text-slate-600 dark:text-slate-300">{accounts} {accounts === "1" ? "account" : "accounts"} connected</p>
        </> : <>
          <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">Your usage is unavailable</p>
          <p className="text-sm leading-6 text-slate-600 dark:text-slate-300">Your {plan.name} trial is still active. Try loading your usage again.</p>
          {onRetry && <button type="button" onClick={onRetry} disabled={retrying} className="min-h-11 touch-manipulation rounded-xl border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-700 transition-colors hover:bg-slate-50 active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 disabled:cursor-wait disabled:opacity-60 dark:border-slate-500 dark:text-slate-200 dark:hover:bg-slate-700/50 dark:focus-visible:ring-offset-slate-800 motion-reduce:transition-none">{retrying ? "Loading usage…" : "Retry usage"}</button>}
        </>}
      </div>
    </div>

    <div className="pt-4">
      <div className="space-y-1" data-divider-content>
        <p className="text-sm font-semibold text-slate-900 dark:text-slate-100" data-renewal-heading>{renewalCancelled ? "Renewal cancelled" : trial.renewal_plan ? `${PLAN_DETAILS[trial.renewal_plan.tier].name} after your trial` : "Your confirmed renewal"}</p>
        <p className="text-sm leading-6 text-slate-600 dark:text-slate-300" data-renewal-copy><MoneyCopy text={trialRenewalSentence(info)} /></p>
      </div>
    </div>

    {trial.pending_store_confirmation && <p className="mt-4 border-t border-slate-200 pt-4 text-sm leading-6 text-slate-600 dark:border-slate-600 dark:text-slate-300">Your change is awaiting store confirmation. Your saved renewal stays in place until it is confirmed.</p>}
    {onChoose && <button type="button" onClick={onChoose} className="mt-4 flex min-h-11 w-full touch-manipulation items-center justify-center rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-indigo-700 active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 dark:focus-visible:ring-offset-slate-800 motion-reduce:transition-none">Choose your next plan</button>}
  </section>;
}

"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { usePennyUsage } from "@/components/PennySheetProvider";
import { api } from "@/lib/api";
import type { SubscriptionInfo } from "@wealth/shared";
import { trialRenewalSentence } from "@/lib/trialPlans";

/** B65's day-12 in-app reminder is a read of server state, never a send or
 * trial mutation on page load. The worker owns notifications and email. */
export default function TrialReminderCard() {
  const { info: sharedInfo } = usePennyUsage();
  const [info, setInfo] = useState<SubscriptionInfo | null>(null);
  const seenShared = useRef(sharedInfo);
  const revision = useRef(0);
  // Penny's shared usage starts loading only when Penny opens. The day-12
  // reminder must also work for someone who has never opened that sheet.
  useEffect(() => {
    let live = true;
    const generation = revision.current;
    void api.getSubscription().then(next => { if (live && generation === revision.current) setInfo(next); }).catch(() => { /* An unavailable read never invents a trial reminder. */ });
    return () => { live = false; };
  }, []);
  // Later Penny reads update the count. An older startup read cannot replace
  // a newer shared snapshot after a message or plan change.
  useEffect(() => {
    if (sharedInfo !== seenShared.current) { seenShared.current = sharedInfo; revision.current++; setInfo(sharedInfo); }
  }, [sharedInfo]);
  const trial = info?.trial;
  if (!info || !trial?.active || !trial.reminder_due) return null;
  const end = trial.ends_at ? Date.parse(trial.ends_at) : Number.NaN;
  if (Number.isFinite(end) && end <= Date.now()) return null;
  const used = trial.usage;
  const usageReady = used && Number.isFinite(used.penny_used) && typeof used.penny_limit === "number" && Number.isFinite(used.penny_limit);
  return <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm dark:border-slate-700 dark:bg-slate-800 dark:shadow-none" aria-label="Your trial renewal">
    <h2 className="text-base font-bold text-slate-900 dark:text-slate-100">{trial.days_left === 0 ? "Your trial ends today" : trial.days_left === 1 ? "Your trial ends tomorrow" : typeof trial.days_left === "number" ? `Your trial ends in ${trial.days_left} days` : "Your trial ends soon"}</h2>
    {usageReady && <p className="mt-2 text-sm text-slate-700 dark:text-slate-200">You've used {used.penny_used} of {used.penny_limit} Penny messages.</p>}
    <p className="mt-2 text-sm leading-6 text-slate-600 dark:text-slate-300">{trialRenewalSentence(info).split(/(£[\d,]+(?:\.\d+)?)/g).map((part, index) => part.startsWith("£") ? <span key={index} className="money tabular-nums whitespace-nowrap">{part}</span> : part)}</p>
    <Link href="/settings?plans=1" className="mt-3 flex min-h-11 w-full items-center justify-center rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-indigo-700 active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 motion-reduce:transition-none">Choose what happens next</Link>
  </section>;
}

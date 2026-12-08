"use client";

import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import type { SubscriptionInfo, SubscriptionPlanChoiceResult, SubscriptionTier } from "@wealth/shared";
import { api } from "@/lib/api";
import { SheetFrame } from "@/components/SheetFrame";
import TrialPlanSummary from "@/components/TrialPlanSummary";
import { CONNECTOR_COPY_APPROVED, PLAN_DETAILS, isImmediateTrialChange, periodUnit, planDate, planMoney, saveTrialPlanChoice, trialRenewalSentence } from "@/lib/trialPlans";

const button = "min-h-11 touch-manipulation rounded-xl px-4 py-2.5 text-sm font-semibold transition-colors hover:opacity-80 active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 dark:focus-visible:ring-offset-slate-900 motion-reduce:transition-none disabled:cursor-not-allowed disabled:opacity-60";
const primary = `${button} w-full bg-indigo-600 text-white`;
const muted = "text-slate-600 dark:text-slate-300";

function MoneyCopy({ text }: { text: string }) {
  return <>{text.split(/(£[\d,]+(?:\.\d+)?)/g).map((part, index) => part.startsWith("£") ? <span key={index} className="money tabular-nums whitespace-nowrap">{part}</span> : part)}</>;
}

export default function TrialPlanChoices({ info, channel, storePrices, onOpenStore, onRetryStore, previewOnly = false, onUpdated, initialTier, onManageCurrent }: {
  info: SubscriptionInfo;
  channel: string;
  /** Actual store prices for the trial's billing period, never web substitutes. */
  storePrices?: Partial<Record<SubscriptionTier, string>>;
  onOpenStore: (result: SubscriptionPlanChoiceResult) => Promise<void>;
  onRetryStore?: () => void;
  previewOnly?: boolean;
  onUpdated?: () => void;
  initialTier?: SubscriptionTier;
  onManageCurrent?: () => Promise<void>;
}) {
  const [snapshot, setSnapshot] = useState(info);
  const [selected, setSelected] = useState<SubscriptionTier>(() => initialTier ?? info.trial?.renewal_plan?.tier ?? info.billed_tier ?? info.tier);
  const [review, setReview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [needsRefresh, setNeedsRefresh] = useState(false);
  const saving = useRef(false);
  const refreshInFlight = useRef(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => { setSnapshot(info); }, [info]);

  const trial = snapshot.trial;
  const provider = trial?.provider ?? snapshot.billing_provider;
  const store = provider === "apple" || provider === "google";
  const where = provider === "apple" ? "the App Store" : provider === "google" ? "Google Play" : "Settings, Your plan";
  const matchingChannel = provider === "apple" ? channel === "storekit" : provider === "google" ? channel === "play" : channel === "stripe_web";
  const channelLive = provider === "apple" ? snapshot.billing_channels?.apple !== false
    : provider === "google" ? snapshot.billing_channels?.google !== false
      : snapshot.billing_channels?.stripe_web ?? snapshot.billing_live ?? false;
  const choices = trial?.choices ?? [];
  const chosen = choices.find(choice => choice.tier === selected);
  const immediate = chosen ? isImmediateTrialChange(snapshot, chosen) : false;
  const end = planDate(trial?.ends_at ?? snapshot.trial_ends_at);
  const price = (tier: SubscriptionTier, amount: number) => tier === "statements" ? "Free plan"
    : store && matchingChannel ? storePrices?.[tier] ?? "Price unavailable" : planMoney(amount);
  const priceReady = chosen?.tier === "statements" || (store && matchingChannel ? Boolean(storePrices?.[selected]) : Number.isFinite(chosen?.price_gbp) && (chosen?.price_gbp ?? 0) > 0);

  async function refresh() {
    if (refreshInFlight.current || saving.current || previewOnly) return;
    refreshInFlight.current = true;
    setRefreshing(true);
    try {
      const next = await api.getSubscription();
      if (alive.current) { setSnapshot(next); setError(""); setNotice(""); setNeedsRefresh(false); onUpdated?.(); }
    } catch { if (alive.current) { setNeedsRefresh(true); setError("Could not refresh your plan. Showing the last confirmed details. Try again."); } }
    finally { refreshInFlight.current = false; if (alive.current) setRefreshing(false); }
  }

  // Returning from store management only triggers a read. No timer or focus
  // event writes a choice, grants entitlement or assumes store confirmation.
  useEffect(() => {
    if (!store) return;
    let disposed = false;
    let removeNative: (() => Promise<void>) | undefined;
    const resume = () => { if (document.visibilityState === "visible") void refresh(); };
    window.addEventListener("focus", resume);
    document.addEventListener("visibilitychange", resume);
    if (channel === "storekit" || channel === "play") void import("@capacitor/app").then(async ({ App }) => {
      const listener = await App.addListener("appStateChange", ({ isActive }) => { if (isActive) void refresh(); });
      if (disposed) await listener.remove();
      else removeNative = () => listener.remove();
    }).catch(() => { /* The explicit refresh action remains available. */ });
    return () => { disposed = true; window.removeEventListener("focus", resume); document.removeEventListener("visibilitychange", resume); if (removeNative) void removeNative().catch(() => {}); };
    // The effect follows the provider and inert-preview boundary only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [store, previewOnly, channel]);

  async function submitChoice() {
    if (saving.current || needsRefresh || !chosen || !matchingChannel || !channelLive || !priceReady) return;
    if (previewOnly) { setError("Preview only. No plan or payment has changed."); return; }
    saving.current = true; setBusy(true); setError(""); setNotice("");
    const result = await saveTrialPlanChoice(chosen, { choose: api.chooseTrialPlan, refresh: api.getSubscription, openStore: onOpenStore });
    if (alive.current) {
      if (result.info) { setSnapshot(result.info); onUpdated?.(); }
      if (result.kind === "confirmed") {
        setReview(false);
        setNotice(result.info?.trial?.active ? "Your confirmed renewal details are shown below. Your current trial continues until it ends." : "Your confirmed plan details have been refreshed.");
      } else if (result.kind === "pending") {
        setReview(false);
        setNotice(`${result.storeOpenFailed ? `Could not open ${where}. ` : ""}Confirm ${selected === "statements" ? "cancellation" : "your change"} in ${where}. Until the store confirms it, your current renewal stays as shown below.`);
      } else {
        if (result.kind === "unknown") { setNeedsRefresh(true); setReview(false); }
        setError(result.kind === "unknown" ? "Could not verify your renewal. Showing the last confirmed details. Refresh your plan before trying again." : "Your choice has not been confirmed. Your current renewal stays as shown below. Try again.");
      }
      setBusy(false);
    }
    saving.current = false;
  }

  function move(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const next = event.key === "Home" ? 0 : event.key === "End" ? choices.length - 1
      : event.key === "ArrowDown" || event.key === "ArrowRight" ? (index + 1) % choices.length
        : event.key === "ArrowUp" || event.key === "ArrowLeft" ? (index + choices.length - 1) % choices.length : null;
    if (next === null) return;
    event.preventDefault(); setSelected(choices[next].tier); setError("");
    const target = event.currentTarget.closest('[role="radiogroup"]')?.querySelectorAll<HTMLButtonElement>('[role="radio"]')[next];
    requestAnimationFrame(() => target?.focus());
  }

  if (!trial?.active) return <div className="space-y-3" role="status"><p>Your plan has changed. Close this view to see your refreshed plan.</p><button className={`${button} border border-slate-300 dark:border-slate-500`} onClick={() => void refresh()}>Refresh plan</button></div>;

  return <div className="space-y-3" data-trial-choices>
    {notice && <p role="status" className={`rounded-xl border border-slate-300 p-3 text-sm leading-6 dark:border-slate-500 ${muted}`}>{notice}</p>}
    {error && <p role="alert" className={`text-sm leading-6 ${muted}`}>{error}</p>}
    <TrialPlanSummary info={snapshot} onRetry={() => void refresh()} retrying={refreshing} />
    <section className="space-y-3" aria-label="Choose what follows your trial">
      <h3 className="pt-2 text-base font-bold text-slate-900 dark:text-slate-100">Choose what happens next</h3>
      <p className={`text-sm leading-6 ${muted}`}><MoneyCopy text={`If you do nothing, ${trialRenewalSentence(snapshot).replace(/^You/, "you")} Choosing here does not restart your trial.`} /></p>
      <div role="radiogroup" aria-label="Choose a plan" className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm dark:border-slate-700 dark:bg-slate-800 dark:shadow-none">
        {choices.map((choice, index) => {
          const plan = PLAN_DETAILS[choice.tier], selectedHere = selected === choice.tier;
          const accountLimit = choice.max_accounts === undefined ? plan.accounts : choice.max_accounts;
          const paidNow = isImmediateTrialChange(snapshot, choice);
          const description = paidNow ? "Paid upgrade now. Ends your current trial." : choice.tier === trial.renewal_plan?.tier ? choice.tier === "statements" ? "Renewal already cancelled" : "Your current renewal plan"
            : choice.tier === "statements" ? "Cancel renewal and continue with statements only" : CONNECTOR_COPY_APPROVED ? plan.connector ? "Assistant connector included" : "No assistant connector" : null;
          return <button key={choice.tier} type="button" role="radio" aria-checked={selectedHere} tabIndex={selectedHere ? 0 : -1} disabled={busy} data-choice={choice.tier} data-effective-at={paidNow ? "now" : choice.effective_at} onClick={() => { setSelected(choice.tier); setError(""); }} onKeyDown={event => move(event, index)} className={`flex min-h-11 w-full touch-manipulation items-start gap-3 border-slate-200 p-4 text-left text-slate-900 transition-colors hover:bg-slate-50 active:opacity-70 focus-visible:relative focus-visible:z-10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-indigo-500 disabled:opacity-60 dark:border-slate-700 dark:text-slate-100 dark:hover:bg-slate-700/50 motion-reduce:transition-none ${index > 0 ? "border-t" : ""} ${selectedHere ? "bg-indigo-50/60 dark:bg-indigo-500/10" : ""}`}>
            <span aria-hidden="true" className={`mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border ${selectedHere ? "border-indigo-600 bg-indigo-600 dark:border-indigo-400" : "border-slate-400"}`}>{selectedHere && <span className="size-2 rounded-full bg-white" />}</span>
            <span className="min-w-0 flex-1 space-y-1"><span className="flex flex-wrap items-center justify-between gap-2 text-sm"><strong>{plan.name}</strong><span className="flex flex-wrap items-baseline gap-1"><span className={choice.tier === "statements" ? "" : "money tabular-nums"}>{price(choice.tier, choice.price_gbp)}</span>{choice.tier !== "statements" && <span className={`text-xs ${muted}`}>/{choice.billing_period === "annual" ? "yr" : "mo"}</span>}</span></span><span className={`block text-xs leading-5 ${muted}`}>{choice.penny_messages_per_month ?? plan.penny} Penny messages · {accountLimit === null ? "unlimited accounts" : accountLimit === 0 ? "no connected accounts" : `${accountLimit} accounts`}</span>{description && <span className={`block text-xs leading-5 ${muted}`}>{description}</span>}</span>
          </button>;
        })}
      </div>
      {choices.length === 0 && <p className={`text-sm ${muted}`}>Your plan choices are unavailable. <button className={`${button} underline`} onClick={() => void refresh()}>Refresh plan</button></p>}
      {matchingChannel && <button className={primary} onClick={() => setReview(true)} disabled={busy || needsRefresh || !chosen || !priceReady || !channelLive}>Review {immediate ? `${PLAN_DETAILS[selected].name} upgrade, charged now` : selected === "statements" ? "Statements and cancel renewal" : PLAN_DETAILS[selected].name}</button>}
      {!matchingChannel && <p className={`text-sm leading-6 ${muted}`}>{store ? `Change or cancel this subscription in ${where}${provider === "apple" ? ", under iOS Settings, Subscriptions" : ", under Payments and subscriptions"}.` : "Change or cancel this subscription from a browser at wealth.auriqltd.co.uk, under Settings, Your plan."}</p>}
      {matchingChannel && !priceReady && chosen?.tier !== "statements" && <p className={`text-sm leading-6 ${muted}`}>The price is unavailable. {onRetryStore && <button className={`${button} underline`} onClick={onRetryStore}>Try again</button>}</p>}
      <button className={`${button} w-full border border-slate-300 text-slate-700 dark:border-slate-500 dark:text-slate-200`} disabled={refreshing || busy} onClick={() => void refresh()}>{refreshing ? "Refreshing…" : "Refresh confirmed plan"}</button>
      {store && matchingChannel && onManageCurrent && <button className={`${button} w-full text-indigo-700 dark:text-indigo-300`} disabled={busy} onClick={async () => {
        if (saving.current || previewOnly) return;
        saving.current = true; setBusy(true); setError("");
        try { await onManageCurrent(); }
        catch { if (alive.current) setError(`Could not open ${where}. Try again, or open your subscriptions in the store.`); }
        finally { saving.current = false; if (alive.current) setBusy(false); }
      }}>Manage in {where}</button>}
      <p className={`text-xs leading-5 ${muted}`}>{provider === "apple" ? "Cancel in iOS Settings, under Subscriptions, at least 24 hours before the trial ends to avoid a charge." : provider === "google" ? "Cancel in Google Play, under Payments and subscriptions, before the trial ends to avoid a charge." : "Cancel from Settings, Your plan, before the trial ends to avoid a charge."}</p>
    </section>
    {review && chosen && <SheetFrame title={immediate ? `${PLAN_DETAILS[selected].name} starts and charges now` : selected === "statements" ? "Continue with Statements" : `Choose ${PLAN_DETAILS[selected].name}`} onClose={() => { if (!busy) setReview(false); }} footer={<div className="space-y-2">{error && <p role="alert" className={`text-sm leading-5 ${muted}`}>{error}</p>}<button className={primary} disabled={busy} onClick={() => void submitChoice()}>{busy ? "Checking…" : store ? `Continue in ${where}` : selected === "statements" ? "Cancel renewal and use Statements" : `Confirm ${PLAN_DETAILS[selected].name}${end ? ` for ${end}` : ""}`}</button></div>}>
      <div className="space-y-4 text-sm leading-6 text-slate-900 dark:text-slate-100">
        <p>{immediate ? "This App Store change is a paid upgrade. Confirming it starts the new plan and ends your free trial immediately. It does not start another free trial." : selected === "statements" ? `Your ${PLAN_DETAILS[trial.tier].name} trial continues ${end ? `until ${end}` : "until it ends"}. After that, Statements is free, with 10 Penny messages a month and no connected accounts.` : `Keep your ${PLAN_DETAILS[trial.tier].name} trial ${end ? `until ${end}` : "until it ends"}. Then your choice is ${PLAN_DETAILS[selected].name}.`}</p>
        <div className="border-y border-slate-200 py-3 dark:border-slate-600" data-divider="choice-price"><p data-divider-content className="flex flex-wrap items-baseline gap-x-2 gap-y-1"><strong className={selected === "statements" ? "text-[19px]" : "money text-[19px] tabular-nums"}>{price(selected, chosen.price_gbp)}</strong>{selected !== "statements" && <span>per {periodUnit(chosen.billing_period)}</span>}</p></div>
        {immediate && <p><MoneyCopy text={`${price(selected, chosen.price_gbp)} charged now. Renews automatically at ${price(selected, chosen.price_gbp)} per ${periodUnit(chosen.billing_period)} until cancelled.`} /></p>}
        {typeof chosen.max_accounts === "number" && (trial.usage?.accounts ?? 0) > chosen.max_accounts && <p className={muted}>You have {trial.usage!.accounts} accounts. {PLAN_DETAILS[selected].name} includes {chosen.max_accounts}. Accounts above the limit will be paused after the change; your existing data stays available.</p>}
        {selected === "statements" && <p className={muted}>Your connected accounts stop updating when your trial ends. Previously synced data stays available.</p>}
        {store && <p className={muted}>Confirm {selected === "statements" ? "cancellation" : "the change"} in {where}. Returning here without confirmation leaves your renewal unchanged.</p>}
      </div>
    </SheetFrame>}
  </div>;
}

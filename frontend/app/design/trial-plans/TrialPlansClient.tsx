"use client";

// One proposal, as requested by Kevin. All billing actions are local simulations.
// Production PlanPicker, billing bridges and subscription types are untouched.
import { useEffect, useRef, useState, useSyncExternalStore, type KeyboardEvent, type ReactNode } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { SheetFrame } from "@/components/SheetFrame";
import { ChevronDown } from "@/lib/phosphorIcons";
import { CONNECTOR_APPROVED, PLANS, date, manageWhere, money, planFor, price, saving, shortUnit, trialBenefits, trialCopy, trialFixture, trialForPick, unit, type Period, type Platform, type RenewalSource, type Scenario, type Screen, type Tier, type TrialTier } from "./fixtures";

const screens: { id: Screen; label: string }[] = [
  { id: "paywall", label: "New trial" }, { id: "returning", label: "Trial used" },
  { id: "trial", label: "Your trial" }, { id: "choice", label: "Day 12" }, { id: "limit", label: "Account limit" },
];
const platforms: { id: Platform; label: string }[] = [{ id: "web", label: "Web" }, { id: "ios", label: "iOS" }, { id: "android", label: "Android" }];
const scenarios: { id: Scenario; label: string }[] = [{ id: "ready", label: "Normal usage" }, { id: "over-cap", label: "7 accounts" }, { id: "unavailable", label: "Usage unavailable" }, { id: "save-error", label: "Save fails once" }];
const button = "min-h-11 touch-manipulation rounded-xl px-4 py-2.5 text-sm font-semibold transition-colors hover:opacity-80 active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 dark:focus-visible:ring-offset-slate-900 motion-reduce:transition-none disabled:cursor-wait disabled:opacity-60";
const primary = `${button} w-full bg-indigo-600 text-white`;
const secondary = `${button} border border-slate-300 text-slate-700 dark:border-slate-500 dark:text-slate-200`;
const muted = "text-slate-600 dark:text-slate-300";
const surface = "rounded-2xl border border-slate-200 bg-white shadow-sm dark:border-slate-700 dark:bg-slate-800 dark:shadow-none";
const chip = (active: boolean) => `${button} px-3 text-xs ${active ? "bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900" : "text-slate-600 hover:bg-slate-200 dark:text-slate-300 dark:hover:bg-slate-800"}`;
const subscribe = () => () => {};

function MoneyCopy({ text }: { text: string }) {
  return <>{text.split(/(£[\d,]+(?:\.\d+)?)/g).map((part, index) => part.startsWith("£") ? <span className="money tabular-nums whitespace-nowrap" key={index}>{part}</span> : part)}</>;
}

function radioKey(event: KeyboardEvent<HTMLButtonElement>, index: number, values: readonly string[], select: (value: string) => void) {
  const next = event.key === "Home" ? 0 : event.key === "End" ? values.length - 1
    : event.key === "ArrowRight" || event.key === "ArrowDown" ? (index + 1) % values.length
    : event.key === "ArrowLeft" || event.key === "ArrowUp" ? (index + values.length - 1) % values.length : null;
  if (next === null) return;
  event.preventDefault();
  const target = event.currentTarget.closest('[role="radiogroup"]')?.querySelectorAll<HTMLButtonElement>('[role="radio"]')[next];
  select(values[next]);
  requestAnimationFrame(() => target?.focus());
}

function Popular() { return <span className="rounded-full bg-indigo-50 px-2 py-1 text-[11px] font-semibold text-indigo-700 dark:bg-indigo-500/15 dark:text-indigo-200">Most popular</span>; }

function Features({ tier }: { tier: Tier }) {
  const plan = planFor(tier);
  return <ul className="space-y-2 text-sm leading-5 text-slate-700 dark:text-slate-200" data-features={tier}>
    <li><strong className="font-semibold">{plan.penny} Penny messages</strong> a month</li>
    <li>{plan.accounts === null ? "Unlimited connected accounts" : plan.accounts === 0 ? "No connected accounts" : `Up to ${plan.accounts} connected accounts`}</li>
    {tier === "statements" ? <li>Upload statements to see your money</li> : CONNECTOR_APPROVED && <li>{plan.connector ? "Assistant connector included" : "Assistant connector on Standard and Plus"}</li>}
  </ul>;
}

function PriceBlock({ tier, period }: { tier: Tier; period: Period }) {
  return <div className="border-y border-slate-200 py-3 dark:border-slate-600" data-divider="price">
    <div data-divider-content className="space-y-1">
      <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1" data-price={tier}>
        {tier === "statements" ? <strong className="text-[19px] font-bold">Free plan</strong> : <><strong className="money text-[19px] font-bold tabular-nums">{price(tier, period)}</strong><span className="text-sm">per {unit(period)}</span></>}
      </p>
      {period === "annual" && tier !== "statements" && <p className={`text-xs leading-5 ${muted}`}><MoneyCopy text={`Save ${saving(tier)} a year compared with paying monthly.`} /></p>}
      {tier === "statements" && <p className={`text-xs leading-5 ${muted}`}>Statements only. No trial or payment details needed.</p>}
    </div>
  </div>;
}

export default function TrialPlansClient() {
  const params = useSearchParams();
  const screen = screens.find(item => item.id === params.get("state"))?.id ?? "paywall";
  const platform = platforms.find(item => item.id === params.get("platform"))?.id ?? "web";
  const scenario = scenarios.find(item => item.id === params.get("scenario"))?.id ?? "ready";
  const mode = params.get("mode") === "dark" ? "dark" : "light";
  const period: Period = params.get("period") === "annual" ? "annual" : "monthly";
  const active = screen === "trial" || screen === "choice";
  const trialTier: TrialTier = params.get("trial") === "plus" ? "plus" : "standard";
  const renewalTier = PLANS.find(plan => plan.id === params.get("renewal"))?.id ?? trialTier;
  const renewalSource: RenewalSource = params.get("renewal_source") === "choice" || renewalTier === "statements" ? "choice" : params.has("renewal") ? "checkout" : "default";
  const tier = PLANS.find(plan => plan.id === params.get("plan"))?.id ?? (active ? renewalTier : "standard");
  return <Preview key={`${screen}-${platform}-${scenario}-${mode}-${trialTier}`} {...{ screen, platform, scenario, mode, period, tier, renewalTier, renewalSource, trialTier }} />;
}

function Preview({ screen, platform, scenario, mode, period, tier, renewalTier, renewalSource, trialTier }: {
  screen: Screen; platform: Platform; scenario: Scenario; mode: "light" | "dark"; period: Period; tier: Tier; renewalTier: Tier; renewalSource: RenewalSource; trialTier: TrialTier;
}) {
  const params = useSearchParams();
  const router = useRouter();
  const hydrated = useSyncExternalStore(subscribe, () => true, () => false);
  const [dialog, setDialog] = useState<"start" | "choice" | null>(null);
  const [notice, setNotice] = useState("");
  const [saveError, setSaveError] = useState(false);
  const failedOnce = useRef(false);
  const [usageRetry, setUsageRetry] = useState(false);
  const [limitDismissed, setLimitDismissed] = useState(false);
  const plan = planFor(tier);
  const trial = trialFixture(screen, period, usageRetry ? "ready" : scenario, platform, renewalTier, renewalSource, trialTier);
  const entitledPlan = planFor(trial.tier);
  const offeredTrialTier = trialForPick(tier);
  const offeredTrial = planFor(offeredTrialTier);
  const trialAvailable = screen === "paywall" && tier !== "statements";
  const active = screen === "trial" || screen === "choice";
  const trialEnd = date(trial.ends_at);
  const startEnd = date("2026-12-20T12:00:00Z");
  const where = manageWhere(platform);
  const store = platform !== "web";
  const renewal = trial.renewal_plan;
  const choiceName = planFor(renewal.tier).name;
  const renewalPrice = money(Math.round(renewal.price_gbp * 100));
  const renewalCancelled = renewal.tier === "statements";
  const choicePlans = trial.choices.map(choice => planFor(choice.tier));
  const selectedChoice = trial.choices.find(choice => choice.tier === tier)!;
  const immediateUpgrade = active && selectedChoice.effective_at === "now" && selectedChoice.ends_trial;
  const href = (patch: Record<string, string>) => {
    const next = new URLSearchParams(params.toString());
    // Trial entitlement is fixed at checkout, never inferred from a later
    // renewal pick or an unconfirmed draft.
    if (active) next.set("trial", trial.tier);
    else if (screen === "paywall" && tier !== "statements" && (patch.state === "trial" || patch.state === "choice")) {
      // Review controls show the fictional subscription for the offer being
      // inspected. This navigation does not perform a purchase.
      next.set("trial", offeredTrial.id);
      next.set("renewal", tier);
      next.set("renewal_source", "checkout");
    }
    Object.entries(patch).forEach(([key, value]) => next.set(key, value));
    return `/design/trial-plans?${next.toString()}`;
  };
  const select = (patch: Record<string, string>) => { setNotice(""); router.replace(href(patch), { scroll: false }); };
  const openDialog = (next: "start" | "choice") => { setNotice(""); setSaveError(false); setDialog(next); };

  useEffect(() => {
    const root = document.documentElement;
    const wasDark = root.classList.contains("dark");
    const scheme = root.style.colorScheme;
    const metaScheme = document.querySelector('meta[name="color-scheme"]');
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    const oldScheme = metaScheme?.getAttribute("content");
    const oldTheme = metaTheme?.getAttribute("content");
    root.classList.toggle("dark", mode === "dark"); root.style.colorScheme = mode;
    metaScheme?.setAttribute("content", mode === "dark" ? "dark" : "only light");
    metaTheme?.setAttribute("content", mode === "dark" ? "#0f172a" : "#f0f2f7");
    return () => {
      root.classList.toggle("dark", wasDark); root.style.colorScheme = scheme;
      if (oldScheme !== null && oldScheme !== undefined) metaScheme?.setAttribute("content", oldScheme);
      if (oldTheme !== null && oldTheme !== undefined) metaTheme?.setAttribute("content", oldTheme);
    };
  }, [mode]);

  function Usage() {
    return <div className="border-y border-slate-200 py-4 dark:border-slate-600" data-divider="usage">
      <div data-divider-content className="space-y-2">
        {trial.usage ? <><p className="text-sm font-semibold">You've used {trial.usage.penny_used} of {trial.usage.penny_limit} Penny messages</p><p className={`text-sm ${muted}`}>{trial.usage.accounts} accounts connected</p></>
          : <><p className="text-sm font-semibold">Your usage is unavailable</p><p className={`text-sm ${muted}`}>Your {entitledPlan.name} trial is still active. Try loading your usage again.</p><button className={`${secondary} text-xs`} onClick={() => setUsageRetry(true)}>Retry usage</button></>}
      </div>
    </div>;
  }

  const reassurance = <p className={`text-sm leading-6 text-pretty ${muted}`}>All paid plans include every feature. {CONNECTOR_APPROVED ? "Only accounts, Penny messages and the assistant connector change." : "Only accounts and Penny messages change."} Cancel anytime in {where}.</p>;
  const cancellation = <p className={`text-xs leading-5 ${muted}`}>{platform === "ios" ? "Cancel in iOS Settings, under Subscriptions, at least 24 hours before the trial ends to avoid a charge." : platform === "android" ? "Cancel in Google Play, under Payments and subscriptions, before the trial ends to avoid a charge." : "Cancel from Settings, Your plan, before the trial ends to avoid a charge."}</p>;
  const legal = <nav aria-label="Subscription information" className={`flex flex-wrap items-center gap-x-5 text-xs ${muted}`}><Link href="/terms" className={`${button} px-0 text-xs underline underline-offset-4`}>Terms</Link><Link href="/privacy" className={`${button} px-0 text-xs underline underline-offset-4`}>Privacy</Link>{store && <button className={`${button} px-0 text-xs underline underline-offset-4`} onClick={() => setNotice("Preview: no purchases were restored. The live app checks your store purchases here.")}>Restore purchases</button>}</nav>;

  const comparison = <details className="group" data-comparison>
    <summary className="flex min-h-12 cursor-pointer list-none items-center justify-between gap-3 border-y border-slate-200 py-3 text-sm font-semibold hover:text-indigo-700 active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:border-slate-600 dark:hover:text-indigo-300 [&::-webkit-details-marker]:hidden" data-divider="comparison"><span data-divider-content>Compare all plans</span><ChevronDown size={16} aria-hidden="true" className="shrink-0 group-open:rotate-180" /></summary>
    <div className="overflow-x-auto pt-3" tabIndex={0} role="region" aria-label="Plan comparison, scroll sideways for all plans">
      <table className="w-full min-w-[560px] text-left text-xs leading-5">
        <caption className={`mb-3 text-left ${muted}`}>Penny messages reset monthly, including on yearly plans.{CONNECTOR_APPROVED && " The assistant connector lets you use Sorted with an external assistant."}</caption>
        <thead><tr><th scope="col" className="p-2 pl-0 font-semibold">Included</th>{PLANS.map(item => <th key={item.id} scope="col" className="p-2 font-semibold">{item.name}</th>)}</tr></thead>
        <tbody className={muted}>{[
          ["Penny messages a month", ...PLANS.map(item => String(item.penny))],
          ["Connected accounts", ...PLANS.map(item => item.accounts === null ? "Unlimited" : item.accounts === 0 ? "None" : `Up to ${item.accounts}`)],
          ...(CONNECTOR_APPROVED ? [["Assistant connector", ...PLANS.map(item => item.connector ? "Included" : "Not included")]] : []),
          [`Price per ${unit(period)}`, ...PLANS.map(item => item.id === "statements" ? "Free" : price(item.id, period))],
        ].map(([label, ...cells]) => <tr key={label} className="border-t border-slate-200 dark:border-slate-700"><th scope="row" className="p-2 pl-0 font-normal">{label}</th>{cells.map((cell, index) => <td key={index} className="p-2"><MoneyCopy text={cell} /></td>)}</tr>)}</tbody>
      </table>
    </div>
  </details>;

  function confirmChoice(closeThen: (next: () => void) => void) {
    if (scenario === "save-error" && !failedOnce.current) { failedOnce.current = true; setSaveError(true); return; }
    // Let the shared sheet consume its history entry before replacing the
    // renewal URL, otherwise its pending back navigation discards the choice.
    closeThen(() => {
      if (store) {
        setNotice(immediateUpgrade ? `Preview: the Plus upgrade would open in ${where}. It charges now and ends your ${entitledPlan.name} trial only if you confirm there. No purchase has been made; your trial and renewal are unchanged.` : `Continue in ${where} to confirm ${plan.name === "Statements" ? "cancellation" : "your change"}. Your renewal is unchanged until the store confirms it.`);
      } else {
        router.replace(href({ renewal: tier, renewal_source: "choice" }), { scroll: false });
        setNotice(tier === "statements" ? `Renewal cancelled. Your ${entitledPlan.name} trial continues until ${trialEnd}, then you'll use Statements for free.` : `${plan.name} is selected for ${trialEnd} at ${price(tier, period)} per ${unit(period)}. Your ${entitledPlan.name} trial continues until then.`);
      }
    });
  }

  let content: ReactNode;
  if (active) {
    content = <div className="space-y-3">
      <section className={`${surface} p-4`} aria-label={`Your ${entitledPlan.name} trial`} data-trial-card data-trial-tier={trial.tier}>
        <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="text-base font-bold">{entitledPlan.name} trial</h2><span className={`text-xs ${muted}`}>{trial.days_left} days left</span></div>
        <p className={`mb-4 mt-2 text-sm ${muted}`}>Free until {trialEnd}.</p>
        <Usage />
        <p className="mt-4 text-sm font-semibold" data-renewal-heading>{renewalCancelled ? "Renewal cancelled" : `${choiceName} after your trial`}</p>
        <p className={`mt-1 text-sm leading-6 ${muted}`} data-renewal-copy><MoneyCopy text={renewalCancelled ? "You'll move to Statements for free when the trial ends." : `Renews automatically on ${trialEnd} at ${renewalPrice} per ${unit(renewal.billing_period ?? period)}, unless you change or cancel it.`} /></p>
        {screen === "trial" && <Link href={href({ state: "choice" })} className={`${primary} mt-4 flex items-center justify-center`}>Choose your next plan</Link>}
      </section>
      {screen === "choice" && <section className="space-y-3" aria-label="Choose what follows your trial">
        <h2 className="pt-2 text-base font-bold">Choose what happens next</h2>
        <p className={`text-sm leading-6 ${muted}`} data-no-action><MoneyCopy text={renewalCancelled ? `If you do nothing, you'll move to Statements for free on ${trialEnd}. Choosing here does not restart your trial.` : `If you do nothing, ${choiceName} renews on ${trialEnd} at ${renewalPrice} per ${unit(renewal.billing_period ?? period)}. Choosing here does not restart your trial.`} /></p>
        <div role="radiogroup" aria-label="Choose a plan" className={`${surface} overflow-hidden`}>
          {choicePlans.map((item, index) => <button key={item.id} type="button" role="radio" aria-checked={tier === item.id} tabIndex={tier === item.id ? 0 : -1} data-choice={item.id} data-effective-at={trial.choices[index].effective_at} onClick={() => select({ plan: item.id })} onKeyDown={event => radioKey(event, index, choicePlans.map(item => item.id), value => select({ plan: value }))} className={`flex min-h-11 w-full touch-manipulation items-start gap-3 border-slate-200 p-4 text-left transition-colors hover:bg-slate-50 active:opacity-70 focus-visible:relative focus-visible:z-10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-indigo-500 dark:border-slate-700 dark:hover:bg-slate-700/50 motion-reduce:transition-none ${index > 0 ? "border-t" : ""} ${tier === item.id ? "bg-indigo-50/60 dark:bg-indigo-500/10" : ""}`}>
            <span aria-hidden="true" className={`mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full border ${tier === item.id ? "border-indigo-600 bg-indigo-600 dark:border-indigo-400" : "border-slate-400"}`}>{tier === item.id && <span className="size-2 rounded-full bg-white" />}</span>
            <span className="min-w-0 flex-1 space-y-1"><span className="flex flex-wrap items-center justify-between gap-2 text-sm"><strong>{item.name}</strong><span className="flex flex-wrap items-baseline gap-1">{item.id === "statements" ? "Free plan" : <><span className="money tabular-nums">{price(item.id, period)}</span><span className={`text-xs ${muted}`}>/{shortUnit(period)}</span></>}</span></span><span className={`block text-xs leading-5 ${muted}`}>{item.penny} Penny messages · {item.accounts === null ? "unlimited accounts" : item.accounts === 0 ? "no connected accounts" : `${item.accounts} accounts`}</span>{(trial.choices[index].ends_trial || item.id === renewal.tier || item.id === "statements" || CONNECTOR_APPROVED) && <span className={`block text-xs leading-5 ${muted}`}>{trial.choices[index].ends_trial ? "Paid upgrade now. Ends your current trial." : item.id === renewal.tier ? renewalCancelled ? "Renewal already cancelled" : "Your current renewal plan" : item.id === "statements" ? "Cancel renewal and continue with statements only" : item.connector ? "Assistant connector included" : "No assistant connector"}</span>}</span>
          </button>)}
        </div>
        <button className={primary} onClick={() => openDialog("choice")}>Review {immediateUpgrade ? "Plus upgrade, charged now" : tier === "statements" ? "Statements and cancel renewal" : plan.name}</button>
      </section>}
      {!renewalCancelled && cancellation}{legal}
    </div>;
  } else if (screen === "limit") {
    content = <section className={`${surface} space-y-4 p-4`} aria-label="Account limit">
      <h2 className="text-base font-bold">Your connected accounts</h2>
      <p className={`text-sm leading-6 ${muted}`}>Your 5 accounts are connected on Lite.</p>
      {!limitDismissed && <div className="space-y-3 border-t border-slate-200 pt-4 dark:border-slate-600" data-upgrade-prompt>
        <h3 className="text-sm font-semibold">Need another account?</h3>
        <p className={`text-sm leading-6 ${muted}`}><MoneyCopy text={`Lite includes 5 connected accounts. Standard has 150 Penny messages and up to 25 accounts for ${price("standard", period)} per ${unit(period)}. Your existing connections keep working.`} /></p>
        <div className="flex flex-wrap gap-2"><Link href={href({ state: "returning", plan: "standard" })} className={`${primary} flex w-auto items-center justify-center`}>See Standard</Link><button className={secondary} onClick={() => setLimitDismissed(true)}>Not now</button></div>
      </div>}
      {limitDismissed && <p role="status" className={`text-sm ${muted}`}>You can keep using your existing accounts.</p>}
    </section>;
  } else {
    content = <div className="space-y-3">
      <div role="radiogroup" aria-label="Billing period" className="flex flex-wrap gap-2">{(["monthly", "annual"] as const).map((item, index) => <button key={item} type="button" role="radio" aria-checked={period === item} tabIndex={period === item ? 0 : -1} onClick={() => select({ period: item })} onKeyDown={event => radioKey(event, index, ["monthly", "annual"], value => select({ period: value }))} className={`${button} ${period === item ? "bg-indigo-600 text-white" : "border border-slate-300 text-slate-700 dark:border-slate-500 dark:text-slate-200"}`}>{item === "monthly" ? "Monthly" : "Yearly"}</button>)}</div>
      <div role="radiogroup" aria-label="Choose a plan" className="grid grid-cols-2 gap-2 sm:grid-cols-4">{PLANS.map((item, index) => <button key={item.id} type="button" role="radio" aria-checked={tier === item.id} tabIndex={tier === item.id ? 0 : -1} onClick={() => select({ plan: item.id })} onKeyDown={event => radioKey(event, index, PLANS.map(item => item.id), value => select({ plan: value }))} className={`${button} flex flex-wrap items-center justify-center gap-1.5 px-2 ${tier === item.id ? "border border-indigo-600 bg-indigo-600 text-white" : "border border-slate-300 text-slate-700 dark:border-slate-500 dark:text-slate-200"}`}>{item.name}{item.id === "standard" && <span className={`text-[10px] ${tier === item.id ? "text-white" : "text-indigo-700 dark:text-indigo-200"}`}>Most popular</span>}</button>)}</div>
      <section className={`${surface} space-y-4 p-4`} aria-label="Selected plan and offer">
        <div><div className="flex flex-wrap items-center justify-between gap-2"><h2 className="text-[19px] font-bold">{plan.name}</h2>{tier === "standard" && <Popular />}{tier === "statements" && <span className={`text-xs font-semibold ${muted}`}>Free plan</span>}</div><p className={`mt-2 text-sm leading-6 ${muted}`}>{plan.lead}</p></div>
        <Features tier={tier} /><PriceBlock {...{ tier, period }} />
        {tier === "statements" ? <button className={primary} onClick={() => setNotice("Preview: Statements selected. No trial or paid subscription has started.")}>Continue with Statements</button>
          : <>
            {trialAvailable ? <div className="space-y-2"><p className={`text-sm leading-6 ${muted}`}><MoneyCopy text={trialCopy(tier, period)} /></p><p className={`text-xs leading-5 ${muted}`}>Your {offeredTrial.name} trial includes {trialBenefits(offeredTrialTier)}. {plan.name} is your renewal plan unless you change it. One free trial per person across all plans and platforms.</p></div> : <p className={`text-sm leading-6 ${muted}`}>You've already used your free trial. This plan starts as a paid subscription.</p>}
            <button className={primary} onClick={() => openDialog("start")}>{trialAvailable ? <>Try {offeredTrial.name} free for 14 days<span className="mt-1 block text-xs font-normal"><MoneyCopy text={`Then ${plan.name} at ${price(tier, period)} per ${unit(period)}`} /></span></> : <>Choose {plan.name}<span className="mt-1 block text-xs font-normal"><MoneyCopy text={`${price(tier, period)} per ${unit(period)}`} /></span></>}</button>
            <p className={`text-xs leading-5 ${muted}`}><MoneyCopy text={trialAvailable ? `${plan.name} renews automatically on ${startEnd} at ${price(tier, period)} per ${unit(period)} unless you change or cancel. ${platform === "web" ? "Card details required." : `Billed through ${where}.`}` : `Renews automatically at ${price(tier, period)} per ${unit(period)} until cancelled. ${platform === "web" ? "Card details required." : `Billed through ${where}.`}`} /></p>
            {trialAvailable ? cancellation : <p className={`text-xs leading-5 ${muted}`}>Change or cancel in {where}.</p>}
          </>}
      </section>
      {comparison}{legal}
    </div>;
  }

  return <div className={`${mode === "dark" ? "dark" : ""} min-h-dvh bg-[#f0f2f7] text-slate-900 dark:bg-slate-900 dark:text-slate-100`} data-b66-preview data-b66-ready={hydrated || undefined}>
    <a href="#b66-content" className={`${button} absolute left-4 top-4 z-50 -translate-y-24 bg-indigo-600 text-white focus:translate-y-0`}>Skip to plan details</a>
    <header className="border-b border-slate-200 px-4 py-4 dark:border-slate-700">
      <div className="mx-auto max-w-5xl space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2"><Link href="/design" className={`${button} px-0 text-xs underline underline-offset-4`}>All previews</Link><p className={`text-xs leading-5 ${muted}`}>B66 · Fictional data · Actions stay here</p></div>
        <details className="group" data-preview-controls>
          <summary className="flex min-h-11 cursor-pointer list-none flex-wrap items-center gap-x-3 gap-y-1 py-2 text-xs font-semibold hover:text-indigo-700 active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:hover:text-indigo-300 [&::-webkit-details-marker]:hidden"><span>Preview controls</span><span className={`ml-auto font-normal ${muted}`}>{screens.find(item => item.id === screen)?.label} · {platforms.find(item => item.id === platform)?.label} · {mode === "dark" ? "Dark" : "Light"}</span><ChevronDown size={16} aria-hidden="true" className="shrink-0 group-open:rotate-180" /></summary>
          <div className="space-y-2 pt-2">
            <nav aria-label="Preview screens" className="flex flex-wrap gap-1">{screens.map(item => <Link key={item.id} href={href({ state: item.id })} className={chip(screen === item.id)} aria-current={screen === item.id ? "page" : undefined}>{item.label}</Link>)}</nav>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1"><nav aria-label="Preview platform" className="flex flex-wrap gap-1">{platforms.map(item => <Link key={item.id} href={href({ platform: item.id })} className={chip(platform === item.id)} aria-current={platform === item.id ? "page" : undefined}>{item.label}</Link>)}</nav><Link href={href({ mode: mode === "dark" ? "light" : "dark" })} className={chip(false)}>{mode === "dark" ? "Light theme" : "Dark theme"}</Link></div>
            {active && <nav aria-label="Preview scenario" className="flex flex-wrap gap-1">{scenarios.map(item => <Link key={item.id} href={href({ scenario: item.id })} className={chip(scenario === item.id)} aria-current={scenario === item.id ? "page" : undefined}>{item.label}</Link>)}</nav>}
            {active && <nav aria-label="Preview trial entitlement" className="flex flex-wrap items-center gap-1"><span className={`mr-2 text-xs ${muted}`}>Trial started on</span>{(["standard", "plus"] as const).map(item => <Link key={item} href={href({ trial: item, renewal: item, plan: item, renewal_source: "checkout" })} className={chip(trial.tier === item)} aria-current={trial.tier === item ? "page" : undefined}>{planFor(item).name}</Link>)}</nav>}
            {active && <nav aria-label="Preview saved renewal" className="flex flex-wrap items-center gap-1"><span className={`mr-2 text-xs ${muted}`}>Saved renewal</span>{choicePlans.filter(item => !trial.choices.find(choice => choice.tier === item.id)?.ends_trial).map(item => <Link key={item.id} href={href({ renewal: item.id, plan: item.id, renewal_source: item.id === "statements" ? "choice" : "checkout" })} className={chip(renewal.tier === item.id)} aria-current={renewal.tier === item.id ? "page" : undefined}>{item.name}</Link>)}</nav>}
          </div>
        </details>
      </div>
    </header>
    <main className="mx-auto grid max-w-5xl gap-5 px-4 pb-[max(20px,env(safe-area-inset-bottom))] pt-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.35fr)] lg:gap-10 lg:pt-8" id="b66-content" tabIndex={-1}>
      <div className="space-y-3"><h1 className="text-balance text-xl font-bold tracking-tight lg:text-[28px] lg:leading-tight">{screen === "choice" ? "Your trial ends in 2 days" : screen === "trial" ? "Your plan" : screen === "limit" ? "A little more room for your money" : "Choose what fits"}</h1><p className={`text-pretty text-sm leading-6 ${muted}`}>{!active && screen !== "limit" && tier === "statements" ? "Statements only, with 10 Penny messages a month. No trial or bank connection." : trialAvailable ? `Start with 14 days of ${offeredTrial.name}, then renew on the paid plan you pick.` : screen === "returning" ? "Choose your plan and how often it renews." : active ? `See how you've used ${entitledPlan.name}, then choose the plan that fits you.` : "Add accounts when you need them. Keep using Sorted while you decide."}</p>{reassurance}{screen === "choice" && <p className={`text-xs leading-5 ${muted}`}>{platform === "ios" && trial.tier === "standard" ? "Renewal changes apply after your Standard trial. Moving up to Plus in the App Store starts and charges now, ending this trial. It does not start another free trial." : `Your choice applies after your trial. Your ${entitledPlan.name} trial continues until it ends.`}</p>}</div>
      <div className="min-w-0 space-y-3">{notice && <p role="status" className="rounded-xl border border-slate-300 p-3 text-sm leading-6 dark:border-slate-500" data-notice><MoneyCopy text={notice} /></p>}{content}</div>
    </main>
    {dialog && <SheetFrame title={dialog === "choice" ? immediateUpgrade ? "Plus starts and charges now" : tier === "statements" ? "Continue with Statements" : `Choose ${plan.name}` : trialAvailable ? `Start your ${offeredTrial.name} trial` : `Choose ${plan.name}`} themeClass={mode === "dark" ? "dark" : ""} onClose={() => setDialog(null)} footer={({ closeThen }) => <div className="space-y-2">{saveError && <p role="alert" className={`text-sm leading-5 ${muted}`}>Your choice could not be saved. Nothing has changed. Try again.</p>}<button className={primary} onClick={() => {
      if (dialog === "choice") { confirmChoice(closeThen); }
      else { closeThen(() => setNotice(`Preview: ${trialAvailable ? `a 14-day ${offeredTrial.name} trial, then ${plan.name} at ${price(tier, period)} per ${unit(period)},` : `${plan.name}, charged now,`} would open in ${platform === "web" ? "secure checkout" : where}. No purchase has been made.`)); }
    }}>{saveError ? "Try again" : store ? `Continue in ${where}` : dialog === "choice" ? tier === "statements" ? "Cancel renewal and use Statements" : `Confirm ${plan.name} for ${trialEnd}` : `Continue to ${plan.name} checkout`}</button></div>}>
      <div className="space-y-4 text-sm leading-6">
        {dialog === "choice" ? <><p>{immediateUpgrade ? "You already have a Standard trial. Confirming this paid upgrade in the App Store starts Plus and ends your Standard trial immediately. It does not start another free trial." : tier === "statements" ? `Your ${entitledPlan.name} trial continues until ${trialEnd}. After that, Statements is free, with 10 Penny messages a month and no connected accounts.` : `Keep ${entitledPlan.name} until ${trialEnd}. Then your choice is ${plan.name}.`}</p><PriceBlock {...{ tier, period }} />{immediateUpgrade && <p><MoneyCopy text={`${price(tier, period)} charged now. Renews automatically at ${price(tier, period)} per ${unit(period)} until cancelled.`} /></p>}{tier === "lite" && (trial.usage?.accounts ?? 0) > 5 && <p className={muted}>You have {trial.usage!.accounts} accounts. Lite includes 5. Accounts above the limit will be paused after the change; your existing data stays available.</p>}{tier === "statements" && <p className={muted}>Your connected accounts stop updating when your trial ends. Previously synced data stays available.</p>}{store && <p className={muted}>Confirm {tier === "statements" ? "cancellation" : "the change"} in {where}. Returning here without confirmation leaves your renewal unchanged.</p>}</>
          : <><p>{trialAvailable ? `Your ${offeredTrial.name} trial is free until ${startEnd}, with ${trialBenefits(offeredTrialTier)}.` : `${plan.name} includes ${plan.penny} Penny messages a month.`}</p><PriceBlock {...{ tier, period }} /><p className={muted}><MoneyCopy text={trialAvailable ? `Then ${plan.name} renews automatically at ${price(tier, period)} per ${unit(period)} on ${startEnd}, unless you change your renewal plan or cancel before then.` : `${plan.name} renews automatically at ${price(tier, period)} per ${unit(period)} until cancelled.`} /></p>{trialAvailable ? cancellation : <p className={muted}>Change or cancel in {where}.</p>}</>}
      </div>
    </SheetFrame>}
  </div>;
}

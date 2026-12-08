"use client";

import { useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import type { SubscriptionInfo } from "@wealth/shared";
import { api } from "@/lib/api";
import type { AccountUpgradePrompt } from "@/lib/subscriptionUpgrade";
import AccountLimitPrompt from "@/components/AccountLimitPrompt";
import type { Bank } from "@/components/BankPickerSheet";
import { providerHealthNotice } from "@/lib/providerHealth";
import UpcomingFlowSheet from "@/components/UpcomingFlowSheet";
import { BankSearch, BankResults, ChosenBank, ConnectionNotice, ContinueAction } from "./BankConnectionParts";

const PlanPicker = dynamic(() => import("@/components/PlanPicker"), { loading: () => <p role="status" className="text-sm text-slate-600 dark:text-slate-300">Loading plans…</p> });

export interface BankConnectionFlowProps {
  banks: Bank[];
  loading: boolean;
  loadError: string | null;
  connectionError: string | null;
  connecting: string | null;
  upgradePrompt?: AccountUpgradePrompt | null;
  onDismissUpgrade?: () => void;
  onRetry(): void;
  onConnect(bank: Bank, close: () => void): void;
  onClose(): void;
  initialQuery?: string;
  /** B60: open on the review step for the one listed bank whose name matches (case-insensitive). */
  preselectName?: string;
}

/** The single bank whose name matches `name`, exact first, else a unique substring; null otherwise. */
export function matchBank(banks: Bank[], name: string | undefined): Bank | null {
  const wanted = (name ?? "").trim().toLowerCase();
  if (!wanted) return null;
  const exact = banks.filter(b => b.name.trim().toLowerCase() === wanted);
  if (exact.length === 1) return exact[0];
  if (exact.length > 1) return null;
  const partial = banks.filter(b => b.name.toLowerCase().includes(wanted));
  return partial.length === 1 ? partial[0] : null;
}

/** Approved A155 G. Bank selection only opens the review. The supplied
 * transport cannot run until Continue to Finexer is explicitly pressed.
 * The same component is rendered with inert transport in the design preview. */
export default function BankConnectionFlow({ banks, loading, loadError, connectionError, connecting, onRetry, onConnect, onClose, initialQuery = "", preselectName, upgradePrompt, onDismissUpgrade }: BankConnectionFlowProps) {
  const [query, setQuery] = useState(initialQuery);
  const [selected, setSelected] = useState<Bank | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const pending = connecting !== null;
  const navRef = useRef<{ goTo(view: "choose" | "review" | "plans"): void } | null>(null);
  const [planInfo, setPlanInfo] = useState<SubscriptionInfo | null>(null);
  const [planBusy, setPlanBusy] = useState(false);
  const [planError, setPlanError] = useState("");
  const readingPlan = useRef(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  async function seePlan() {
    if (readingPlan.current) return;
    readingPlan.current = true; setPlanBusy(true); setPlanError("");
    try { const next = await api.getSubscription(); if (alive.current) { setPlanInfo(next); navRef.current?.goTo("plans"); } }
    catch { if (alive.current) setPlanError("Could not load plans. Your current plan is unchanged. Try again."); }
    finally { readingPlan.current = false; if (alive.current) setPlanBusy(false); }
  }
  const preselected = useRef(false);
  useEffect(() => {
    if (preselected.current || loading || !preselectName) return;
    const bank = matchBank(banks, preselectName);
    if (!bank || !navRef.current) return;
    preselected.current = true;
    setSelected(bank);
    navRef.current.goTo("review");
  }, [banks, loading, preselectName]);
  return <UpcomingFlowSheet<"choose" | "review" | "plans"> initialView="choose" onClose={onClose} renderView={(view, navigation) => {
    navRef.current = navigation;
    if (view === "plans" && planInfo) return {
      title: "Choose what fits",
      subtitle: "Compare the plan before deciding. Nothing changes until you confirm.",
      body: <PlanPicker info={planInfo} context="settings" initialTier={upgradePrompt?.suggested_tier} initialPeriod={upgradePrompt?.billing_period === "annual" ? "annual" : "monthly"} onContinue={navigation.close} />,
    };
    if (view === "choose" || !selected) return {
      title: "Choose your bank",
      subtitle: "Start with the bank you want to add to Sorted.",
      bodyHeader: <BankSearch query={query} setQuery={setQuery} searchRef={searchRef} />,
      bodyClassName: "px-5 py-0",
      body: <BankResults banks={banks} query={query} setQuery={setQuery} searchRef={searchRef}
        selected={selected} disabled={pending} loading={loading} error={loadError} onRetry={onRetry}
        onChoose={bank => { setSelected(bank); navigation.goTo("review"); }} />,
      footer: <p className="text-xs leading-5 text-slate-600 dark:text-slate-300" role={pending ? "status" : undefined}>{pending ? "Opening Finexer…" : "Next: review how this connection works."}</p>,
    };
    return {
      title: "Review your connection",
      subtitle: "Understand what you are connecting before you continue.",
      body: <>
        <ChosenBank bank={selected} onChange={navigation.back} disabled={pending} />
        {providerHealthNotice(selected.name, selected.health_status) && (
          <p data-provider-health role="status" className="border-b border-slate-200 py-4 text-sm leading-6 text-slate-700 dark:border-slate-700 dark:text-slate-200">
            {providerHealthNotice(selected.name, selected.health_status)}
          </p>
        )}
        <ConnectionNotice bank={selected} />
      </>,
      footer: <>
        {upgradePrompt ? <><AccountLimitPrompt prompt={upgradePrompt} busy={planBusy} onSeePlan={() => void seePlan()} onDismiss={() => { onDismissUpgrade?.(); navigation.close(); }} />{planError && <p role="alert" className="mt-3 text-sm text-slate-700 dark:text-slate-200">{planError}</p>}</> : <>{connectionError && <p role="alert" className="mb-3 text-sm leading-5 text-slate-700 dark:text-slate-200">{connectionError}</p>}<ContinueAction pending={pending} onContinue={() => onConnect(selected, navigation.close)} /></>}
      </>,
    };
  }} />;
}

"use client";

import { useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { usePathname } from "next/navigation";
import { Capacitor } from "@capacitor/core";
import { useAuth } from "@/components/AuthProvider";
import { api, API_BASE } from "@/lib/api";
import { getToken } from "@/lib/auth";
import { isAppLocked, subscribeAppLock } from "@/lib/appLock";
import { claimAppUpdatePresentation, type OptionalAppUpdate } from "@/lib/appVersion";
import { createPolicyNoticeController, showsPolicyNotice } from "@/lib/policyNotice";
import AppUpdateBanner from "./AppUpdateBanner";
import { PolicyNoticeContent } from "./PolicyNoticeView";
import { useOptionalAppUpdate } from "./UpdateRequiredGate";

function publicAppOrigin() {
  const origin = typeof window === "undefined" ? "https://wealth.auriqltd.co.uk" : window.location.origin;
  try { return new URL(API_BASE, origin).origin; } catch { return "https://wealth.auriqltd.co.uk"; }
}

function SessionPolicyNotice({ account, pathname, children }: { account: string; pathname: string; children: ReactNode }) {
  const token = getToken();
  const locked = useSyncExternalStore(subscribeAppLock, isAppLocked, () => false);
  const controller = useMemo(() => createPolicyNoticeController({
    read: async () => (await api.getPolicyNotice()).notice,
    acknowledge: api.acknowledgePolicyNotice,
    current: () => !!account && !!token && getToken() === token && !isAppLocked(),
  }), [account, token]);
  const state = useSyncExternalStore(controller.subscribe, controller.getSnapshot, controller.getServerSnapshot);
  const optionalUpdate = useOptionalAppUpdate();
  const [presentedUpdate, setPresentedUpdate] = useState<OptionalAppUpdate | null>(null);
  const afterUpdateRef = useRef<HTMLParagraphElement>(null);
  const canPresentUpdate = !locked && state.checked && !state.notice;

  // Claim the release when the top row can be presented, including when a
  // previously locked or backgrounded app becomes visible.
  useLayoutEffect(() => {
    if (!optionalUpdate || !token || !canPresentUpdate) {
      setPresentedUpdate(null);
      return;
    }

    const present = () => {
      if (getToken() !== token || isAppLocked() || document.visibilityState !== "visible") return;
      document.removeEventListener("visibilitychange", present);
      if (claimAppUpdatePresentation(optionalUpdate)) setPresentedUpdate(optionalUpdate);
    };
    document.addEventListener("visibilitychange", present);
    present();
    return () => document.removeEventListener("visibilitychange", present);
  }, [optionalUpdate, token, canPresentUpdate]);

  useEffect(() => {
    if (!locked) void controller.start();
    return () => controller.stop();
  }, [controller, locked]);

  useEffect(() => {
    const refresh = () => { if (document.visibilityState === "visible") void controller.refresh(); };
    void controller.refresh();
    window.addEventListener("focus", refresh);
    document.addEventListener("visibilitychange", refresh);
    let cancelled = false;
    let removeResume: (() => void) | undefined;
    const headers = (Capacitor as unknown as { PluginHeaders?: Array<{ name: string }> }).PluginHeaders;
    if (Capacitor.isNativePlatform() && (!Array.isArray(headers) || headers.some(header => header.name === "App"))) {
      void import("@capacitor/app").then(async ({ App }) => {
        const handle = await App.addListener("resume", refresh);
        if (cancelled) void handle.remove();
        else removeResume = () => { void handle.remove(); };
      }).catch(() => {});
    }
    return () => { cancelled = true; removeResume?.(); window.removeEventListener("focus", refresh); document.removeEventListener("visibilitychange", refresh); };
  }, [controller, pathname]);

  const update = canPresentUpdate && presentedUpdate === optionalUpdate ? presentedUpdate : null;
  const updateBanner = update && (
    <AppUpdateBanner update={update} onDismiss={() => {
      setPresentedUpdate(null);
      afterUpdateRef.current?.focus({ preventScroll: true });
    }} />
  );

  return (
    <PolicyNoticeContent state={state} onDismiss={controller.dismiss} locked={locked} appOrigin={publicAppOrigin()} appUpdate={updateBanner}>
      {optionalUpdate && <p className="sr-only" tabIndex={-1} ref={afterUpdateRef}>App content</p>}
      {children}
    </PolicyNoticeContent>
  );
}

/** Inside AuthProvider and BiometricLock, before the signed-in page content. */
export default function PolicyNotice({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const pathname = usePathname();
  if (!user || !showsPolicyNotice(pathname)) return <>{children}</>;
  return <SessionPolicyNotice key={user.email} account={user.email} pathname={pathname}>{children}</SessionPolicyNotice>;
}

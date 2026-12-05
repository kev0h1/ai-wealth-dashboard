"use client";

import { useEffect, useMemo, useSyncExternalStore, type ReactNode } from "react";
import { usePathname } from "next/navigation";
import { Capacitor } from "@capacitor/core";
import { useAuth } from "@/components/AuthProvider";
import { api, API_BASE } from "@/lib/api";
import { getToken } from "@/lib/auth";
import { isAppLocked, subscribeAppLock } from "@/lib/appLock";
import { createPolicyNoticeController, showsPolicyNotice } from "@/lib/policyNotice";
import { PolicyNoticeContent } from "./PolicyNoticeView";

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

  return <PolicyNoticeContent state={state} onDismiss={controller.dismiss} locked={locked} appOrigin={publicAppOrigin()}>{children}</PolicyNoticeContent>;
}

/** Inside AuthProvider and BiometricLock, before the signed-in page content. */
export default function PolicyNotice({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const pathname = usePathname();
  if (!user || !showsPolicyNotice(pathname)) return <>{children}</>;
  return <SessionPolicyNotice key={user.email} account={user.email} pathname={pathname}>{children}</SessionPolicyNotice>;
}

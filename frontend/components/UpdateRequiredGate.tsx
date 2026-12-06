"use client";

import { useEffect, useState } from "react";
import { Capacitor } from "@capacitor/core";
import UpdateRequiredView from "@/components/UpdateRequiredView";
import { api } from "@/lib/api";
import { isUpdateRequired, loadBuildVersion, updateStoreLink } from "@/lib/appVersion";
import { APP_STORE_URL, PLAY_STORE_URL } from "@/lib/webProduct";

/**
 * H168: launch-time minimum-version check. Native builds only; web renders its
 * children untouched and never makes the call. The check is one request on
 * mount, not a wrapper around every API call, and it fails open: any error,
 * timeout or malformed answer leaves the app running. It is exempt from the
 * biometric request gate (lib/api.ts APP_LOCK_EXEMPT_PATHS) so it can run
 * while the device is locked.
 */
export default function UpdateRequiredGate({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<{ platform: string; url: string } | null>(null);

  useEffect(() => {
    let platform = "";
    try {
      if (!Capacitor.isNativePlatform()) return;
      platform = Capacitor.getPlatform();
    } catch {
      return;
    }
    if (platform !== "ios" && platform !== "android") return;
    let cancelled = false;
    (async () => {
      const version = await loadBuildVersion();
      if (!version) return; // no readable version: fail open
      const status = await api.appVersionStatus(platform, version);
      if (!cancelled && isUpdateRequired(status)) {
        setState({ platform, url: updateStoreLink(platform, status.store_url, APP_STORE_URL, PLAY_STORE_URL) });
      }
    })().catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  if (state) return <UpdateRequiredView platform={state.platform} storeUrl={state.url} />;
  return <>{children}</>;
}

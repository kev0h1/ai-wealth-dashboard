"use client";

import { createContext, useContext, useEffect, useState } from "react";
import { Capacitor } from "@capacitor/core";
import UpdateRequiredView from "@/components/UpdateRequiredView";
import { api } from "@/lib/api";
import { isUpdateRequired, loadBuildVersion, optionalAppUpdate, updateStoreLink, type OptionalAppUpdate } from "@/lib/appVersion";
import { getToken } from "@/lib/auth";
import { APP_STORE_URL, PLAY_STORE_URL } from "@/lib/webProduct";

const AppUpdateContext = createContext<OptionalAppUpdate | null>(null);

export function useOptionalAppUpdate() {
  return useContext(AppUpdateContext);
}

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
  const [offer, setOffer] = useState<{ token: string; update: OptionalAppUpdate } | null>(null);

  useEffect(() => {
    let platform = "";
    try {
      if (!Capacitor.isNativePlatform()) return;
      platform = Capacitor.getPlatform();
    } catch {
      return;
    }
    if (platform !== "ios" && platform !== "android") return;
    const nativePlatform = platform;
    let cancelled = false;
    (async () => {
      const version = await loadBuildVersion();
      if (cancelled || !version) return;
      const token = getToken();
      const status = await api.appVersionStatus(nativePlatform, version);
      if (cancelled) return;
      if (isUpdateRequired(status)) {
        setState({ platform: nativePlatform, url: updateStoreLink(nativePlatform, status.store_url, APP_STORE_URL, PLAY_STORE_URL) });
        return;
      }
      if (token && getToken() === token) {
        const update = optionalAppUpdate(status, nativePlatform, version);
        if (update) setOffer({ token, update });
      }
    })().catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  if (state) return <UpdateRequiredView platform={state.platform} storeUrl={state.url} />;
  const update = offer && offer.token === getToken() ? offer.update : null;
  return <AppUpdateContext.Provider value={update}>{children}</AppUpdateContext.Provider>;
}

// H168: minimum supported app version, client side.
//
// The native app reads its own build version once (Capacitor App.getInfo),
// caches it, and sends it as `X-Client-Version` next to `X-Client-Platform` on
// the launch-time check (GET /auth/version-status). Web sends nothing and is
// never gated. Every doubt fails open: no version, no answer or a failed
// request all mean "carry on", exactly like the server (see
// backend/app/services/app_version.py).
//
// A139: App.getInfo() is called and awaited inside this function and only a
// plain string leaves it. Never return the registerPlugin proxy itself from an
// async function: a Capacitor plugin proxy is not thenable-safe.

export type VersionStatus = { update_required: boolean; store_url?: string };
export type NativePlatform = "ios" | "android";

let cached: string | null | undefined;

export function cachedBuildVersion(): string | null {
  return cached ?? null;
}

export function _resetBuildVersionForTests(): void {
  cached = undefined;
}

export async function loadBuildVersion(
  read: () => Promise<{ version?: unknown }> = defaultRead,
): Promise<string | null> {
  if (cached !== undefined) return cached;
  try {
    const info = await read();
    const v = typeof info?.version === "string" ? info.version.trim() : "";
    cached = v || null;
  } catch {
    cached = null;
  }
  return cached;
}

async function defaultRead(): Promise<{ version?: unknown }> {
  const { App } = await import("@capacitor/app");
  const info = await App.getInfo();
  return { version: info.version };
}

export function versionHeaders(): Record<string, string> {
  const v = cachedBuildVersion();
  return v ? { "X-Client-Version": v } : {};
}

// The only shape that gates: an explicit true. Anything else (a malformed
// body, a missing field, an HTTP error) lets the app carry on.
export function isUpdateRequired(status: unknown): boolean {
  return !!status && typeof status === "object" && (status as VersionStatus).update_required === true;
}

export function updateStoreLink(
  platform: string | null,
  serverUrl: string | undefined,
  appStoreUrl: string,
  playStoreUrl: string,
): string {
  const fallback = platform === "ios" ? appStoreUrl : platform === "android" ? playStoreUrl : "";
  const url = (serverUrl || "").trim() || fallback;
  return /^https:\/\//.test(url) ? url : "";
}

export function updateCopy(platform: string | null, hasLink: boolean) {
  const store = platform === "ios" ? "the App Store" : platform === "android" ? "Google Play" : "your app store";
  return {
    title: "Please update Sorted",
    body: `This version of Sorted is out of date and can no longer connect. Update it from ${store} to carry on. Your accounts and figures are safe and will be there when you are back.`,
    cta: platform === "ios" ? "Update on the App Store" : platform === "android" ? "Update on Google Play" : "Update Sorted",
    noLink: `Open ${store} and update Sorted.`,
    showButton: hasLink,
  };
}

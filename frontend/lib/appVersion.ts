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

export type VersionStatus = {
  update_required: boolean;
  store_url?: string;
  latest_version?: string | null;
  update_available?: boolean;
};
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

// Optional prompts use verified, bundled listings, independently of the
// configurable links used by the mandatory update screen.
const optionalStoreUrls: Record<NativePlatform, string> = {
  ios: "https://apps.apple.com/gb/app/sorted-your-money-understood/id6809018846",
  android: "https://play.google.com/store/apps/details?id=co.uk.auriqltd.sorted",
};

export type OptionalAppUpdate = { platform: NativePlatform; version: string; storeUrl: string };

// Match the server's three numeric components and ignore its accepted suffix.
// Keep components as strings so even unusually large versions compare exactly.
function normaliseVersion(raw: unknown): string[] | null {
  if (typeof raw !== "string") return null;
  const match = /^v?([0-9]+)(?:\.([0-9]+))?(?:\.([0-9]+))?(?:[-+][0-9A-Za-z.\-+]*)?$/.exec(raw.trim());
  if (!match) return null;
  return [match[1], match[2] || "0", match[3] || "0"].map(
    part => part.replace(/^0+/, "") || "0",
  );
}

export function optionalAppUpdate(status: unknown, platform: NativePlatform, installed: string): OptionalAppUpdate | null {
  if (!status || typeof status !== "object" || (platform !== "ios" && platform !== "android")) return null;
  const value = status as VersionStatus;
  if (value.update_required !== false || value.update_available !== true) return null;
  const current = normaliseVersion(installed);
  const latest = normaliseVersion(value.latest_version);
  if (!current || !latest) return null;
  let comparison = 0;
  for (let i = 0; i < 3; i++) {
    if (latest[i].length !== current[i].length) {
      comparison = latest[i].length > current[i].length ? 1 : -1;
    } else if (latest[i] !== current[i]) {
      comparison = latest[i] > current[i] ? 1 : -1;
    }
    if (comparison !== 0) break;
  }
  if (comparison <= 0) return null;
  return { platform, version: latest.join("."), storeUrl: optionalStoreUrls[platform] };
}

export function claimAppUpdatePresentation(
  update: OptionalAppUpdate,
  storage?: Pick<Storage, "getItem" | "setItem">,
): boolean {
  try {
    if (update.platform !== "ios" && update.platform !== "android") return false;
    const version = normaliseVersion(update.version);
    if (!version) return false;
    const target = storage ?? localStorage;
    const key = `sorted:optional-update:${update.platform}:${version.join(".")}`;
    if (target.getItem(key) !== null) return false;
    target.setItem(key, "1");
    return true;
  } catch {
    return false;
  }
}

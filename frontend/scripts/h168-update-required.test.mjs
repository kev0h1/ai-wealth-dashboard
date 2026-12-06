// H168: the minimum-version screen logic. Fail-open, platform-correct links,
// copy rules, and the wiring (exempt path, header, no raw fetch, no red).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  isUpdateRequired, updateStoreLink, updateCopy, loadBuildVersion, cachedBuildVersion, versionHeaders, _resetBuildVersionForTests,
} from "../lib/appVersion.ts";

// Only an explicit true gates.
assert.equal(isUpdateRequired({ update_required: true }), true);
for (const v of [null, undefined, {}, { update_required: "true" }, { update_required: false }, "x", 1]) {
  assert.equal(isUpdateRequired(v), false, `fails open for ${JSON.stringify(v)}`);
}

// Store links: server wins, platform fallback, https only, empty when unknown.
assert.equal(updateStoreLink("android", "https://play.google.com/x", "https://apps.apple.com/a", "https://play.google.com/p"), "https://play.google.com/x");
assert.equal(updateStoreLink("ios", "", "https://apps.apple.com/a", "https://play.google.com/p"), "https://apps.apple.com/a");
assert.equal(updateStoreLink("android", undefined, "https://apps.apple.com/a", "https://play.google.com/p"), "https://play.google.com/p");
assert.equal(updateStoreLink("ios", "", "", ""), "", "no known link: no button");
assert.equal(updateStoreLink("ios", "javascript:alert(1)", "", ""), "", "only https links");
assert.equal(updateStoreLink(null, "", "https://apps.apple.com/a", "https://play.google.com/p"), "");

// Copy: British English, no em or en dashes, no exclamation marks, no red/Penny colour.
for (const p of ["ios", "android", null]) {
  const c = updateCopy(p, true);
  const text = Object.values(c).filter((x) => typeof x === "string").join("\n");
  assert.doesNotMatch(text, /—|–|!/, "no dashes or exclamation marks");
  assert.doesNotMatch(text, /\b(color|update-ing)\b/i);
  assert.equal(c.title, "Please update Sorted");
}
assert.match(updateCopy("ios", true).cta, /App Store/);
assert.match(updateCopy("android", true).cta, /Google Play/);
assert.equal(updateCopy("ios", false).showButton, false);

// Version read: cached once, fails open, plain string only.
_resetBuildVersionForTests();
let calls = 0;
assert.equal(await loadBuildVersion(async () => { calls++; return { version: " 1.4.2 " }; }), "1.4.2");
assert.equal(await loadBuildVersion(async () => { calls++; return { version: "9" }; }), "1.4.2", "cached once");
assert.equal(calls, 1);
assert.deepEqual(versionHeaders(), { "X-Client-Version": "1.4.2" });
_resetBuildVersionForTests();
assert.equal(await loadBuildVersion(async () => { throw new Error("no plugin"); }), null, "a plugin error never throws");
assert.deepEqual(versionHeaders(), {}, "no version: send nothing");
_resetBuildVersionForTests();
assert.equal(await loadBuildVersion(async () => ({ version: 5 })), null, "a non-string version is ignored");
assert.equal(cachedBuildVersion(), null);

// Wiring.
const api = readFileSync(new URL("../lib/api.ts", import.meta.url), "utf8");
assert.match(api, /APP_LOCK_EXEMPT_PATHS = \[[^\]]*"\/auth\/version-status"/, "check runs while locked");
assert.match(api, /"X-Client-Platform": platform, \.\.\.versionHeaders\(\)/, "version sits next to the platform header");
assert.match(api, /"X-Client-Version": version/, "launch check sends the version");
const gate = readFileSync(new URL("../components/UpdateRequiredGate.tsx", import.meta.url), "utf8");
assert.match(gate, /isNativePlatform\(\)\)\s*return/, "web returns before any request");
assert.doesNotMatch(gate, /\bfetch\(/, "no raw fetch in the gate");
const view = readFileSync(new URL("../components/UpdateRequiredView.tsx", import.meta.url), "utf8");
assert.doesNotMatch(view, /red-|rose-|violet-|from-indigo|bg-gradient/, "no red and no Penny gradient");
assert.match(view, /min-h-12/, "44px+ target");
const layout = readFileSync(new URL("../app/layout.tsx", import.meta.url), "utf8");
assert.match(layout, /<UpdateRequiredGate>\s*<BiometricLock>/, "gate wraps the lock, not the other way round");
console.log("h168-update-required: ok");

// A206: the owner signs in at an unlinked path; the public app-only page
// carries no trace of it. Source-level contract checks plus the path helper.
import assert from "node:assert/strict";
import { readFileSync, existsSync } from "node:fs";
import { build } from "esbuild";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const read = (p) => readFileSync(path.join(root, p), "utf8");

// 1. The app-only page has no owner link, hidden text, aria label or comment.
const appOnly = read("components/AppOnlyPage.tsx");
assert.ok(!/owner/i.test(appOnly.replace(/isn't the owner's/g, "")), "AppOnlyPage must not mention owner sign-in");
assert.ok(!/LoginScreen|showSignIn|onClick|<button/.test(appOnly), "AppOnlyPage must not swap in sign-in");
assert.ok(!/ownerSignIn|OWNER_SIGNIN_PATH|["']\/owner["']/.test(appOnly), "AppOnlyPage must not reference the owner path");
assert.ok(/href="\/terms"/.test(appOnly) && /href="\/privacy"/.test(appOnly), "Terms and Privacy links stay");

// 2. The path is defined once and used by the route gate.
const lib = read("lib/ownerSignIn.ts");
assert.equal((lib.match(/OWNER_SIGNIN_PATH = "\/owner"/g) || []).length, 1);
const auth = read("components/AuthProvider.tsx");
assert.ok(!/["']\/owner["']/.test(auth), "AuthProvider must use the constant");
assert.match(auth, /WEB_PRODUCT_OFF && !user && isOwnerSignInPath\(pathname\)/);
// The sign-in branch sits before the lock and returns LoginScreen; the lock
// still decides who gets the product afterwards (non-owner sees app-only).
const gate = auth.indexOf("isOwnerSignInPath(pathname)");
const lock = auth.indexOf("const webProductLocked");
assert.ok(gate > 0 && gate < lock, "owner sign-in branch precedes the lock");
assert.match(auth.slice(gate, lock), /<LoginScreen/);
assert.match(auth.slice(lock), /webProductLocked\) \{\s*return <AppOnlyPage \/>/);
assert.match(auth.slice(lock), /user && user\.owner/);

// 3. The route exists, is noindex and sends a signed-in owner home.
assert.ok(existsSync(path.join(root, "app/owner/page.tsx")));
const page = read("app/owner/page.tsx");
assert.match(page, /robots: \{ index: false, follow: false \}/);
assert.match(read("app/owner/OwnerEntry.tsx"), /router\.replace\("\/"\)/);

// 4. The path helper.
const out = await mkdtemp(path.join(tmpdir(), "a206-"));
try {
  await build({ entryPoints: ["lib/ownerSignIn.ts"], absWorkingDir: root, bundle: true, format: "esm", platform: "node", outfile: path.join(out, "h.mjs") });
  const h = await import(pathToFileURL(path.join(out, "h.mjs")).href);
  assert.equal(h.OWNER_SIGNIN_PATH, "/owner");
  assert.equal(h.isOwnerSignInPath("/owner"), true);
  assert.equal(h.isOwnerSignInPath("/owner/"), true);
  for (const p of ["/", "/owners", "/owner/x", "/terms", "", null, undefined]) assert.equal(h.isOwnerSignInPath(p), false, String(p));
} finally {
  await rm(out, { recursive: true, force: true });
}

// 5. Docs name the path.
assert.match(readFileSync(path.join(root, "../docs/ops/ENV.md"), "utf8"), /\/owner/);
console.log("a206 owner sign-in: ok");

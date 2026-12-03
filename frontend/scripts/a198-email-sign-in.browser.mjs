// A198: exercise the real controller in Chrome. Boundaries are fixtures only:
// services, token persistence and session validation never contact the API.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { createServer } from "node:http";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { openBrowser } from "./_plan-browser.mjs";

const frontendRoot = fileURLToPath(new URL("../", import.meta.url));
const out = await mkdtemp(path.join(tmpdir(), "a198-email-browser-"));
const entry = `
import React from "react";
import { createRoot } from "react-dom/client";
import EmailSignIn from "./app/design/email-sign-in/EmailSignIn";

window.fixture = { requests: [], verifies: [], passwords: [], persists: [], sessions: 0, token: null, pending: null, mode: "code", sessionOutcome: "ok" };
const later = (kind) => new Promise(resolve => { window.fixture.pending = { kind, resolve }; });
const services = {
  request: async (email, signal) => {
    window.fixture.requests.push({ email, aborted: signal.aborted });
    if (window.fixture.mode === "request-limited") return { kind: "limited", retryAfter: 9 };
    if (window.fixture.mode === "request-unavailable") return { kind: "unavailable" };
    if (window.fixture.mode === "request-offline") return { kind: "unreachable" };
    if (window.fixture.mode === "late-request") return later("request");
    return window.fixture.mode === "password" ? { kind: "password" } : { kind: "code", expiresIn: 600 };
  },
  verify: async (email, code, signal) => {
    window.fixture.verifies.push({ email, code, aborted: signal.aborted });
    if (window.fixture.mode === "verify-invalid") return { kind: "invalid" };
    if (window.fixture.mode === "verify-limited") return { kind: "limited", retryAfter: 8 };
    if (window.fixture.mode === "late-verify") return later("verify");
    return { kind: "ok", token: "code-token" };
  },
  password: async (email, password, signal) => {
    window.fixture.passwords.push({ email, password, aborted: signal.aborted });
    if (window.fixture.mode === "password-invalid") return { kind: "invalid" };
    return { kind: "ok", token: "password-token" };
  },
};
function persistToken(token) {
  window.fixture.persists.push(token); window.fixture.token = token;
  return window.fixture.mode === "persist-late" ? later("persist") : Promise.resolve(true);
}
async function onSignedIn() { window.fixture.sessions += 1; return window.fixture.sessionOutcome; }
createRoot(document.getElementById("root")).render(<EmailSignIn onBack={() => { window.fixture.backed = (window.fixture.backed || 0) + 1; }} onSignedIn={onSignedIn} services={services} persistToken={persistToken} />);
`;

await build({
  stdin: { contents: entry, resolveDir: frontendRoot, loader: "tsx" }, bundle: true,
  outfile: path.join(out, "bundle.js"), define: { "process.env.NODE_ENV": '"production"' },
  plugins: [{ name: "a198-auth-fixture", setup(bundle) {
    bundle.onResolve({ filter: /^@\/lib\/auth$/ }, () => ({ path: "auth", namespace: "a198" }));
    // Keep the actual transport in the bundle. Only its network boundary is
    // synthetic, so broken production imports still fail this check.
    bundle.onResolve({ filter: /^@\/lib\/api$/ }, () => ({ path: "api", namespace: "a198-api" }));
    bundle.onLoad({ filter: /.*/, namespace: "a198-api" }, () => ({ contents: 'export const API_BASE="/api";export const gatedFetch=()=>{throw Error("Unexpected fixture network request")};', loader: "js" }));
    bundle.onLoad({ filter: /.*/, namespace: "a198" }, args => args.path === "auth" ? ({ contents: `
      export const getToken=()=>window.fixture?.token||null;
      export const clearToken=()=>{ window.fixture.token=null; window.fixture.clears=(window.fixture.clears||0)+1; };
      export const setTokenAsync=async token=>{window.fixture.token=token; return true;};`, loader: "js" }) : ({ contents: "export const emailSignInServices={};", loader: "js" }));
  }}],
});

const html = '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><main id="root"></main><script src="/bundle.js"></script>';
const server = createServer(async (req, res) => {
  if ((req.url ?? "").startsWith("/bundle.js")) { res.setHeader("Content-Type", "application/javascript"); res.end(await readFile(path.join(out, "bundle.js"))); return; }
  res.setHeader("Content-Type", "text/html"); res.end(html);
});
let browser;
try {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  browser = await openBrowser({ origin: `http://127.0.0.1:${server.address().port}`, output: out });
  await browser.viewport(390, 844);
  await browser.navigate("/", "window.fixture");
  const q = (selector) => `document.querySelector(${JSON.stringify(selector)})`;
  const clickText = async (label) => browser.evaluate(`(()=>[...document.querySelectorAll('button')].find(x=>x.textContent.trim()===${JSON.stringify(label)})?.click())()`);
  const body = () => browser.evaluate("document.body.innerText");
  const reset = async (mode = "code") => {
    await browser.navigate("/", "window.fixture"); await browser.evaluate(`window.fixture.mode=${JSON.stringify(mode)}`); await browser.settle();
  };
  const requestCode = async (email = "  person@example.com ") => {
    await browser.type(q("#signin-email"), email); await clickText("Continue");
    await browser.waitFor("!!document.querySelector('#signin-code')");
  };

  // One code field supports autofill/paste, strips non-digits and maintains
  // the resend cooldown immediately after a request.
  await requestCode();
  assert.deepEqual(await browser.evaluate("window.fixture.requests"), [{ email: "person@example.com", aborted: false }]);
  assert.equal(await browser.evaluate("document.querySelectorAll('#signin-code').length"), 1);
  assert.equal(await browser.evaluate("document.querySelector('#signin-code').autocomplete"), "one-time-code");
  await browser.type(q("#signin-code"), "12ab34567");
  assert.equal(await browser.evaluate("document.querySelector('#signin-code').value"), "123456");
  assert.equal(await browser.evaluate("[...document.querySelectorAll('button')].find(x=>x.textContent.includes('Send a new code')).disabled"), true);
  assert.match(await body(), /Expires in 10:00|Expires in 9:59/);

  // The resend cooldown is deliberately separate from sign-in. A fresh code
  // must be usable at once, otherwise the UI creates a cooldown dead end.
  await clickText("Sign in");
  await browser.waitFor("window.fixture.sessions === 1");
  assert.deepEqual(await browser.evaluate("window.fixture.verifies"), [{ email: "person@example.com", code: "123456", aborted: false }]);

  // Resend gives the fresh expiry path once the cooldown has elapsed.
  await reset(); await requestCode("resend@example.com");
  await browser.evaluate("Date.now = () => 9e15; window.dispatchEvent(new Event('focus'))");
  await browser.waitFor("![...document.querySelectorAll('button')].find(x=>x.textContent.includes('Send a new code')).disabled");
  assert.match(await body(), /This code has expired/);
  assert.equal(await browser.evaluate("[...document.querySelectorAll('button')].find(x=>x.textContent.trim()==='Sign in').disabled"), true);
  await clickText("Send a new code");
  await browser.waitFor("window.fixture.requests.length === 2");
  assert.match(await body(), /A new code has been requested/);

  // Server failures remain generic and expose the requested throttling state.
  await reset("request-limited"); await browser.type(q("#signin-email"), "a@example.com"); await clickText("Continue");
  await browser.waitFor("document.body.innerText.includes('Too many attempts')");
  assert.match(await body(), /Try again in (9|10) seconds/);
  await reset("request-unavailable"); await browser.type(q("#signin-email"), "a@example.com"); await clickText("Continue"); await browser.waitFor("document.body.innerText.includes('not available')");
  await reset("request-offline"); await browser.type(q("#signin-email"), "a@example.com"); await clickText("Continue"); await browser.waitFor("document.body.innerText.includes(\"couldn't reach Sorted\")");

  // Password routing comes solely from the server method, for an arbitrary address.
  await reset("password"); await browser.type(q("#signin-email"), "anyone@example.com"); await clickText("Continue"); await browser.waitFor("!!document.querySelector('#signin-password')");
  await browser.type(q("#signin-password"), "secret"); await clickText("Sign in"); await browser.waitFor("window.fixture.sessions === 1");
  assert.deepEqual(await browser.evaluate("window.fixture.passwords"), [{ email: "anyone@example.com", password: "secret", aborted: false }]);
  assert.deepEqual(await browser.evaluate("window.fixture.persists"), ["password-token"]);

  await reset("password"); await browser.type(q("#signin-email"), "await-password@example.com"); await clickText("Continue"); await browser.waitFor("!!document.querySelector('#signin-password')");
  await browser.evaluate("window.fixture.mode='persist-late'");
  await browser.type(q("#signin-password"), "secret"); await clickText("Sign in"); await browser.waitFor("window.fixture.pending?.kind === 'persist'");
  assert.equal(await browser.evaluate("window.fixture.sessions"), 0);
  await browser.evaluate("window.fixture.pending.resolve(true)"); await browser.waitFor("window.fixture.sessions === 1");

  // Persisting must finish before session establishment, for both exchanges.
  await reset("persist-late"); await requestCode("code@example.com"); await browser.type(q("#signin-code"), "123456"); await clickText("Sign in"); await browser.waitFor("window.fixture.pending?.kind === 'persist'");
  assert.equal(await browser.evaluate("window.fixture.sessions"), 0);
  await browser.evaluate("window.fixture.pending.resolve(true)"); await browser.waitFor("window.fixture.sessions === 1");
  assert.deepEqual(await browser.evaluate("window.fixture.persists"), ["code-token"]);

  // Once a code was consumed, an unreachable session validation leaves the
  // controller on its session retry state, rather than offering the spent code.
  await reset(); await browser.evaluate("window.fixture.sessionOutcome='unreachable'"); await requestCode("retry@example.com"); await browser.type(q("#signin-code"), "123456"); await clickText("Sign in");
  await browser.waitFor("document.body.innerText.includes(\"You're signed in\")");
  assert.equal(await browser.evaluate("!!document.querySelector('#signin-code')"), false);
  assert.match(await body(), /Load your account/);
  await browser.evaluate("window.fixture.sessionOutcome='ok'"); await clickText("Try again");
  await browser.waitFor("window.fixture.sessions === 2");
  assert.equal(await browser.evaluate("window.fixture.verifies.length"), 1, "session retry never reuses a consumed code");

  // A late response after Back is ignored: it cannot persist a token or create a session.
  await reset("late-verify"); await requestCode("late@example.com"); await browser.type(q("#signin-code"), "123456"); await clickText("Sign in"); await browser.waitFor("window.fixture.pending?.kind === 'verify'");
  await clickText("Back to sign-in options"); await browser.evaluate("window.fixture.pending.resolve({kind:'ok',token:'late-token'})"); await browser.settle();
  assert.equal(await browser.evaluate("window.fixture.token"), null);
  assert.equal(await browser.evaluate("window.fixture.sessions"), 0);
  assert.equal(await browser.evaluate("window.fixture.backed"), 1);
  assert.deepEqual(browser.exceptions, [], "no browser exceptions");
  assert.deepEqual(browser.apiRequests, [], "synthetic boundary blocked all real API calls");
  console.log("a198-email-sign-in browser: ok");
} finally {
  browser?.close();
  if (server.listening) await new Promise(resolve => server.close(resolve));
  await rm(out, { recursive: true, force: true });
}

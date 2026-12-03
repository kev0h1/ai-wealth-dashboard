// A198: contract tests for the email-code transport.  This bundles the real
// helper against a synthetic fetch boundary: no request can reach an API.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const frontendRoot = fileURLToPath(new URL("../", import.meta.url));

const out = await mkdtemp(path.join(tmpdir(), "a198-email-helper-"));
try {
  await build({
    entryPoints: ["lib/emailSignIn.ts"],
    absWorkingDir: frontendRoot,
    bundle: true,
    format: "esm",
    platform: "node",
    outfile: path.join(out, "helper.mjs"),
    plugins: [{
      name: "a198-synthetic-api",
      setup(bundle) {
        bundle.onResolve({ filter: /^@\/lib\/api$/ }, () => ({ path: "api", namespace: "a198" }));
        bundle.onLoad({ filter: /.*/, namespace: "a198" }, () => ({
          contents: 'export const API_BASE = "/api"; export const gatedFetch = (...args) => globalThis.fetch(...args);',
          loader: "js",
        }));
      },
    }],
  });
  const helper = await import(pathToFileURL(path.join(out, "helper.mjs")).href);
  const originalFetch = globalThis.fetch;
  const calls = [];
  const respond = (status, body, headers = {}) => new Response(JSON.stringify(body), { status, headers });
  globalThis.fetch = async (url, init = {}) => { calls.push({ url: String(url), init }); return respond(500, {}); };

  // Feature discovery is fail-closed for bad JSON, non-200 and network errors.
  globalThis.fetch = async () => respond(200, { enabled: true });
  assert.equal(await helper.fetchEmailSignInEnabled(new AbortController().signal), true);
  for (const reply of [respond(200, { enabled: "true" }), respond(404, {}), respond(500, {})]) {
    globalThis.fetch = async () => reply;
    assert.equal(await helper.fetchEmailSignInEnabled(new AbortController().signal), false);
  }
  globalThis.fetch = async () => { throw new Error("offline"); };
  assert.equal(await helper.fetchEmailSignInEnabled(new AbortController().signal), false);

  // Request shape is normalised at the boundary and accepts server-selected
  // password routing for any address, never a hard-coded demo address.
  calls.length = 0;
  globalThis.fetch = async (url, init) => { calls.push({ url: String(url), init }); return respond(200, { ok: true, method: "password" }); };
  assert.deepEqual(await helper.emailSignInServices.request("  Person+review@Example.COM ", new AbortController().signal), { kind: "password" });
  assert.equal(calls[0].url, "/api/auth/email/request");
  assert.deepEqual(JSON.parse(calls[0].init.body), { email: "person+review@example.com" });
  assert.equal(calls[0].init.method, "POST");
  assert.equal(calls[0].init.headers["Content-Type"], "application/json");

  globalThis.fetch = async () => respond(200, { ok: true, method: "code", expires_in: 600 });
  assert.deepEqual(await helper.emailSignInServices.request("a@b.co", new AbortController().signal), { kind: "code", expiresIn: 600 });
  for (const [status, expected] of [[400, "invalid"], [404, "unavailable"], [500, "unreachable"]]) {
    globalThis.fetch = async () => respond(status, {});
    assert.equal((await helper.emailSignInServices.request("a@b.co", new AbortController().signal)).kind, expected);
  }
  globalThis.fetch = async () => respond(429, {}, { "Retry-After": "31" });
  assert.deepEqual(await helper.emailSignInServices.request("a@b.co", new AbortController().signal), { kind: "limited", retryAfter: 31 });
  globalThis.fetch = async () => { throw new Error("offline"); };
  assert.equal((await helper.emailSignInServices.request("a@b.co", new AbortController().signal)).kind, "unreachable");

  // Both exchanges require the backend's complete success envelope.
  for (const call of [
    () => helper.emailSignInServices.verify("a@b.co", "123456", new AbortController().signal),
    () => helper.emailSignInServices.password("arbitrary@example.com", "secret", new AbortController().signal),
  ]) {
    globalThis.fetch = async () => respond(200, { ok: true, session_token: "session" });
    assert.deepEqual(await call(), { kind: "ok", token: "session" });
    globalThis.fetch = async () => respond(200, { ok: true });
    assert.equal((await call()).kind, "unreachable");
  }
  globalThis.fetch = originalFetch;
  console.log("a198-email-sign-in helper: ok");
} finally {
  await rm(out, { recursive: true, force: true });
}

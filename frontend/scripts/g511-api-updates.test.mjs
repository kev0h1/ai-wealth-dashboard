import assert from "node:assert/strict";
import { build } from "esbuild";
import { mkdtemp, rm } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";

const out = await mkdtemp(path.resolve(".g511-api-"));
try {
  await build({ stdin: { contents: 'export {api} from "./lib/api";export {upcomingUpdates} from "./lib/upcomingUpdates";export {cachedVerdict,fetchVerdictData} from "./lib/verdictCache";', resolveDir: process.cwd() }, bundle: true, platform: "node", format: "esm", packages: "external", outfile: path.join(out, "fixture.mjs"), plugins: [{ name: "session", setup(b) {
    b.onResolve({ filter: /^\.\/auth$/ }, () => ({ path: "auth", namespace: "session" }));
    b.onLoad({ filter: /.*/, namespace: "session" }, () => ({ contents: 'export const getToken=()=>globalThis.testToken;' }));
  } }] });
  globalThis.testToken = "fictional-user-a";
  globalThis.window = { location: { pathname: "/upcoming" }, dispatchEvent() {} };
  const { api, upcomingUpdates: journal, cachedVerdict, fetchVerdictData } = await import(pathToFileURL(path.join(out, "fixture.mjs")));
  const calls = [];
  let handler;
  globalThis.fetch = async (url, init = {}) => {
    const request = { path: new URL(url, "http://fixture").pathname.replace(/^\/api/, ""), ...init };
    calls.push(request);
    return handler(request);
  };
  const ok = value => new Response(JSON.stringify(value), { status: 200, headers: { "content-type": "application/json" } });
  const deferred = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; };
  const until = async predicate => { for (let i = 0; i < 50 && !predicate(); i++) await new Promise(r => setTimeout(r, 1)); assert.ok(predicate(), "request reached expected stage"); };

  for (const mutate of [() => api.skipUpcomingOccurrence("phone", "2026-12-15"), () => api.dismissRecurring("rent")]) {
    journal.reset();
    const saving = deferred();
    handler = request => request.method === "POST" ? saving.promise : ok({ data_version: 1 });
    await fetchVerdictData(0);
    assert.ok(cachedVerdict(0), "confirmed verdict is warm before the edit");
    const pending = mutate();
    assert.equal(cachedVerdict(0), null, "skip and dismissal invalidate Spend before their request resolves");
    saving.resolve(ok({ ok: true, data_version: 2 }));
    await pending;
    assert.equal(cachedVerdict(0), null, "acknowledgement keeps the old verdict retired");
  }
  journal.reset(); calls.length = 0;

  const write = deferred(); let gets = 0;
  handler = request => request.method === "POST" ? write.promise : ok({ data_version: ++gets === 1 ? 1 : 2 });
  const saving = api.editUpcoming({ key: "rent", date: "2026-12-15", new_amount: 80, scope: "one" });
  assert.equal(journal.snapshot().operations[0].sending, true, "optimistic journal begins before network dispatch");
  const reading = api.cashflow();
  await until(() => gets === 1);
  write.resolve(ok({ ok: true, data_version: 2, refreshing: true }));
  await saving;
  assert.equal((await reading).data_version, 2, "GET started before receipt retries the older response once");
  assert.equal(gets, 2);

  journal.reset(); calls.length = 0;
  handler = request => ok(request.method === "POST" ? { ok: true, data_version: 5, refreshing: true } : { data_version: 4 });
  await api.skipUpcomingOccurrence("phone", "2026-12-15");
  await assert.rejects(api.getToday(), /latest figures/);
  assert.equal(calls.filter(x => x.method === "POST").length, 1, "refresh failure never replays the mutation");
  assert.equal(calls.filter(x => !x.method).length, 2, "stale reads have one bounded retry");

  journal.reset(); calls.length = 0;
  const a = deferred(), b = deferred(); let posts = 0;
  handler = () => (++posts === 1 ? a.promise : b.promise);
  const first = api.editUpcoming({ key: "rent", date: "2026-12-15", new_amount: 70, scope: "one" });
  const second = api.editUpcoming({ key: "rent", date: "2026-12-15", new_amount: 60, scope: "one" });
  await until(() => posts === 1);
  a.resolve(ok({ ok: true })); await first;
  await until(() => posts === 2);
  b.resolve(ok({ ok: true, data_version: 7 })); await second;
  assert.equal(journal.accepts("cashflow", { data_version: 7 }), true, "later serial receipt verifies the earlier saved write");

  journal.reset(); calls.length = 0;
  const old = deferred(); handler = () => old.promise;
  const oldFirst = api.editUpcoming({ key: "rent", date: "2026-12-15", new_amount: 50, scope: "one" });
  const oldQueued = api.editUpcoming({ key: "rent", date: "2026-12-15", new_amount: 40, scope: "one" });
  // Attach handlers before allowing either rejection to become observable.
  const outcomes = Promise.allSettled([oldFirst, oldQueued]);
  await until(() => calls.length === 1);
  globalThis.testToken = "fictional-user-b"; journal.reset();
  old.resolve(ok({ ok: true, data_version: 8 }));
  assert.deepEqual((await outcomes).map(x => x.status), ["rejected", "rejected"]);
  assert.equal(calls.length, 1, "queued writes from the previous user never leave the browser");
  assert.equal(calls[0].headers.Authorization, "Bearer fictional-user-a");
  assert.equal(journal.snapshot().requiredVersion, 0, "old receipts cannot set the new user's floor");
  calls.length = 0;
  const offline = deferred(); handler = () => offline.promise;
  const oldRead = assert.rejects(api.cashflow(), /offline/);
  await until(() => calls.length === 1);
  globalThis.testToken = "fictional-user-c"; journal.reset();
  offline.resolve(Promise.reject(new TypeError("offline")));
  await oldRead;
  assert.equal(calls.length, 1, "network retry never crosses into a later session");
  console.log("G511 API: bounded stale retry, no write replay, serial receipts and auth isolation passed");
} finally {
  delete globalThis.window; delete globalThis.testToken;
  await rm(out, { recursive: true, force: true });
}

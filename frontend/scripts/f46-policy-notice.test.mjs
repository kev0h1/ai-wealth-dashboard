import assert from "node:assert/strict";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createPolicyNoticeController, EMPTY_POLICY_NOTICE, policyDocumentLinks, policyEffectiveDate, showsPolicyNotice } from "../lib/policyNotice.ts";
import { PolicyNoticeCard, PolicyNoticeContent } from "../components/PolicyNoticeView.tsx";

const notice = id => ({ id, version: id, effective_date: "2099-01-01", documents: ["privacy", "terms"], summary: "A plain policy summary.", links: [{ document: "privacy", label: "Privacy Policy", url: "https://wealth.auriqltd.co.uk/privacy" }, { document: "terms", label: "Terms of Service", url: "https://wealth.auriqltd.co.uk/terms" }] });
const deferred = () => { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; };
const tick = () => new Promise(resolve => setImmediate(resolve));
const a = notice("change-a"), b = notice("change-b");

// Account-scoped server state survives route remounts/reloads, with no browser
// persistence and no implicit acknowledgement just for reading/opening a link.
{
  let latest = a, reads = 0, posts = 0, clock = 0;
  const saved = new Set();
  const deps = { read: async () => { reads++; return saved.has(latest.id) ? null : latest; }, acknowledge: async id => { posts++; saved.add(id); return { acknowledged: true }; }, current: () => true, now: () => clock };
  const first = createPolicyNoticeController(deps);
  await first.start();
  assert.equal(first.getSnapshot().notice.id, a.id);
  assert.equal(posts, 0, "viewing is not acknowledgement");
  await Promise.all([first.refresh(), first.refresh()]);
  assert.equal(reads, 1, "resume/focus/route bursts are throttled");
  assert.equal(await first.dismiss(), true);
  await tick();
  assert.equal(first.getSnapshot().notice, null);
  assert.equal(first.getSnapshot().message, "Policy update dismissed.", "refresh retains the accessible success message");
  assert.equal(posts, 1);
  first.stop();
  const remount = createPolicyNoticeController(deps);
  await remount.start();
  assert.equal(remount.getSnapshot().notice, null, "server acknowledgement survives remount");
  latest = b; clock += 60_000;
  await remount.refresh();
  assert.equal(remount.getSnapshot().notice.id, b.id, "a newer change is shown separately");
  remount.stop();
}

// Busy/failed saves do not hide the card or allow duplicate writes. A 2xx
// without acknowledged:true is also a failed acknowledgement.
{
  const pending = deferred(); let posts = 0;
  const controller = createPolicyNoticeController({ read: async () => a, acknowledge: () => { posts++; return pending.promise; }, current: () => true });
  await controller.start();
  const saving = controller.dismiss();
  assert.equal(controller.getSnapshot().busy, true);
  assert.equal(await controller.dismiss(), false);
  assert.equal(posts, 1);
  pending.reject(Error("offline"));
  assert.equal(await saving, false);
  assert.equal(controller.getSnapshot().notice.id, a.id);
  assert.match(controller.getSnapshot().error, /Select Dismiss to try again/);
  controller.stop();
  const refused = createPolicyNoticeController({ read: async () => a, acknowledge: async () => ({ acknowledged: false }), current: () => true });
  await refused.start();
  assert.equal(await refused.dismiss(), false);
  assert.equal(refused.getSnapshot().notice.id, a.id);
  refused.stop();
}

// A GET started before the POST cannot resurrect the acknowledged change or
// overwrite a newer notice; a stale server response is suppressed too.
{
  const stale = deferred(), ack = deferred(), newer = deferred(); let reads = 0;
  const controller = createPolicyNoticeController({ read: () => { reads++; return reads === 1 ? Promise.resolve(a) : reads === 2 ? stale.promise : newer.promise; }, acknowledge: () => ack.promise, current: () => true });
  await controller.start();
  const oldRead = controller.refresh(true); await tick();
  const saving = controller.dismiss();
  ack.resolve({ acknowledged: true });
  assert.equal(await saving, true);
  await tick();
  newer.resolve(b); await tick();
  stale.resolve(a); await oldRead;
  assert.equal(controller.getSnapshot().notice.id, b.id);
  controller.stop();
  const cached = createPolicyNoticeController({ read: async () => a, acknowledge: async () => ({ acknowledged: true }), current: () => true });
  await cached.start(); await cached.dismiss(); await tick();
  assert.equal(cached.getSnapshot().notice, null);
  cached.stop();
}

// Logout, account switch, token replacement and locking invalidate old reads
// and writes. Strict Mode stop/start must also permit a fresh request.
{
  const old = deferred(); let current = true, reads = 0;
  const controller = createPolicyNoticeController({ read: () => { reads++; return reads === 1 ? old.promise : Promise.resolve(b); }, acknowledge: async () => ({ acknowledged: true }), current: () => current });
  const started = controller.start(); await tick(); current = false;
  old.resolve(a); await started;
  assert.equal(controller.getSnapshot().notice, null);
  assert.equal(controller.getSnapshot().checked, false, "an old session cannot ready the notice slot");
  assert.equal(await controller.dismiss(), false);
  controller.stop(); current = true; await controller.start();
  assert.equal(controller.getSnapshot().notice.id, b.id);
  controller.stop();
  const ack = deferred();
  const saving = createPolicyNoticeController({ read: async () => a, acknowledge: () => ack.promise, current: () => true });
  await saving.start(); const result = saving.dismiss(); saving.stop(); ack.resolve({ acknowledged: true });
  assert.equal(await result, false);
  assert.deepEqual(saving.getSnapshot(), EMPTY_POLICY_NOTICE);
  let forbiddenRead = false;
  const locked = createPolicyNoticeController({ read: async () => { forbiddenRead = true; return a; }, acknowledge: async () => ({ acknowledged: true }), current: () => false });
  await locked.start(); assert.equal(forbiddenRead, false); locked.stop();
}

// No notice/loading/read failure contributes no empty card. An unavailable
// read retries after the throttle window; concurrent reads share one request.
{
  let clock = 0, reads = 0; const reading = deferred();
  const controller = createPolicyNoticeController({ read: () => { reads++; if (reads === 1) throw Error("unavailable"); return reading.promise; }, acknowledge: async () => ({ acknowledged: true }), current: () => true, now: () => clock });
  const first = controller.start();
  assert.equal(controller.getSnapshot().checked, false, "the notice slot waits for the initial read");
  await first;
  assert.equal(controller.getSnapshot().notice, null);
  assert.equal(controller.getSnapshot().checked, true, "an unavailable policy notice leaves the slot usable");
  clock = 60_000;
  const one = controller.refresh(), two = controller.refresh();
  await tick(); assert.equal(reads, 2);
  reading.resolve(a); await Promise.all([one, two]);
  assert.equal(controller.getSnapshot().notice.id, a.id);
  controller.stop();
  assert.equal(controller.getSnapshot().checked, false, "unlock starts a new policy check");
}

for (const path of ["/", "/spend", "/accounts", "/settings", "/upcoming.html"]) assert.equal(showsPolicyNotice(path), true, path);
for (const path of [null, "/privacy", "/terms.html", "/design", "/design/policy-notice", "/ops", "/ops/people.html", "/oauth/consent", "/month/story"]) assert.equal(showsPolicyNotice(path), false, path);
assert.equal(policyEffectiveDate("2027-02-29"), null);
assert.equal(policyEffectiveDate("2028-02-29")?.toISOString(), "2028-02-29T00:00:00.000Z");
assert.equal(policyEffectiveDate("not-a-date"), null);
assert.equal(policyDocumentLinks({ ...a, links: [{ document: "privacy", label: "Unsafe", url: "javascript:alert(1)" }] }).length, 0);
assert.equal(policyDocumentLinks(a).length, 2, "real F45 absolute URLs remain readable");
const uat = { ...a, links: a.links.map(link => ({ ...link, url: link.url.replace("https://wealth.", "https://uat.wealth.") })) };
assert.equal(policyDocumentLinks(uat, "https://uat.wealth.auriqltd.co.uk").length, 2);
assert.equal(policyDocumentLinks(uat).length, 0, "reject a different deployment origin");
assert.equal(policyDocumentLinks({ ...a, links: [{ document: "privacy", label: "Policy", url: "/privacy" }] })[0].url, "https://wealth.auriqltd.co.uk/privacy", "relative paths are public on native too");
for (const url of ["https://evil.example/privacy", "https://wealth.auriqltd.co.uk/privacy?redirect=evil", "https://wealth.auriqltd.co.uk/privacy#other", "https://name:password@wealth.auriqltd.co.uk/privacy", "https://wealth.auriqltd.co.uk/elsewhere"]) assert.equal(policyDocumentLinks({ ...a, links: [{ document: "privacy", label: "Unsafe", url }] }).length, 0, url);

const render = (notice, patch = {}) => renderToStaticMarkup(React.createElement(PolicyNoticeCard, { state: { ...EMPTY_POLICY_NOTICE, notice, ...patch }, onDismiss() {} }));
assert.equal(render(null), "");
assert.match(render(a), /Our policies are changing/);
assert.match(render({ ...a, documents: ["terms"] }), /Our Terms are changing/);
assert.match(render({ ...a, documents: ["privacy"] }), /Our Privacy Policy is changing/);
assert.match(render({ ...a, effective_date: "2000-01-01" }), /Our policies have changed/);
assert.match(render({ ...a, documents: ["terms"], effective_date: "2000-01-01" }), /Our Terms have changed/);
assert.match(render({ ...a, effective_date: "2027-02-29" }), /Effective date not available/);
assert.match(render({ ...a, summary: '<script>unsafe()</script>' }), /&lt;script&gt;unsafe\(\)&lt;\/script&gt;/);
assert.doesNotMatch(render({ ...a, summary: '<script>unsafe()</script>' }), /<script/);
assert.match(render(a, { busy: true }), /disabled=""/);
assert.match(render(a, { error: "Try again" }), /role="status"/);

// C56 shares the top safe-area slot, with the policy and lock taking priority.
const renderSlot = (notice, locked = false) => renderToStaticMarkup(React.createElement(PolicyNoticeContent, {
  state: { ...EMPTY_POLICY_NOTICE, checked: true, notice },
  appUpdate: React.createElement("section", { "data-example-update": true }),
  onDismiss: async () => true,
  locked,
}, React.createElement("main", null, "Example app content")));
assert.match(renderSlot(null), /--page-safe-top:0px.*data-example-update.*Example app content/);
assert.doesNotMatch(renderSlot(a), /data-example-update/);
assert.doesNotMatch(renderSlot(null, true), /data-example-update|--page-safe-top/);

// Exercise the real transport, with synthetic auth and a stub network only.
// In particular, a fresh read cannot reuse another session's HTTP cache.
{
  const { api, API_BASE, resetUnauthorizedGate, setUnauthorizedHandler } = await import("../lib/api.ts");
  const { setTokenAsync, clearToken } = await import("../lib/auth.ts");
  const { setAppLocked } = await import("../lib/appLock.ts");
  const originalFetch = globalThis.fetch;
  const requests = []; let status = 200, unauthorized = 0;
  globalThis.fetch = async (url, options) => {
    requests.push({ url, options });
    return new Response(JSON.stringify(status === 200 ? String(url).endsWith("/acknowledge") ? { acknowledged: true } : { notice: a } : { detail: "Session expired" }), { status, headers: { "Content-Type": "application/json" } });
  };
  try {
    await setTokenAsync("f46-synthetic-session");
    assert.equal((await api.getPolicyNotice()).notice.id, a.id);
    assert.equal(requests[0].url, `${API_BASE}/policy-notice`);
    assert.equal(requests[0].options.cache, "no-store");
    assert.equal(requests[0].options.headers.Authorization, "Bearer f46-synthetic-session");
    assert.ok(requests[0].options.signal instanceof AbortSignal);
    await api.acknowledgePolicyNotice("change/a?b");
    assert.equal(requests[1].url, `${API_BASE}/policy-notice/change%2Fa%3Fb/acknowledge`);
    assert.equal(requests[1].options.method, "POST");
    assert.equal(requests[1].options.headers.Authorization, "Bearer f46-synthetic-session");
    assert.ok(requests[1].options.signal instanceof AbortSignal);
    setAppLocked(true);
    await assert.rejects(api.getPolicyNotice());
    await assert.rejects(api.acknowledgePolicyNotice(a.id));
    assert.equal(requests.length, 2, "the shared lock gate prevents all notice traffic");
    setAppLocked(false); status = 401;
    resetUnauthorizedGate(); setUnauthorizedHandler(() => { unauthorized++; });
    await assert.rejects(api.getPolicyNotice());
    assert.equal(unauthorized, 1, "the normal session-revocation handler runs");
  } finally {
    setAppLocked(false); clearToken(); setUnauthorizedHandler(null); resetUnauthorizedGate(); globalThis.fetch = originalFetch;
  }
}
console.log("F46: server acknowledgement, read/write races, session/lock fences, retry, route scope, dates and safe production rendering passed.");

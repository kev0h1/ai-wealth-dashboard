// F28: production consent screen (F23 variant A) sends exactly the user's scope selection.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import React, { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import OAuthConsentCard from "../app/oauth/consent/OAuthConsentCard.tsx";
import { buildDecisionBody, grantedScopesFor, toggleScope, scopeDisclosure } from "../lib/oauthScopes.ts";

const scopes = [
  { scope: "accounts:read", description: "short a" },
  { scope: "plans:read", description: "short p" },
  { scope: "insights:read", description: "short i" },
];
const requested = scopes.map((s) => s.scope);

// Selection helpers
assert.deepEqual(toggleScope(requested, "plans:read"), ["accounts:read", "insights:read"]);
assert.deepEqual(toggleScope(["accounts:read"], "plans:read"), ["accounts:read", "plans:read"]);
assert.deepEqual(grantedScopesFor(requested, ["insights:read", "accounts:read", "evil:write"]), ["accounts:read", "insights:read"]);
assert.deepEqual(grantedScopesFor(requested, []), []);

// Decision payload: approve names the subset, deny sends none.
assert.deepEqual(buildDecisionBody("r1", true, ["accounts:read"]), { req_id: "r1", approve: true, granted_scopes: ["accounts:read"] });
assert.deepEqual(buildDecisionBody("r1", false, ["accounts:read"]), { req_id: "r1", approve: false });
assert.equal("granted_scopes" in buildDecisionBody("r1", false), false);

// api.decideOAuthRequest posts that payload to /oauth/decision.
globalThis.window ??= { location: { origin: "http://localhost" } };
const calls = [];
globalThis.fetch = async (url, init) => {
  calls.push({ url: String(url), body: JSON.parse(init.body) });
  return { ok: true, json: async () => ({ redirect: "https://x.example/cb" }) };
};
const { api } = await import("../lib/api.ts");
await api.decideOAuthRequest("r9", true, ["plans:read"]);
await api.decideOAuthRequest("r9", false);
assert.ok(calls[0].url.endsWith("/oauth/decision"));
assert.deepEqual(calls[0].body, { req_id: "r9", approve: true, granted_scopes: ["plans:read"] });
assert.deepEqual(calls[1].body, { req_id: "r9", approve: false });

// Disclosure: known scopes use the approved detailed copy; unknown fall back to the API text.
assert.equal(scopeDisclosure("accounts:read", "x").title, "Account information and balances");
assert.deepEqual(scopeDisclosure("future:read", "From the API"), { title: "future:read", description: "From the API" });

// Rendered markup: real API values, no scope ticked by default (F51), Approve and Deny, no fixtures.
const html = renderToStaticMarkup(h(OAuthConsentCard, {
  clientName: "Claude", redirectHost: "claude.ai", scopes, onApprove() {}, onDeny() {},
}));
assert.equal((html.match(/type="checkbox"/g) || []).length, 3);
assert.equal((html.match(/checked=""/g) || []).length, 0);
// F51: nothing pre-selected, so Allow is disabled and the count line says so.
assert.match(html, /0 of 3 selected\. No data will be shared\./);
{
  const allowTag = html.match(/<button[^>]*>(?:<!-- -->)?Allow selected data<\/button>/)[0];
  assert.match(allowTag, /disabled=""/);
  const denyTag = html.match(/<button[^>]*>Deny<\/button>/)[0];
  assert.doesNotMatch(denyTag, /disabled=""/);
}
// F51: provider-specific processing sentence, exact copy, per assistant.
const CLAUDE_NOTICE = "Anthropic processes this in the EEA and may move it to the United States under its own rules. Data already shared cannot be recalled.";
const CHATGPT_NOTICE = "OpenAI processes this in the United States under its own rules; by continuing you agree to that transfer. Data already shared cannot be recalled.";
assert.ok(html.includes(CLAUDE_NOTICE));
assert.doesNotMatch(html, /OpenAI processes/);
const chatgptHtml = renderToStaticMarkup(h(OAuthConsentCard, { clientName: "ChatGPT", redirectHost: "chatgpt.com", scopes, onApprove() {}, onDeny() {} }));
assert.ok(chatgptHtml.includes(CHATGPT_NOTICE));
assert.doesNotMatch(chatgptHtml, /Anthropic processes/);
const unknownHtml = renderToStaticMarkup(h(OAuthConsentCard, { clientName: "Other", redirectHost: "x.example", scopes, onApprove() {}, onDeny() {} }));
assert.doesNotMatch(unknownHtml, /data-mcp-processing|Anthropic processes|OpenAI processes/);
assert.match(html, />claude\.ai</);
assert.match(html, />Claude</);
assert.match(html, /Allow selected data/);
assert.match(html, />Deny</);
assert.match(html, /Before you share/);
assert.match(html, /Sorted checks which assistants can connect, but does not control how (<!-- -->)?Claude(<!-- -->)? keeps or uses your data/);
assert.match(html, /and Finexer has not assessed it/);
assert.doesNotMatch(html, /not been assessed by Sorted/);
assert.match(html, /cannot be recalled/);
assert.match(html, /received through Finexer/);
assert.match(html, /Only continue if you started this connection from your assistant\./);
assert.doesNotMatch(html, /Fictional|Northstar|Preview only|Verified host/);
assert.doesNotMatch(html, /violet|red-|from-indigo|bg-gradient/);
assert.doesNotMatch(html, /—/);
// Variant A fix: no rules directly above "Before you share" (the permissions list keeps only its top rule).
const beforeWarning = html.slice(0, html.indexOf("data-mcp-warning"));
assert.equal((beforeWarning.match(/last:border-b-0/g) || []).length, 3);
assert.match(html.slice(html.indexOf("data-mcp-warning") - 40, html.indexOf("data-mcp-warning")), /<section/);

// Busy state disables everything.
const busy = renderToStaticMarkup(h(OAuthConsentCard, { clientName: "Claude", redirectHost: "claude.ai", scopes, onApprove() {}, onDeny() {}, busy: true }));
assert.equal((busy.match(/disabled=""/g) || []).length, 5);

// Interaction: shallow-render the card with a stub hook dispatcher, walk the element tree,
// and drive the real onChange/onClick handlers (no DOM library is installed).
function shallow(props, state) {
  const internals = React.__CLIENT_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE;
  const prev = internals.H;
  let current = state;
  internals.H = { useState: (init) => {
    if (current === undefined) current = typeof init === "function" ? init() : init;
    return [current, (v) => { current = typeof v === "function" ? v(current) : v; }];
  } };
  try {
    const tree = OAuthConsentCard(props);
    return { tree, get state() { return current; } };
  } finally { internals.H = prev; }
}
function walk(node, visit) {
  if (Array.isArray(node)) return node.forEach((n) => walk(n, visit));
  if (!node || typeof node !== "object" || !node.props) return;
  visit(node);
  walk(node.props.children, visit);
}
function drive(selectionToggles) {
  const approved = [];
  const props = { clientName: "Claude", redirectHost: "claude.ai", scopes, onApprove: (g) => approved.push(g), onDeny() { approved.push("DENY"); } };
  let state;
  for (const scope of selectionToggles) {
    const r = shallow(props, state);
    walk(r.tree, (n) => { if (n.type === "input" && n.props.id === `scope-${scope}`) n.props.onChange(); });
    state = r.state;
  }
  const r = shallow(props, state);
  const buttons = {};
  walk(r.tree, (n) => { if (n.type === "button") buttons[n.props.children === "Deny" ? "deny" : "approve"] = n.props; });
  return { buttons, approved };
}
{
  // F51: untouched -> nothing selected, Allow disabled
  const untouched = drive([]);
  assert.equal(untouched.buttons.approve.disabled, true);
  // tick two -> Approve passes exactly those, in request order
  const { buttons, approved } = drive(["insights:read", "accounts:read"]);
  assert.equal(buttons.approve.disabled, false);
  buttons.approve.onClick();
  assert.deepEqual(approved, [["accounts:read", "insights:read"]]);
  // tick then untick -> back to disabled
  const none = drive(["plans:read", "plans:read"]);
  assert.equal(none.buttons.approve.disabled, true);
  // tick one
  const one = drive(["plans:read"]);
  assert.equal(one.buttons.approve.disabled, false);
  one.buttons.approve.onClick();
  assert.deepEqual(one.approved, [["plans:read"]]);
  // Deny works and passes no grant
  one.buttons.deny.onClick();
  assert.equal(one.approved[1], "DENY");
  // tick all three -> all requested
  const all = drive(requested);
  all.buttons.approve.onClick();
  assert.deepEqual(all.approved, [requested]);
}

// Client wires the card's selection into the decision, and the preview is gone.
const client = readFileSync(new URL("../app/oauth/consent/OAuthConsentClient.tsx", import.meta.url), "utf8");
assert.match(client, /onApprove=\{\(granted\) => decide\(true, granted\)\}/);
console.log("f28 consent scopes ok");

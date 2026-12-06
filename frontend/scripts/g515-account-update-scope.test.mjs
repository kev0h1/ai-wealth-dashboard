import assert from "node:assert/strict";
import {
  createUpcomingUpdates,
  responseAffectedAccountIds,
  upcomingFiguresPending,
  upcomingPendingAccountIds,
} from "../lib/upcomingUpdates.ts";

const ids = value => new Set(value);
const same = (actual, expected, label) => assert.deepEqual(ids(actual), ids(expected), label);
const cash = version => ({ data_version: version, upcoming_bills: [], upcoming_income: [] });
const today = version => ({ data_version: version });
const receipt = (version, affected_account_ids) => ({ ok: true, data_version: version, ...(affected_account_ids === undefined ? {} : { affected_account_ids }) });
const owned = ["account-a", "account-b", "account-c"];
const pending = (store, ...payloads) => upcomingPendingAccountIds(store.snapshot(), owned, ...payloads);

// Response parsing is deliberately exact: opaque identifiers must not be altered.
assert.deepEqual(responseAffectedAccountIds(receipt(2, [])), []);
assert.deepEqual(responseAffectedAccountIds(receipt(2, [" a ", "B/2"])), [" a ", "B/2"]);
for (const bad of [undefined, null, {}, { affected_account_ids: null }, { affected_account_ids: ["a", 2] }, { affected_account_ids: [""] }, { affected_account_ids: [" "] }]) {
  assert.equal(responseAffectedAccountIds(bad), null, `unknown scope: ${JSON.stringify(bad)}`);
}

// Sending operations conservatively hold every presented account.
{
  const store = createUpcomingUpdates();
  const op = store.begin({ kind: "edit", key: "rent", date: "2026-12-15", new_amount: 80 });
  same(pending(store, cash(1), today(1)), owned, "before acknowledgement all accounts wait");
  store.acknowledge(op, receipt(2, ["account-a"]));
  same(pending(store, cash(1), today(1)), ["account-a"], "acknowledged scope narrows to A");
}

// Linked accounts remain pending as a union, while unrelated accounts stay ready.
{
  const store = createUpcomingUpdates();
  const op = store.begin({ kind: "skip", key: "phone", date: "2026-12-15" });
  store.acknowledge(op, receipt(2, ["account-a", "account-b"]));
  same(pending(store, cash(1), today(1)), ["account-a", "account-b"], "linked receipt scopes only A and B");
  assert.equal(upcomingFiguresPending(store.snapshot(), cash(1), today(1)), true, "global total remains pending");
}

// Missing, foreign and malformed scopes are intentionally all-account conservative; an explicit empty list is not.
for (const scope of [undefined, null, ["not-owned"], ["account-a", "not-owned"], ["account-a", 7], [""]]) {
  const store = createUpcomingUpdates();
  const op = store.begin({ kind: "edit", key: "rent", date: "2026-12-15", new_amount: 80 });
  store.acknowledge(op, receipt(2, scope));
  same(pending(store, cash(1), today(1)), owned, `unknown scope holds all: ${JSON.stringify(scope)}`);
}
{
  const store = createUpcomingUpdates();
  const op = store.begin({ kind: "edit", key: "rent", date: "2026-12-15", new_amount: 80 });
  store.acknowledge(op, receipt(2, []));
  same(pending(store, cash(1), today(1)), [], "explicit empty scope holds no account");
  assert.equal(upcomingFiguresPending(store.snapshot(), cash(1), today(1)), true, "total still waits for the acknowledged write");
}

// Floors are per operation and per presented resource, then unioned by affected account.
{
  const store = createUpcomingUpdates();
  const a = store.begin({ kind: "edit", key: "a", date: "2026-12-15", new_amount: 1 });
  const b = store.begin({ kind: "edit", key: "b", date: "2026-12-15", new_amount: 1 });
  store.acknowledge(a, receipt(10, ["account-a"]));
  store.acknowledge(b, receipt(11, ["account-b"]));
  same(pending(store, cash(10), today(10)), ["account-b"], "A is current at 10 while B waits for 11");
  same(pending(store, cash(11), today(10)), ["account-b"], "B@11 also waits for its older Today payload");
  same(pending(store, cash(11), today(11)), [], "both resources at the floor settle both accounts");
}

// An unverified acknowledgement preserves scope until a later causal receipt proves a version.
{
  const store = createUpcomingUpdates();
  const old = store.begin({ kind: "edit", key: "a", date: "2026-12-15", new_amount: 1 });
  store.acknowledge(old, { ok: true, affected_account_ids: ["account-a"] });
  same(pending(store, cash(99), today(99)), ["account-a"], "missing stamp keeps known A pending");
  const later = store.begin({ kind: "edit", key: "b", date: "2026-12-15", new_amount: 1 });
  store.acknowledge(later, receipt(12, ["account-b"]));
  same(pending(store, cash(11), today(11)), ["account-a", "account-b"], "later receipt must preserve the earlier scoped account");
  same(pending(store, cash(12), today(12)), [], "later causal confirmation settles the earlier unverified A without widening its scope");
}
{
  const store = createUpcomingUpdates();
  const op = store.begin({ kind: "edit", key: "a", date: "2026-12-15", new_amount: 1 });
  store.acknowledge(op, { ok: true });
  same(pending(store, cash(99), today(99)), owned, "unknown unverified scope remains all accounts");
  const later = store.begin({ kind: "skip", key: "b", date: "2026-12-15" });
  store.acknowledge(later, receipt(100, ["account-b"]));
  same(pending(store, cash(99), today(99)), owned, "a later scoped receipt must preserve an earlier all-account scope");
  same(pending(store, cash(100), today(100)), [], "a later causal floor can settle the earlier all-account receipt");
}

// Account ownership can change after a settled receipt without reviving old work.
{
  const store = createUpcomingUpdates();
  const op = store.begin({ kind: "skip", key: "old", date: "2026-12-15" });
  store.acknowledge(op, receipt(2, ["removed-account"]));
  same(pending(store, cash(2), today(2)), [], "settled receipt skips ownership validation");
}

// Independent writes can acknowledge in reverse order without losing either scope.
{
  const store = createUpcomingUpdates();
  const a = store.begin({ kind: "skip", key: "a", date: "2026-12-15" });
  const b = store.begin({ kind: "skip", key: "b", date: "2026-12-15" });
  store.acknowledge(b, receipt(11, ["account-b"]));
  same(pending(store, cash(10), today(10)), owned, "A's unacknowledged scope still holds every account");
  store.acknowledge(a, receipt(10, ["account-a"]));
  same(pending(store, cash(10), today(10)), ["account-b"], "reverse acknowledgements keep each account's own floor");
}

// Failure and reset remove only their own live work; settled old operations never re-pend.
{
  const store = createUpcomingUpdates();
  const a = store.begin({ kind: "edit", key: "a", date: "2026-12-15", new_amount: 1 });
  const b = store.begin({ kind: "edit", key: "b", date: "2026-12-15", new_amount: 1 });
  store.acknowledge(a, receipt(2, ["account-a"]));
  store.fail(b);
  same(pending(store, cash(1), today(1)), ["account-a"], "failed B does not hold A or C");
  same(pending(store, cash(2), today(2)), [], "settled A does not re-pend");
  const live = store.begin({ kind: "edit", key: "c", date: "2026-12-15", new_amount: 1 });
  assert.ok(live);
  store.reset();
  same(pending(store, cash(1), today(1)), [], "reset epoch clears all pending accounts");
}

// Zero is not a successful acknowledgement and card-terms without scope is conservative.
{
  const store = createUpcomingUpdates();
  const op = store.begin({ kind: "card-amount", key: "card-statement:card:close", date: "2026-12-15", new_amount: 1 });
  store.acknowledge(op, receipt(0, null));
  same(pending(store, cash(99), today(99)), owned, "zero version and null card-terms scope remain all-account pending");
}

console.log("g515-account-update-scope: per-account pending scope passed");

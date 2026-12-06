import assert from "node:assert/strict";
import { groupUpcomingAccountRows } from "../lib/upcomingAccountSections.ts";

const row = (id, value, { updating = false, pending, requiresMove = false } = {}) => ({
  id, bank: "Northbridge", name: id, opening: value, income: 0, transfersIn: 0, outgoing: 0, closing: value,
  shortfall: value < 0 ? -value : 0, status: value < 0 ? "short" : "covered", firstShortDate: null,
  hasUnassignedIncome: false, events: [], updating,
  position: { availability: pending ? undefined : { kind: "ready", value, working: null, requiresMove }, availabilityPending: pending },
});
const ids = rows => rows.map(item => item.account.id);
const call = (accounts, previous) => groupUpcomingAccountRows(accounts, [], "ready", previous);
const assertGroups = (groups, attention, fine, message) => {
  assert.deepEqual(ids(groups.attention), attention, `${message}: attention`);
  assert.deepEqual(ids(groups.fine), fine, `${message}: fine`);
};

// Initial classification uses the current ordinary snapshot: risk first, then other attention, then fine.
{
  const groups = call([row("fine", 8), row("move", 2, { requiresMove: true }), row("risk", -5), row("unknown", 0, { pending: "unavailable" })]);
  assertGroups(groups, ["risk", "move", "unknown"], ["fine"], "initial settled classification");
  assert.equal(groups.attention[0].settled.risk, true);
  assert.equal(groups.attention[1].settled.attention, true);
  assert.equal(groups.fine[0].settled.hasAvailable, true);
}

// A frozen Checking row retains its previous section, risk rank and order even when the raw incoming value is hostile.
{
  const before = call([row("fine", 8), row("risk", -5), row("attention", 2, { requiresMove: true })]);
  const after = call([
    row("attention", -99, { updating: true, pending: "checking" }),
    row("fine", -99, { updating: true, pending: "checking" }),
    row("risk", 99, { updating: true, pending: "checking" }),
  ], before);
  assertGroups(after, ["risk", "attention"], ["fine"], "pending rows retain prior groups and ranks");
  assert.equal(after.attention[0].settled.risk, true, "prior risk remains risk while pending");
  assert.equal(after.fine[0].settled.attention, false, "prior fine does not jump on hostile raw value");
}

// Settled changes move exactly once, while a partial settle leaves unrelated updating rows frozen.
{
  const before = call([row("fine", 8), row("risk", -5), row("held", 3)]);
  const partial = call([row("risk", 9), row("fine", -2), row("held", -40, { updating: true, pending: "checking" })], before);
  assertGroups(partial, ["fine"], ["held", "risk"], "only settled rows move sections and arrivals append");
  const settled = call([row("risk", 9), row("fine", -2), row("held", -40)], partial);
  assertGroups(settled, ["fine", "held"], ["risk"], "held row moves once after it settles");
}

// With no history, an ordinary updating positive row starts fine, while an unavailable one starts attention.
{
  const groups = call([row("initial-updating", 5, { updating: true }), row("initial-unknown", 0, { updating: true, pending: "unavailable" })]);
  assertGroups(groups, ["initial-unknown"], ["initial-updating"], "initial pending classification is ordinary, not a fabricated prior state");
}

// Existing rows whose section and rank do not change preserve their prior relative order, regardless of new input order.
{
  const before = call([row("r1", -1), row("r2", -2), row("f1", 1), row("f2", 2)]);
  const reversed = call([row("f2", 2), row("r2", -2), row("f1", 1), row("r1", -1)], before);
  assertGroups(reversed, ["r1", "r2"], ["f1", "f2"], "unchanged rows remain stable");
}

// Gaining a stored Available figure does not change a healthy account's fine status.
{
  const legacy = { ...row("legacy-fine", 8), position: undefined };
  const before = call([legacy, row("stored-fine", 9)]);
  assertGroups(before, [], ["legacy-fine", "stored-fine"], "legacy and stored healthy readings share the fine status");
  assert.equal(before.fine[0].settled.hasAvailable, false);
  const pending = call([row("stored-fine", 9), row("legacy-fine", 8, { updating: true })], before);
  assert.equal(pending.fine[0].settled.hasAvailable, false, "pending keeps the last settled availability qualifier");
  const after = call([row("stored-fine", 9), row("legacy-fine", 8)], pending);
  assertGroups(after, [], ["legacy-fine", "stored-fine"], "a newly available figure does not change the fine status or order");
  assert.equal(after.fine[0].settled.hasAvailable, true);
}

// Within attention, only settled rows may change between move and risk rank buckets.
{
  const before = call([row("move", 2, { requiresMove: true }), row("risk", -2)]);
  const frozen = call([row("move", -2, { updating: true, pending: "checking" }), row("risk", 2, { updating: true, pending: "checking", requiresMove: true })], before);
  assertGroups(frozen, ["risk", "move"], [], "pending attention ranks hold their prior ordering");
  const settled = call([row("move", -2), row("risk", 2, { requiresMove: true })], frozen);
  assertGroups(settled, ["move", "risk"], [], "settled move-to-risk and risk-to-move ranks change once");
}

// Rank changes are honoured only after the row settles: fine becomes risk and risk becomes fine.
{
  const before = call([row("risk", -4), row("fine", 4)]);
  const frozen = call([row("risk", 4, { updating: true, pending: "checking" }), row("fine", -4, { updating: true, pending: "checking" })], before);
  assertGroups(frozen, ["risk"], ["fine"], "pending rank changes are held");
  const settled = call([row("risk", 4), row("fine", -4)], frozen);
  assertGroups(settled, ["fine"], ["risk"], "settled rank changes apply");
}

// A new pending row joins after existing peers in its initial destination bucket.
{
  const before = call([row("existing", 4)]);
  const next = call([row("new-pending", 3, { updating: true }), row("existing", 4)], before);
  assertGroups(next, [], ["existing", "new-pending"], "new pending positive appends after an existing fine row");
}

// A suggested outgoing move does not by itself make a positive Available account attention-worthy.
{
  const outgoing = row("outgoing-move", 6);
  outgoing.position.earmarksOut = [{ toAccountId: "receiver", toName: "Savings", amount: 20 }];
  const groups = call([outgoing]);
  assert.equal(groups.fine[0].reading.moves[0].amount, -20, "fixture contains a real outgoing earmark");
  assertGroups(groups, [], ["outgoing-move"], "outgoing suggested move remains fine");
}

// Move-needed availability is attention, while ordinary outgoing projections remain fine when Available is positive.
{
  const groups = call([row("move", 1, { requiresMove: true }), row("ordinary", 1)]);
  assertGroups(groups, ["move"], ["ordinary"], "requires-move is attention without inventing a risk");
}

// New rows append in source order to their destination rank bucket; removed ids do not survive history.
{
  const before = call([row("old-risk", -1), row("old-fine", 1)]);
  const next = call([row("new-fine-a", 2), row("old-risk", -1), row("new-risk", -2), row("new-fine-b", 3)], before);
  assertGroups(next, ["old-risk", "new-risk"], ["new-fine-a", "new-fine-b"], "new source order and removed rows");
  assert.ok(!ids(next.attention).includes("old-fine") && !ids(next.fine).includes("old-fine"), "removed account has no ghost row");
}

// No history is a clean initial ordering; empty inputs are inert and do not mutate a prior result.
{
  const source = [row("b", 1), row("a", -1)];
  const before = structuredClone(source);
  const fresh = call(source);
  assertGroups(fresh, ["a"], ["b"], "no history uses normal input/risk classification");
  const empty = call([], fresh);
  assertGroups(empty, [], [], "empty result");
  assertGroups(fresh, ["a"], ["b"], "previous groups stay immutable");
  assert.deepEqual(source, before, "input account summaries are not mutated");
}

console.log("g516-account-sections: stable groups passed");

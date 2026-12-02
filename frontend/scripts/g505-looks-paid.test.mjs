// Synthetic server payloads exercise the complete due -> looks paid -> due
// lifecycle and the actual production rows, details and account working.
import assert from "node:assert/strict";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Landmark } from "../lib/phosphorIcons.tsx";
import { upcomingPaymentLists, LOOKS_PAID_COPY } from "../lib/looksPaid.ts";
import { walkUpcomingAccounts, upcomingAccountAssessment } from "../lib/upcomingAccountWalk.ts";
import { accountsWithPeriodActivity } from "../lib/upcomingAccounts.ts";
import { getUpcomingStatus, canDismissUpcomingOccurrence } from "../lib/upcomingAttention.ts";
import { BalancesHiddenContext } from "../lib/balancesHidden.tsx";
import UpcomingAttentionDay from "../components/upcoming/UpcomingAttentionDay.tsx";
import UpcomingAccountDetails from "../components/upcoming/UpcomingAccountDetails.tsx";
import UpcomingRowDetails from "../components/upcoming/UpcomingRowDetails.tsx";
import { PaymentActions } from "../components/upcoming/UpcomingDetailFlow.tsx";

const end = Date.parse("2026-12-27");
const payment = {
  name: "Home broadband", display_name: "Home broadband", amount: 80.25,
  expected_date: "2026-12-01", occurrence_id: "2026-12-01", days_away: 0,
  account_id: "household", account_name: "Household account", account_bank: "Example bank",
  account_balance: 20, category: "Bills", kind: "commitment",
};
const cashflow = (due = [], looksPaid = []) => ({ upcoming_bills: due, upcoming_income: [], internal_inflows: [], looks_paid_bills: looksPaid });
const walk = data => walkUpcomingAccounts(data, end);
const render = (view, hidden = false) => renderToStaticMarkup(h(BalancesHiddenContext.Provider, { value: hidden }, view));
const text = html => html.replace(/<[^>]+>/g, " ").replace(/&#x27;|&#39;/g, "'").replace(/&amp;/g, "&").replace(/\s+/g, " ");

// Old payloads and an ordinary overdue prediction remain due. A low balance
// alone never makes the browser guess that a payment has left.
const oldPayload = { upcoming_bills: [payment], upcoming_income: [] };
assert.deepEqual(upcomingPaymentLists(oldPayload), { dueBills: [payment], looksPaidBills: [] });
assert.equal(walk(oldPayload).accounts[0].outgoing, 80.25);
assert.equal(walk(oldPayload).accounts[0].shortfall, 60.25);

const marked = { ...payment, looks_paid: true, pending: true, days_past_due: 6 };
const markedPayload = cashflow([], [marked]);
const markedWalk = walk(markedPayload);
const summary = markedWalk.accounts[0];
assert.equal(summary.outgoing, 0, "looks paid is excluded from payments to come");
assert.equal(summary.closing, 20, "the already-reduced balance is not debited again");
assert.equal(summary.status, "covered");
assert.equal(summary.shortfall, 0);
assert.equal(summary.events.length, 1, "an account with only looks-paid activity remains visible");
assert.equal(accountsWithPeriodActivity(markedWalk.accounts).length, 1);
assert.equal(summary.events[0].looksPaid, true);
assert.equal(summary.events[0].amount, -80.25, "the payment's own signed amount is retained");
assert.equal(summary.events[0].after, 20);
assert.equal(summary.events[0].source, marked, "account drill-in retains the exact list source");
assert.equal(summary.events[0].credited, undefined, "this is not uncredited income");
assert.equal(markedWalk.atRisk.length, 0);
assert.equal(markedWalk.coverage.size, 0);

// The same occurrence cannot show twice, including after a date edit, but a
// different occurrence or the same payee on a different account stays due.
const edited = { ...marked, expected_date: "2026-12-02" };
const next = { ...payment, expected_date: "2026-12-08", occurrence_id: "2026-12-08", amount: 25, days_away: 7 };
const otherAccount = { ...payment, account_id: "other", account_balance: 100 };
const mixed = cashflow([payment, next, otherAccount, marked], [edited, edited]);
assert.deepEqual(upcomingPaymentLists(mixed), { dueBills: [next, otherAccount], looksPaidBills: [edited] });
const mixedWalk = walk(mixed);
const household = mixedWalk.accounts.find(account => account.id === "household");
assert.equal(household.outgoing, 25);
assert.equal(household.closing, -5);
assert.equal(household.shortfall, 5, "a separate real shortfall remains visible");
assert.equal(mixedWalk.atRisk.length, 1);
assert.equal(mixedWalk.atRisk[0], next);
assert.equal(mixedWalk.accounts.find(account => account.id === "other").outgoing, 80.25);
assert.equal(walkUpcomingAccounts(markedPayload, end, [], new Set(["household"])).accounts.length, 0, "excluded accounts stay excluded");

// A server reversion requires no browser clock, dismissal or sticky state.
const reverted = walk(cashflow([payment]));
assert.equal(reverted.accounts[0].outgoing, 80.25);
assert.equal(reverted.accounts[0].closing, -60.25);
assert.equal(reverted.accounts[0].events.some(event => event.looksPaid), false);
assert.equal(walk(cashflow()).accounts.length, 0, "a posted/removed prediction leaves no ghost row");

const model = {
  rowKey: "looks-paid", type: "bill", name: payment.name, amount: payment.amount,
  expectedDate: payment.expected_date, accountLabel: "Example bank", category: "Bills",
  categoryColour: "#fb7185", CategoryIcon: Landmark,
  pending: true, daysPastDue: 6, after: { kind: "looks-paid" },
  ...upcomingAccountAssessment(marked, markedWalk),
};
assert.equal(model.isLooksPaid, true);
assert.equal(model.coverage, undefined);
assert.deepEqual(getUpcomingStatus({ ...model, flagged: true, atRisk: true }), { kind: "looksPaid", label: "Looks paid", tone: "neutral" }, "provisional state takes precedence over stale late/risk flags");
assert.equal(canDismissUpcomingOccurrence(model), false, "no overdue-dismiss action for a looks-paid occurrence");
const actions = text(render(h(PaymentActions, { payment: { id: "looks-paid", model, skip() {} }, navigation: { close() {} } })));
assert.equal(actions.trim(), "Done", "a provisional payment cannot open the prediction editor or skip action");

const covered = { ...model, rowKey: "due", name: "Next payment", amount: 12.34, isLooksPaid: false, pending: false, daysPastDue: 0, coverage: { shortfall: 0 }, assessment: undefined, after: { kind: "balance", value: 7.66 } };
const dayMarkup = render(h(UpcomingAttentionDay, { dayKeyIso: payment.expected_date, heading: "Today", rows: [model, covered], onOpen() {}, onDismiss() {} }));
assert.ok(text(dayMarkup).includes(LOOKS_PAID_COPY), "the hedged line is fully present on the real Upcoming row");
assert.match(dayMarkup, /1 covered payment · <span[^>]+>£12\.34/, "the folded due total excludes looks paid");
assert.ok(dayMarkup.indexOf('data-bill-key="looks-paid"') > dayMarkup.lastIndexOf("</details>"), "looks paid stays visible outside due folds");
assert.match(dayMarkup, /−£80\.25/, "the meaningful currency minus stays");
assert.match(dayMarkup, /Open details for Home broadband[^\"]*Looks paid/, "the row's accessible name includes the provisional state");
assert.doesNotMatch(dayMarkup.slice(dayMarkup.indexOf('data-bill-key="looks-paid"')), /Not recurring|Not left yet|Account short/);

const detail = text(render(h(UpcomingRowDetails, { model })));
assert.ok(detail.includes(LOOKS_PAID_COPY));
assert.match(detail, /not counted as due/);
assert.doesNotMatch(detail, /Before, in|After, in|Projected cash overall|Why is this still here|Not left yet|Coverage unavailable/);
const accountMarkup = render(h(UpcomingAccountDetails, { account: summary, periodLabel: "Payments through 27 Dec", onEvent() {} }));
assert.ok(text(accountMarkup).includes(LOOKS_PAID_COPY), "the real account activity row carries the same hedge");
assert.match(accountMarkup, /data-looks-paid="true"/);
assert.match(accountMarkup, /aria-label="Home broadband[^\"]*Looks paid/);
assert.match(accountMarkup, /Payments to come<\/dt><dd[^>]*><span[^>]*>£0/);
assert.doesNotMatch(accountMarkup, /Expected .*not counted until it is confirmed/);
const maskedAccount = render(h(UpcomingAccountDetails, { account: summary, periodLabel: "Payments through 27 Dec", onEvent() {} }), true);
assert.ok(text(maskedAccount).includes(LOOKS_PAID_COPY));
assert.doesNotMatch(maskedAccount, /80\.25|£20/, "account-sheet activity and accessible names respect Hide balances");

console.log("G505: server-only lifecycle, due totals, stable occurrence/account identity, real rows/details, signed amounts and masking pass.");

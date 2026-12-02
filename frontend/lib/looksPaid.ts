import type { CashflowData, UpcomingBill } from "./api";

export const LOOKS_PAID_LABEL = "Looks paid";
export const LOOKS_PAID_COPY = "Looks paid, the bank hasn't listed it yet";

function occurrenceKey(bill: UpcomingBill) {
  return JSON.stringify([bill.account_id ?? null, bill.name, bill.occurrence_id ?? bill.original_date ?? bill.expected_date]);
}

/** Read G504's state only. No amount, date or balance heuristic runs here.
 * Keep an occurrence visible once, even if a cached payload also lists it as
 * upcoming; its next occurrence and the same payee on another account stay due. */
export function upcomingPaymentLists(cashflow: Pick<CashflowData, "upcoming_bills" | "looks_paid_bills">) {
  const seen = new Set<string>();
  const looksPaidBills = [
    ...(cashflow.looks_paid_bills ?? []),
    ...cashflow.upcoming_bills.filter(bill => bill.looks_paid === true),
  ].filter(bill => {
    const key = occurrenceKey(bill);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  return {
    dueBills: cashflow.upcoming_bills.filter(bill => !seen.has(occurrenceKey(bill))),
    looksPaidBills,
  };
}

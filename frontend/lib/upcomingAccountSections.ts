import type { UpcomingAccountSummary } from "./upcomingAccounts";
import type { Plan } from "./upcomingPlans";
import { accountActionReading, rowNeedsAttention } from "./upcomingAccountPresentation";

export type UpcomingAccountSectionRow = {
  account: UpcomingAccountSummary;
  reading: ReturnType<typeof accountActionReading>;
  settled: { attention: boolean; risk: boolean; hasAvailable: boolean };
};

export type UpcomingAccountSections = {
  attention: UpcomingAccountSectionRow[];
  fine: UpcomingAccountSectionRow[];
};

/** G516: Checking is a temporary display state, never a new section or rank.
 * Retain only classification and order from the last settled result. Figures
 * and callbacks always use the currently supplied account, with no ghost rows. */
export function groupUpcomingAccountRows(
  accounts: readonly UpcomingAccountSummary[],
  plans: Plan[],
  plansStatus: "loading" | "error" | "ready",
  previous?: UpcomingAccountSections,
): UpcomingAccountSections {
  const priorRows = previous ? [...previous.attention, ...previous.fine] : [];
  const history = new Map(priorRows.map((row, index) => [row.account.id, { row, index }]));
  const rows = accounts.map((account, index) => {
    const reading = accountActionReading(account, plans, plansStatus);
    const prior = history.get(account.id);
    // On mounting during an update, the supplied stored reading is the only
    // available baseline. Remove the presentation marker for classification.
    const ordinary = account.updating && !prior ? accountActionReading({ ...account, updating: false }, plans, plansStatus) : reading;
    const settled = account.updating && prior ? prior.row.settled : {
      attention: rowNeedsAttention(ordinary) || ordinary.availability?.requiresMove === true,
      risk: ordinary.signal === "risk",
      hasAvailable: ordinary.available !== null,
    };
    const sameStatus = prior && prior.row.settled.attention === settled.attention && prior.row.settled.risk === settled.risk;
    // Changed or new accounts join the destination rank after existing peers.
    // A shuffled response cannot rearrange accounts with an unchanged status.
    return { account, reading, settled, order: sameStatus ? prior.index : priorRows.length + index };
  });
  const currentRow = ({ account, reading, settled }: (typeof rows)[number]): UpcomingAccountSectionRow => ({ account, reading, settled });
  return {
    attention: rows.filter(row => row.settled.attention)
      .sort((a, b) => Number(b.settled.risk) - Number(a.settled.risk) || a.order - b.order).map(currentRow),
    fine: rows.filter(row => !row.settled.attention).sort((a, b) => a.order - b.order).map(currentRow),
  };
}

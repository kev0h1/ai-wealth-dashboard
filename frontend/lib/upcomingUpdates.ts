import type { CashflowData } from "./api";
import type { UpcomingMutationTarget } from "./upcomingMutationContext";

export type UpcomingChange = {
  kind: "edit" | "skip" | "dismiss" | "restore" | "clear" | "rule" | "card-amount" | "card-clear";
  key: string;
  date?: string;
  new_date?: string | null;
  new_amount?: number | null;
  scope?: "one" | "future";
};
export type UpcomingOperation = UpcomingChange & { id: number; epoch: number; began: number; startedAt: number; acknowledged?: number; version?: number; affectedAccountIds?: readonly string[] | null; sending: boolean; restoredBills?: CashflowData["upcoming_bills"]; restoredIncome?: CashflowData["upcoming_income"] };
export type UpcomingUpdateState = {
  epoch: number;
  revision: number;
  requiredVersion: number;
  operations: readonly UpcomingOperation[];
  error: string | null;
};
export type UpcomingResource = "cashflow" | "today" | "safe-to-spend" | "spend-verdict";
export const UPCOMING_SAVE_ERROR = "Your changes could not be saved. Please try again.";
export const UPCOMING_REFRESH_ERROR = "Changes saved, but this view could not be refreshed. Retry the refresh to see the latest figures. Your changes will not be sent again.";
export const UPCOMING_UNVERIFIED_ERROR = "Changes saved, but we could not confirm the updated figures. The last known figures remain visible.";
const empty = (epoch = 0): UpcomingUpdateState => ({ epoch, revision: 0, requiredVersion: 0, operations: [], error: null });
export const EMPTY_UPCOMING_UPDATES = empty();

/** Missing and malformed stamps are unknown, never a guessed version zero. */
export function responseDataVersion(data: unknown): number | undefined {
  if (!data || typeof data !== "object") return undefined;
  const value = (data as { data_version?: unknown }).data_version;
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : undefined;
}

export function hasUpcomingWrites(state: UpcomingUpdateState): boolean { return state.operations.some(operation => operation.sending); }
export function hasUnverifiedUpcomingWrite(state: UpcomingUpdateState): boolean { return state.operations.some(operation => !operation.sending && operation.version === undefined); }
export function upcomingFiguresPending(state: UpcomingUpdateState, ...payloads: unknown[]): boolean {
  if (hasUpcomingWrites(state) || hasUnverifiedUpcomingWrite(state)) return true;
  return state.requiredVersion > 0 && payloads.some(payload => (responseDataVersion(payload) ?? -1) < state.requiredVersion);
}

/** G514: absent, null or malformed scope is global. Account identities are
 * opaque; keep their exact spelling and never infer links from a row. */
export function responseAffectedAccountIds(receipt: unknown): readonly string[] | null {
  if (!receipt || typeof receipt !== "object") return null;
  const ids = (receipt as { affected_account_ids?: unknown }).affected_account_ids;
  if (!Array.isArray(ids) || !ids.every(id => typeof id === "string" && id.trim().length > 0)) return null;
  return [...new Set(ids)];
}

/** Each account waits for its own writes, not another account's later floor.
 * Before a receipt the scope is unknown, so the conservative scope is all.
 * Only displayed server snapshots can settle a cue. */
export function upcomingPendingAccountIds(state: UpcomingUpdateState, ownedAccountIds: readonly string[], ...payloads: unknown[]): readonly string[] {
  const owned = new Set(ownedAccountIds), pending = new Set<string>();
  for (const operation of state.operations) {
    const version = operation.version;
    if (!operation.sending && version !== undefined && !payloads.some(payload => (responseDataVersion(payload) ?? -1) < version)) continue;
    const ids = operation.affectedAccountIds;
    // Unknown identities cannot quietly turn a malformed scope into no rows.
    // Revalidate against the currently presented owner's account set.
    if (operation.sending || ids == null || ids.some(id => !owned.has(id))) return [...owned];
    for (const id of ids) pending.add(id);
  }
  return [...pending];
}

/** Per-tab journal, independent of the editor's lifetime. Server snapshots
 * stay authoritative; only explicit row edits/removals are projected locally. */
export function createUpcomingUpdates() {
  let state = empty(), nextId = 0;
  const listeners = new Set<() => void>();
  const seen = new Map<UpcomingResource, number>();
  const latest = new Map<UpcomingResource, unknown>();
  const writes = new Map<string, Promise<unknown>>();
  const dispatched = new Map<number, number>();
  const publish = (next: UpcomingUpdateState) => { state = next; for (const listener of listeners) listener(); };
  const subscribe = (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; };
  const current = (operation: Pick<UpcomingOperation, "id" | "epoch">) => operation.epoch === state.epoch && state.operations.some(item => item.id === operation.id);
  return {
    snapshot: () => state,
    subscribe,
    latest: <T>(resource: UpcomingResource) => latest.get(resource) as T | undefined,
    begin(change: UpcomingChange): UpcomingOperation {
      const startedAt = Date.now();
      const snapshot = latest.get("cashflow") as CashflowData | undefined;
      const previousDismiss = [...state.operations].reverse().find(operation => operation.kind === "dismiss" && operation.key === change.key && startedAt - operation.startedAt < 60_000);
      const projected = change.kind === "dismiss" && snapshot ? projectUpcomingRows(snapshot, state, upcomingToday()) : null;
      const operation: UpcomingOperation = {
        ...change, id: ++nextId, epoch: state.epoch, began: state.revision + 1, sending: true, startedAt,
        restoredBills: projected?.upcoming_bills.filter(bill => bill.name === change.key) ?? (change.kind === "restore" ? previousDismiss?.restoredBills : undefined),
        restoredIncome: projected?.upcoming_income.filter(bill => bill.name === change.key) ?? (change.kind === "restore" ? previousDismiss?.restoredIncome : undefined),
      };
      publish({ ...state, revision: operation.began, operations: [...state.operations, operation], error: null });
      return operation;
    },
    acknowledge(operation: UpcomingOperation, receipt: unknown): void {
      if (!current(operation)) return;
      const stamp = responseDataVersion(receipt);
      // An acknowledged write must have advanced a version. Zero is valid
      // for an initial GET, but is not proof of a successful invalidation.
      const version = stamp !== undefined && stamp > 0 ? stamp : undefined;
      const revision = state.revision + 1;
      const afterRevision = dispatched.get(operation.id) ?? operation.began - 1;
      const affectedAccountIds = responseAffectedAccountIds(receipt);
      const operations = state.operations.map(item => {
        if (item.id === operation.id) return { ...item, sending: false, acknowledged: revision, version, affectedAccountIds };
        // A later write begun AFTER an unverified receipt is a safe floor
        // for it too. Completion order, not request order, establishes this.
        if (version !== undefined && !item.sending && item.version === undefined && item.acknowledged !== undefined && item.acknowledged <= afterRevision) return { ...item, version };
        return item;
      });
      publish({ ...state, revision, operations, requiredVersion: Math.max(state.requiredVersion, version ?? 0), error: version === undefined ? UPCOMING_UNVERIFIED_ERROR : state.error === UPCOMING_UNVERIFIED_ERROR && !operations.some(item => !item.sending && item.version === undefined) ? null : state.error });
    },
    fail(operation: UpcomingOperation): void {
      if (!current(operation)) return;
      publish({ ...state, revision: state.revision + 1, operations: state.operations.filter(item => item.id !== operation.id), error: UPCOMING_SAVE_ERROR });
    },
    noop(operation: UpcomingOperation): void {
      if (!current(operation)) return;
      publish({ ...state, revision: state.revision + 1, operations: state.operations.filter(item => item.id !== operation.id) });
    },
    clearError(): void { if (state.error) publish({ ...state, error: null }); },
    accepts(resource: UpcomingResource, data: unknown, epoch = state.epoch): boolean {
      if (epoch !== state.epoch || hasUpcomingWrites(state) || hasUnverifiedUpcomingWrite(state)) return false;
      const version = responseDataVersion(data), minimum = Math.max(state.requiredVersion, seen.get(resource) ?? 0);
      return version === undefined ? minimum === 0 : version >= minimum;
    },
    observe(resource: UpcomingResource, data: unknown): void {
      const version = responseDataVersion(data);
      if (version !== undefined && version >= (seen.get(resource) ?? 0)) { seen.set(resource, version); latest.set(resource, data); }
    },
    /** Same-series writes keep user order, while different rows can save
     * concurrently. A queued write never runs in a later user's session. */
    run<T>(operation: UpcomingOperation, write: () => Promise<T>): Promise<T> {
      const key = `${operation.epoch}:${operation.key}`;
      const previous = writes.get(key);
      const execute = () => {
        if (operation.epoch !== state.epoch) throw new Error("Upcoming write superseded by a session change");
        dispatched.set(operation.id, state.revision);
        return write();
      };
      const promise = (previous ? previous.catch(() => {}).then(execute) : Promise.resolve().then(execute));
      writes.set(key, promise);
      void promise.finally(() => { if (writes.get(key) === promise) writes.delete(key); }).catch(() => {});
      return promise;
    },
    waitForWrites(epoch: number): Promise<boolean> {
      if (epoch !== state.epoch) return Promise.resolve(false);
      if (!hasUpcomingWrites(state)) return Promise.resolve(true);
      return new Promise((resolve, reject) => {
        let unsubscribe = () => {};
        const timer = setTimeout(() => { unsubscribe(); reject(new Error("Forecast writes are still pending")); }, 25_000);
        unsubscribe = subscribe(() => {
          if (epoch === state.epoch && hasUpcomingWrites(state)) return;
          clearTimeout(timer); unsubscribe(); resolve(epoch === state.epoch);
        });
      });
    },
    reset(): void { seen.clear(); latest.clear(); writes.clear(); dispatched.clear(); publish(empty(state.epoch + 1)); },
  };
}

export const upcomingUpdates = createUpcomingUpdates();
export function clearUpcomingUpdates(): void { upcomingUpdates.reset(); }

/** Recognise only the forecast writes covered by the versioned contract. */
export function upcomingWriteChange(path: string, method: string, body?: unknown, target?: UpcomingMutationTarget): UpcomingChange | null {
  path = path.split("?")[0];
  const fields = body && typeof body === "object" ? body as Record<string, unknown> : {};
  const key = typeof fields.key === "string" ? fields.key : undefined;
  const date = typeof fields.date === "string" ? fields.date : undefined;
  if (method === "POST" && key) {
    switch (path) {
      case "/cashflow/edit-upcoming": return { kind: "edit", key, date, scope: fields.scope === "future" ? "future" : "one", new_amount: typeof fields.new_amount === "number" ? fields.new_amount : undefined, new_date: typeof fields.new_date === "string" ? fields.new_date : undefined };
      case "/cashflow/skip-occurrence": return { kind: "skip", key, date };
      case "/cashflow/dismiss-recurring": return { kind: "dismiss", key };
      case "/cashflow/restore-recurring": return { kind: "restore", key };
      case "/cashflow/clear-override": return { kind: "clear", key, date };
      case "/cashflow/apply-rule": case "/cashflow/clear-rule": return { kind: "rule", key };
    }
  }
  const card = /^\/card-terms\/([^/]+)\/statement-amount$/.exec(path);
  if (card && (method === "POST" || method === "DELETE")) {
    const identity = target?.key ?? `card-amount:${card[1]}`;
    return method === "DELETE" ? { kind: "card-clear", key: identity, date: target?.date }
      : { kind: target ? "edit" : "card-amount", key: identity, date: target?.date, scope: "one", new_amount: typeof fields.amount === "number" ? fields.amount : undefined };
  }
  return null;
}

export function upcomingReadResource(path: string): UpcomingResource | null {
  switch (path.split("?")[0]) {
    case "/cashflow": return "cashflow";
    case "/today": return "today";
    case "/safe-to-spend": return "safe-to-spend";
    case "/spend/verdict": return "spend-verdict";
    default: return null;
  }
}

type Bill = CashflowData["upcoming_bills"][number];
const rawDate = (bill: Bill) => bill.occurrence_id ?? bill.original_date ?? bill.expected_date;
const isoDay = (iso: string) => Date.parse(`${iso}T12:00:00Z`);
const shiftDate = (iso: string, days: number) => new Date(isoDay(iso) + days * 86_400_000).toISOString().slice(0, 10);
export const upcomingToday = () => new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/London", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());

/** A replay over the last SERVER snapshot makes rollback operation-local.
 * Receipts already represented in that snapshot are not replayed. Keep raw
 * occurrence identity even when a date moves or clamps to today. */
export function projectUpcomingRows(data: CashflowData | null, state: UpcomingUpdateState, today: string): CashflowData | null {
  if (!data || state.operations.length === 0) return data;
  const baseVersion = responseDataVersion(data);
  const apply = (input: Bill[]) => {
    const operations = state.operations.filter(operation => baseVersion === undefined || operation.version === undefined || operation.version > baseVersion);
    const additions = operations.filter(operation => operation.kind === "restore").flatMap(operation => input === data.upcoming_bills ? operation.restoredBills ?? [] : operation.restoredIncome ?? []);
    const rows = [...input];
    for (const bill of additions) if (!rows.some(row => row.name === bill.name && rawDate(row) === rawDate(bill))) rows.push(bill);
    return rows.flatMap(bill => {
      let updated = bill, removed = false;
      for (const operation of operations) {
        if (bill.name !== operation.key) continue;
        if (operation.kind === "dismiss") { removed = true; continue; }
        if (operation.kind === "restore") { removed = false; continue; }
        const matches = operation.date === rawDate(bill) || operation.scope === "future" && operation.date !== undefined && rawDate(bill) >= operation.date;
        if (!matches) continue;
        if (operation.kind === "skip") { removed = true; continue; }
        if (operation.kind !== "edit") continue;
        updated = { ...updated, occurrence_id: rawDate(bill), edited: true };
        if (operation.new_amount != null && Number.isFinite(operation.new_amount) && operation.new_amount > 0) updated.amount = operation.new_amount;
        if (operation.new_date && Number.isFinite(isoDay(operation.new_date))) {
          const date = operation.scope === "future" && operation.date ? shiftDate(rawDate(bill), Math.round((isoDay(operation.new_date) - isoDay(operation.date)) / 86_400_000)) : operation.new_date;
          updated.expected_date = date < today ? today : date;
          updated.original_date = date < today ? date : null;
          updated.days_away = Math.round((isoDay(updated.expected_date) - isoDay(today)) / 86_400_000);
          updated.pending = date <= today;
          updated.days_past_due = date < today ? Math.round((isoDay(today) - isoDay(date)) / 86_400_000) : 0;
        }
      }
      return removed ? [] : [updated];
    });
  };
  const bills = apply(data.upcoming_bills), income = apply(data.upcoming_income);
  return bills === data.upcoming_bills && income === data.upcoming_income ? data : { ...data, upcoming_bills: bills, upcoming_income: income };
}

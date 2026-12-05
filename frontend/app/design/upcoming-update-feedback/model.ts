// G511 review fixtures only. Versions and responses are local examples of G510.
export type Row = { id: string; name: string; account: "everyday" | "household"; amount: number; date: string };
export type Change = { id: number; row: string; kind: "edit" | "dismiss"; amount?: number; date?: string; version?: number };
export type Snapshot = { version: number; rows: Row[] };
export type State = { baseline: Row[]; changes: Change[]; accepted: Snapshot; required: number; error: string; readError: boolean; message: string; ignored: number };
export const EXAMPLES = [
  ["default", "Ready"], ["updating", "Updating"], ["rapid", "Two rapid changes"],
  ["save-error", "Save fails once"], ["refresh-error", "Figures fail once"], ["risk", "Account short"], ["hidden", "Hidden balances"],
] as const;
export type Example = typeof EXAMPLES[number][0];
export const START_VERSION = 40;
export const INITIAL_ROWS: Row[] = [
  { id: "phone", name: "Phone", account: "everyday", amount: 40, date: "2026-12-08" },
  { id: "broadband", name: "Broadband", account: "everyday", amount: 60, date: "2026-12-10" },
  { id: "rent", name: "Rent", account: "household", amount: 350, date: "2026-12-15" },
];
export const inPeriod = (row: Row) => row.date >= "2026-12-01" && row.date <= "2026-12-31";
export function applyChanges(rows: Row[], changes: Change[]): Row[] {
  return changes.reduce((result, change) => change.kind === "dismiss" ? result.filter(row => row.id !== change.row)
    : result.map(row => row.id === change.row ? { ...row, ...(change.amount === undefined ? {} : { amount: change.amount }), ...(change.date ? { date: change.date } : {}) } : row), rows);
}
export function figures(rows: Row[]) {
  const due = rows.filter(inPeriod);
  const everyday = 600 - due.filter(row => row.account === "everyday").reduce((sum, row) => sum + row.amount, 0);
  const household = 400 - due.filter(row => row.account === "household").reduce((sum, row) => sum + row.amount, 0);
  return { everyday, household, left: everyday + household, due: 1000 - everyday - household };
}
export function initialState(example: Example): State {
  const rows = INITIAL_ROWS.map(row => ({ ...row, amount: example === "risk" && row.id === "rent" ? 450 : row.amount }));
  const state: State = { baseline: rows, changes: [], accepted: { version: START_VERSION, rows }, required: START_VERSION, error: "", readError: false, message: "", ignored: 0 };
  if (example === "updating" || example === "rapid") {
    state.changes = [{ id: 1, row: "phone", kind: "edit", amount: 80, version: 41 }];
    if (example === "rapid") state.changes.push({ id: 2, row: "broadband", kind: "edit", amount: 90, version: 42 });
    state.required = example === "rapid" ? 42 : 41;
  }
  return state;
}
export const updating = (state: State) => state.changes.length > 0 || state.accepted.version < state.required;
export const pending = (state: State) => state.changes.some(change => change.version === undefined);
export const shownRows = (state: State) => applyChanges(state.baseline, state.changes).filter(inPeriod).sort((a, b) => a.date.localeCompare(b.date));
export type Event =
  | { type: "begin"; change: Change }
  | { type: "saved"; id: number; version: number }
  | { type: "failed"; id: number }
  | { type: "result"; snapshot: Snapshot }
  | { type: "read-failed" };
export function reduce(state: State, event: Event): State {
  switch (event.type) {
    case "begin": return { ...state, changes: [...state.changes, event.change], error: "", readError: false, message: "Updating the affected figures." };
    case "saved": return { ...state, changes: state.changes.map(change => change.id === event.id ? { ...change, version: event.version } : change), required: Math.max(state.required, event.version) };
    case "failed": return { ...state, changes: state.changes.filter(change => change.id !== event.id), error: "That change could not be saved. Its previous prediction has been restored.", message: "Your other changes have been kept." };
    case "read-failed": return { ...state, readError: true, error: "Your change is saved, but the figures could not refresh. Try updating them again.", message: "" };
    case "result": {
      if (pending(state) || event.snapshot.version < Math.max(state.required, state.accepted.version)) return { ...state, ignored: state.ignored + 1 };
      return { ...state, baseline: event.snapshot.rows, accepted: event.snapshot, changes: state.changes.filter(change => change.version === undefined || change.version > event.snapshot.version), readError: false, error: state.readError ? "" : state.error, message: "Figures updated." };
    }
  }
}

import { Capacitor } from "@capacitor/core";
import { getToken } from "./auth";
import { getInstallId } from "./installId";
import { boundedSignal } from "./abortBound";
import type { PolicyNotice } from "./policyNotice";
import { isAppLocked } from "./appLock";
import { invalidateEndpoint, TRANSACTIONS_CHANGED_KEYS } from "./endpointCache";
import { upcomingUpdates, upcomingReadResource, upcomingWriteChange } from "./upcomingUpdates";
import { currentUpcomingMutationTarget } from "./upcomingMutationContext";
import { LEGACY_BANK_AVAILABLE, LEGACY_BANK_ID } from "./legacyBankProvider";
import { buildDecisionBody } from "./oauthScopes";
import type { AccountRefreshResult } from "./accountRefresh";
import type { IncomeForecastEvidence } from "./incomeEvidence";
import type { FiledTransfersQuery, FiledTransfersResponse, FiledTransfersUndoResult } from "./filedTransfers";
import { versionHeaders } from "./appVersion";
import type { GoLiveItem, GoLiveQuestion, GoLiveOwner } from "./goLive";
import type {
  Account, Connection, Transaction, KPIs, Insight,
  SavingsInsight, WorkflowStep, WorkflowDef, ChallengeProgress, Challenge,
  ChallengesData, InvestmentAccount, InvestmentHolding, InvestmentNote, BudgetItem,
  DebtInsights, DebtBurndown, UserPreferences, CategoryRule, BillLabel,
  ManualAccount, ManualAccountType, ManualAccountRule, RuleMatchType, RuleMatchField, RuleSign,
  SubscriptionInfo, GrowView,
  MoneyShape, MoneyShapeJob, MoneyShapePeriod, MoneyShapeTrend, MoneyShapeEvidenceRow,
  MoneyShapeTrait, MoneyShapeProposal, MoneyShapeWhatWorks,
  MoneyShapePeriodEntry, MoneyShapeAverageEntry, SpendPeriod, SpendIncomeRow,
} from "@wealth/shared";
export type {
  Account, Connection, Transaction, KPIs, Insight,
  SavingsInsight, WorkflowStep, WorkflowDef, ChallengeProgress, Challenge,
  ChallengesData, InvestmentAccount, InvestmentHolding, InvestmentNote, BudgetItem,
  DebtInsights, DebtBurndown, UserPreferences, CategoryRule, BillLabel,
  ManualAccount, ManualAccountType, ManualAccountRule, RuleMatchType, RuleMatchField, RuleSign,
  SubscriptionInfo, GrowView,
  MoneyShape, MoneyShapeJob, MoneyShapePeriod, MoneyShapeTrend, MoneyShapeEvidenceRow,
  MoneyShapeTrait, MoneyShapeProposal, MoneyShapeWhatWorks,
  MoneyShapePeriodEntry, MoneyShapeAverageEntry, SpendPeriod, SpendIncomeRow,
} from "@wealth/shared";

export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "/api";

export const logoUrl = (domain: string) => `${API_BASE}/logo/${encodeURIComponent(domain)}`;

/** A148: bank logos are served same-origin by the API (the site CSP blocks
 *  Finexer's remote URLs). The provider list returns a relative path such as
 *  `/logo/provider/aib`; resolve it against the API base (absolute in the
 *  native app). Absolute URLs pass through untouched; empty stays empty so the
 *  first-letter fallback renders. */
export const resolveApiAsset = (path: string): string =>
  path && path.startsWith("/") && !path.startsWith("//") ? `${API_BASE}${path}` : path;

export const providerLogoUrl = (providerId: string) =>
  `${API_BASE}/logo/provider/${encodeURIComponent(providerId)}`;

/** What a category *means*. Mirrors backend/app/services/categories.py.
 *  "income" is backend-internal (only ever seen on the built-in Income
 *  category) and is not offerable when creating a custom category. */
export type CategoryKind = "discretionary" | "commitment" | "movement" | "excluded" | "income";

export interface CategoriesResponse {
  builtin: string[];
  custom: string[];
  all: string[];
  /** Kind for every category, built-in and custom — one source of truth. */
  kinds: Record<string, CategoryKind>;
  /** Account-saved Phosphor keys; optional for older cached responses. */
  icons?: Record<string, string>;
  icon_sources?: Record<string, "auto" | "user">;
}

export interface CategoryGroupRow {
  name: string;
  kind: CategoryKind;
  default_kind: CategoryKind;
  editable: boolean;
  reason: string | null;
  amount: number | null;
  editable_amount: number | null;
  contributions: { fixed: number | null; moved: number | null; free: number | null; excluded: number | null; income: number | null };
  allowed_kinds: CategoryKind[];
}

export interface CategoryGroupsResponse {
  revision: string;
  period: { start: string; end: string; label: string } | null;
  rows: CategoryGroupRow[];
  spending_total: number | null;
  changed_count: number;
}

export interface PagedTransactions {
  items: Transaction[];
  /** First-page provisional rows, separate from booked items and pagination. */
  pending_items?: Transaction[];
  pending_total?: number;
  pending_page?: number;
  pending_pages?: number;
  total: number;
  page: number;
  pages: number;
}

export interface AccountCategorySummary {
  name: string;
  total: number;
  count: number;
  pct: number;
}

// F2: OAuth 2.1 authorisation server — the consent page (app/oauth/consent)
// and F4's future "Connected assistants" settings surface both read these.
export interface OAuthScopeDetail {
  scope: string;
  description: string;
}

export interface OAuthRequestDetails {
  client_name: string;
  redirect_host: string;
  scopes: OAuthScopeDetail[];
}

export interface OAuthConnection {
  client_id: string;
  client_name: string;
  scopes: string[];
  created_at: string;
  last_used_at: string | null;
  active_tokens: number;
}

// F30: this is a deliberately narrow projection of the server's current
// validated MCP assistant allowlist. It is not inferred from connection
// history, which may legitimately outlive a current assessment.
export interface SupportedAssistant {
  id: string;
  name: string;
}

export interface OAuthConnectionsResponse {
  connections: OAuthConnection[];
  supported_assistants: SupportedAssistant[];
}

// F3/F4: one row of a user's own `/mcp` audit log (backend/app/routers/mcp.py
// GET /mcp/audit), masked server-side down to tool/client/ts/ok. F15: the
// "Connected assistants" card's own inline "View activity" expander is
// gone, this type now only backs the full log page at /mcp-activity (F14).
export interface McpAuditCall {
  tool: string;
  client: string;
  ts: string;
  ok: boolean;
}

export type NotificationPrefs = {
  transactions: boolean;
  goal_milestones: boolean;
  insights: boolean;
  period_digest: boolean;
  bill_alerts: boolean;
  category_pace?: boolean;
  classification_attention?: boolean;
};

export type GoalSummary = {
  pillar: "debt" | "savings";
  label: string;
  detail: string;
  pct: number;
  done: boolean;
  at_risk?: boolean;
  url: string;
};

export type CashflowWeek = {
  label: string;
  projected_income: number;
  projected_spend: number;
  projected_bills: number;
};

export type UpcomingBill = {
  name: string;
  /** Readable bank description; name remains the stable prediction identity. */
  display_name?: string | null;
  amount: number;
  expected_date: string;
  days_away: number;
  account_id?: string | null;
  account_name?: string | null;
  account_bank?: string | null;
  account_balance?: number | null;
  /** G359: set on predicted income the server may credit to its account's walk ("confirmed", "reliable" or "steady"). */
  credit_basis?: "confirmed" | "reliable" | "steady" | null;
  /** G481: how many times a predicted income has been seen; two or more is predicted money in (backend `predicted_money_in`). */
  occurrences?: number | null;
  is_credit_card?: boolean;
  category?: string | null;
  edited?: boolean;
  rule_label?: string | null;
  pending?: boolean;
  original_date?: string | null;
  /** G502: the raw predicted date, stable across edits. Edit, dismiss and clear send this, never a moved or display date. */
  occurrence_id?: string | null;
  planned?: boolean;
  planned_id?: string;
  days_past_due?: number;
  /**
   * "commitment" (real spend, not freely chosen) | "discretionary" (real
   * spend, freely chosen) | "movement" (not spend — money moved, not
   * consumed: transfers, savings, investment STOs). Resolved backend-side
   * from app/services/categories.py's kind model. Optional because cached
   * payloads computed before this field existed won't carry it.
   *
   * Fallback for a missing/unrecognised kind: treat it as real spend (i.e.
   * NOT "movement"). This fails safe in the dangerous direction — an
   * unknown kind still counts toward bill totals and can still render the
   * at-risk treatment, rather than silently vanishing from a total or
   * being waved through as riskless. Consumers should test `kind ===
   * "movement"` explicitly rather than `kind !== "movement"` when they
   * need the safe/inclusive read; see lib/comingUp.tsx's `isSpend`.
   */
  kind?: "commitment" | "discretionary" | "movement";
  /**
   * Present only when a movement's destination was traced (learned pair).
   * `dest_account_spendable: true` means the destination is inside the same
   * spendable pool as the source, so this movement is a pooled no-op: the
   * money never leaves the "everywhere" total, it only reallocates within
   * it. A missing/null flag is NOT a no-op, it still debits as before, see
   * the isPooledNoOp helper in PlanningPage.tsx that is the single place
   * allowed to interpret this pair.
   */
  dest_account_id?: string | null;
  dest_account_spendable?: boolean | null;
  /**
   * G266: true for a recurring credit card repayment (category Debt, or a
   * learned card destination). Kind stays "movement" so it is never spend,
   * but for coverage it is a payment at risk, not a move that may stay put.
   */
  is_card_repayment?: boolean | null;
  card_dest_account_id?: string | null;
  card_dest_account_name?: string | null;
  /**
   * Present only for a credit-card repayment bill whose amount was derived
   * from the card's live balance/spend rather than plain recurring history.
   * "balance_estimate" is currently the only value. Absent = the amount is
   * an ordinary prediction, render exactly as today. When present, callers
   * should mark the figure as an estimate (a leading "~"), never treat it
   * as a confirmed amount.
   */
  amount_basis?: "balance_estimate" | "statement_estimate" | "statement_unknown" | "user_entered" | "fixed_payment" | null;
  /** Set when Penny (agent mode v1) created this planned payment via a
   * confirmed proposal, rather than the user adding it by hand in Planning.
   * Origin badge only — see Allocation's own `created_via` comment for the
   * full doctrine. Only ever meaningful alongside `planned: true`. */
  created_via?: "penny" | null;
  /**
   * True only on an entry inside `CashflowData.observed_pending_bills`
   * (never on a plain `upcoming_bills` row — the backend excludes a
   * matched occurrence from that list entirely once this is true). Means
   * a bank-side PENDING debit (not yet in the settled feed) already
   * matches this bill: the account balance has already moved, so this is
   * never at-risk and never double-debited by any walk. Render as calm,
   * non-red "left earlier today, still settling" copy — see
   * backend/app/services/pending_transactions.py.
   */
  observed_pending?: boolean;
  /** G504: the server matched this occurrence to an unexplained balance drop.
   * This is a provisional, display-only state, never confirmation of payment.
   * Expiry and reversion are decided by the server, not by a client timer. */
  looks_paid?: boolean;
  /** G537: set when a stored payment with different wording already settled this bill. */
  payment_check?: { bill_key: string; tier?: number | null; amount?: number | null; date?: string | null; account_name?: string | null; reason?: string | null };
  /** G538: a plausible payment the user is asked about. The bill stays due and no figure changes until they answer. */
  payment_suggestion?: { bill_key: string; amount?: number | null; date?: string | null; account_name?: string | null; reason?: string | null };
};

export type PlannedExpense = { id: string; name: string; amount: number; date: string; account_id?: string | null; created_at?: string };
export type PlannedImpact = { safe_to_spend_before: number | null; safe_to_spend_after: number | null; state_after: "comfortable" | "tight" | "short" | null };

export type IncomeSuggestion = {
  key: string;
  avg_amount: number;
  schedule_label: string | null;
  next_date: string;
};

export type IncomeSchedule = {
  type: "weekly" | "biweekly" | "day_of_month" | "last_weekday";
  weekday?: number;
  day?: number;
  anchor?: string;
};

export type IncomeStream = {
  key: string;
  avg_amount: number;
  occurrences: number;
  schedule: IncomeSchedule | null;
  schedule_label: string | null;
  next_date: string | null;
  status: "confirmed" | "rejected" | "suggested";
};

/**
 * The DESTINATION side of an internal standing order that also appears in
 * `upcoming_bills` as a "movement" kind bill on the SOURCE account. The
 * projection used to debit the source and never credit the destination, so
 * an account fed entirely by an incoming transfer looked short even though
 * the money was demonstrably on its way (e.g. a payday Barclays→HSBC STO).
 * Each entry mirrors exactly one outbound movement bill: same amount, same
 * `expected_date`, same `days_away`, credited to the destination instead.
 * Optional, defaults to `[]`. Absent on caches computed before this field
 * existed.
 */
export type InternalInflow = {
  name: string;
  amount: number;
  expected_date: string;
  days_away: number;
  account_id: string;
  account_name?: string | null;
  account_bank?: string | null;
  source_account_id?: string | null;
  source_account_name?: string | null;
  /**
   * True when the destination account is inside the SPENDABLE pool by the
   * exact rules backend/app/routers/analytics.py's `_split_balances`
   * applies (GBP current accounts, not savings-subtype, not credit).
   * False for a destination that's a savings pot, an internal transfer
   * into savings genuinely leaves the spendable pool even though the
   * account is still the user's own. Optional: absent on caches computed
   * before this field existed, or on any older cached response, callers
   * doing POOLED arithmetic (the "everywhere" runway/at-risk totals) must
   * treat a missing value as NOT spendable (fail safe: undercount the
   * credit rather than overstate available cash). Per-account arithmetic
   * is unaffected by this flag entirely, see PlanningPage.tsx.
   */
  destination_spendable?: boolean;
};

export type CashflowPeriod = {
  /** ISO dates. `payday` is the period end + 1 (the next period's first day). */
  start: string;
  end: string;
  length_days: number;
  /** 1-based day of the period today falls on (the user's London day). */
  day_number: number;
  payday: string;
  label: string;
  /** The confirmed salary date and its source when it differs from `payday`, else null. */
  payday_observed: { date: string; source: "confirmed" } | null;
  /** The pay-period config type the server resolved this period with. */
  type: string;
};

/** G514 receipts are additive: missing scope remains the all-account fallback. */
export type ForecastMutationReceipt = {
  data_version?: number;
  refreshing?: boolean;
  affected_account_ids?: string[] | null;
};

export type CashflowData = {
  data_version?: number;
  weekly_projection: CashflowWeek[];
  upcoming_bills: UpcomingBill[];
  upcoming_income: UpcomingBill[];
  avg_daily_spend: number;
  available_balance: number;
  /** Spendable cash only (excludes savings) — same pool as the Home Safe-to-Spend hero. Absent on caches computed before this field existed. */
  spendable_balance?: number | null;
  /** G188: true when spendable/savings (and per-item account_balance) were overlaid with live balances; false when the overlay failed and the cached snapshot is served. */
  balances_live?: boolean;
  /** E18: true while the stored forecast is one a sync marked dirty or an older engine wrote; the worker is refreshing it and the next load is current. No client copy yet. */
  cashflow_stale?: boolean;
  /** E18: when the stored forecast was computed (ISO), null when unknown. */
  cashflow_computed_at?: string | null;
  /** Savings-account balances, shown as a separate quiet line — never silently folded into runway. */
  savings_balance?: number;
  next_payday: string | null;
  payday_source: "confirmed" | "period" | null;
  /** G327: the server's one pay-period definition (same builder as the Spend
   * verdict's `period`). Optional only so an older API build degrades to the
   * client seed; every rendered Upcoming date reads this once present. */
  period?: CashflowPeriod;
  income_suggestion: IncomeSuggestion | null;
  /** See `InternalInflow`. Optional, defaults to `[]` for older cached responses. */
  internal_inflows?: InternalInflow[];
  /**
   * Bills matched to a bank-side PENDING debit — see `UpcomingBill.observed_pending`.
   * Deliberately NOT part of `upcoming_bills` (every at-risk/shortfall/
   * runway walk reads that list only, so these are structurally excluded
   * from all of them); display-only. Optional, defaults to `[]` for older
   * cached responses.
   */
  observed_pending_bills?: UpcomingBill[];
  /** G504: provisional payments already reflected in the balance, kept out of
   * upcoming_bills and every engine calculation. Optional for older caches. */
  looks_paid_bills?: (UpcomingBill & { looks_paid: true })[];
  /** Same enriched shape as GET /allocations. Optional — absent on caches
   * computed before allocations existed; callers must treat a missing value
   * as "no allocations to subtract", never as an error. */
  allocations?: Allocation[];
  /** G227: this period's goal plan contributions, the same figure Safe-to-Spend
   * subtracts as `commitments_reserved` (one server source). Optional for older
   * payloads; missing means 0. `plans_available` false means the reserve could
   * not be read, so the figure is a floor, not a fact. */
  plans_reserved?: number;
  plans_count?: number;
  plans_available?: boolean;
  /**
   * G163/G167 interim lapse signal (until G157's payer matcher replaces
   * it): confirmed income streams, AND reliable but merely DETECTED
   * patterns (3+ occurrences, stable recent amounts), whose most recently
   * due occurrence has lapsed (expected date + 1 day, no matching
   * credit). Pre-lapse, a stream/pattern due today or covered by a recent
   * credit is simply absent from this list — no card should treat it as a
   * problem. Post-lapse, cards naming the late pay (cover-plan move,
   * unfunded-move, payday split) read this list to find which account and
   * how much, and use `source` to decide whether to call it "pay" (only
   * ever for a confirmed stream). Optional, defaults to `[]` for older
   * cached responses.
   */
  late_income?: LateIncome[];
};

/** One lapsed confirmed income stream or reliable detected pattern — see
 * `CashflowData.late_income`. */
export type LateIncome = {
  key: string;
  label: string;
  amount: number;
  expected_date: string;
  days_late: number;
  account_id: string | null;
  /** "confirmed": a user-confirmed income stream — copy may call it "pay".
   * "detected": a merely detected pattern the user never confirmed as
   * income — copy must not call it "pay". */
  source: "confirmed" | "detected";
};

export type TransportMode = {
  name: string;
  total: number;
  count: number;
  pct: number;
  colour: string;
  monthly: number;
};

export type TransportTx = {
  name: string;
  amount: number;
  date: string;
  mode: string;
};

export type TransportSummary = {
  period_days: number;
  total_spend: number;
  weekly_avg: number;
  monthly_avg: number;
  modes: TransportMode[];
  car_total: number;
  car_monthly: number;
  rideshare_total: number;
  rideshare_monthly: number;
  pt_total: number;
  pt_monthly: number;
  office_days: number;
  wfh_days: number;
  weekdays_in_period: number;
  weekly_commute_cost: number;
  annual_commute_projection: number;
  top_transactions: TransportTx[];
};

export type MirrorTrait = {
  id: string;
  title: string;
  narrative: string;
  evidence: string[];
  kind: "structure" | "habit" | "pleasure" | "hygiene";
  choice: "keep" | "change" | null;
  // Category the trait is anchored to (e.g. "Eating Out" for signature_pleasure).
  // Optional — older portraits won't have it; the Mirror falls back to parsing
  // "Your Signature: {X}" from the title.
  ref_category?: string | null;
};

export type MirrorPortrait =
  | { status: "insufficient_data" }
  | {
      status: "ok";
      computed_at: string;
      window_days: number;
      traits: MirrorTrait[];
    };

export type PaceState = "short" | "early" | "comfortable" | "on_pace" | "ahead" | "unavailable";

export type PaceNotableDay = {
  date: string;
  weekday: string;
  amount: number;
  usual: number;
  multiple: number;
  top_categories: { category: string; total: number }[];
};

export type PaceSeriesPoint = {
  date: string;
  cumulative_discretionary: number | null;
  sustainable_line: number | null;
};

// G242: the server's pace reading for an aim. An aim is a pace check, not a
// budget, so none of these states is a risk state. Optional so a cached or
// older response still renders (lib/aimPace.ts falls back to the same rule).
export type AimPaceFigures = {
  state: "on" | "under" | "likely" | "past";
  phrase: string;
  period_days: number;
  elapsed_fraction: number;
  pace_today: number;
  projected: number;
  spent_fraction: number;
};

export type Checkpoint = {
  id: string;
  aim_amount: number;
  spent_so_far: number;
  days_left: number;
  on_track: boolean;
  pace?: AimPaceFigures;
};

// GET /checkpoints/nudge: at most one, only for a Mirror trait marked "change".
export type AimNudge = {
  id: string;
  category: string;
  trait_title: string;
  aim_amount: number;
  spent_so_far: number;
  projected: number;
  days_left: number;
  period_start: string;
  period_end: string;
};

// GET /checkpoints also returns `ref` — the category the aim is anchored to.
export type ActiveAim = Checkpoint & { ref: string; period_start?: string; period_end?: string };

/** A completed check keeps its original benchmark, not today's edited aim. */
export type CompletedAim = {
  id: string;
  ref: string;
  aim_amount: number;
  period_start: string;
  period_end: string;
  status: "met" | "missed";
  result_amount: number;
  resolved_at: string;
};

export type AimEvidence = {
  checkpoint_id: string;
  ref: string;
  period_start: string;
  period_end: string;
  total: number;
  recorded_result: number | null;
  changed_since_result: boolean;
  transactions: { id: string; name: string; date: string; amount: number }[];
  remainder_amount: number;
  remainder_count: number;
  weekly_counts: { period_start: string; period_end: string; count: number }[];
  checked_at: string;
};

export type MirrorPaymentRecords = {
  records: { id: string; name: string; date: string; amount: number }[];
  window_start: string;
  window_end: string;
  checked_at: string;
};

export type PaceChoice = {
  category: string;
  spent: number;
  rate_per_day: number;
  multiple: number | null;
  share_of_discretionary: number | null;
  txn_count: number;
  usual_rate_per_day: number | null;
  txn_ids: string[];
  // Door fields — optional so stale backend responses don't break the page
  checkpoint?: Checkpoint | null;
  intent?: "one_off" | "new_normal" | null;
  door_engaged?: boolean;
  suggested_aim?: number | null;
};

/** G418: how a committed (fixed) category compares with its expected payments. Never a pace multiple. */
export type CommittedFinding = {
  status: "as_expected" | "higher" | "new";
  paid_count: number;
  payments: Array<
    | { kind: "higher"; name: string; paid: number; expected: number }
    | { kind: "new"; name: string; paid: number }
  >;
};

export type CategorySignal = {
  usual_rate_per_day: number | null;
  multiple: number | null;
  committed?: CommittedFinding;
  suggested_aim: number | null;
  checkpoint: Checkpoint | null;
  intent: "one_off" | "new_normal" | null;
  door_engaged: boolean;
};

export type CategorySignals = {
  period: { start: string; end: string; days_elapsed: number; days_left: number | null; period_days?: number; offset: number; closed: boolean };
  signals: Record<string, CategorySignal>;
};

// ── GET /spend/verdict — mirrors backend/app/services/spend_verdict.py's
// `assemble_verdict` return shape exactly (field-for-field). Every notable/
// majority/moved figure here is server-computed (Show Your Working Rule —
// "the model narrates; Python counts"); the frontend only formats. ─────────
// Legacy transaction editing and movement resolution responses.
export type PatchTransactionResult = {
  updated: string;
  custom_category: string;
  bulk_count: number;
  merchant_key: string;
  matches_past: number;
  rule_suggestion: { pattern: string; category: string } | null;
  // G358: ids the PATCH touched (primary first); matches_past counts only the
  // rows "Always" would really change (no specific manual category).
  affected_ids?: string[];
  matches_past_total?: number;
};

export type ResolveMovementResult = {
  updated: string;
  resolution: "mine-here" | "mine-goal" | "mine-offline" | "mine-savings" | "mine-investment" | "mine-card" | "someone-else" | "spending";
  custom_category?: string | null;
  linked_goal_id?: string;
  linked_offline_account_id?: string;
  offline_pot_name?: string;
  destination_name?: string;
};

export type CorrectionScope = "one" | "history" | "history-future";

export type CorrectionChoice = {
  resolution: "category" | "spending" | "mine-here" | "mine-card" | "mine-savings" | "mine-investment" | "mine-goal" | "mine-offline";
  category?: string;
  goal_id?: string;
  offline_pot_name?: string;
};

export type CorrectionScopeCounts = {
  one_count: number;
  earlier_count: number;
  history_count: number;
  all_count: number;
  protected_count: number;
  can_save_rule: boolean;
  selected_protected: boolean;
};

export type CorrectionRequest = CorrectionChoice & {
  operation_id: string;
  scope: CorrectionScope;
  expected_count: number;
  defer_recompute?: boolean;
};

export type CorrectionResult = {
  category: string;
  affected_ids: string[];
  updated_count: number;
  protected_count: number;
  rule_id?: string | null;
  rule_conflict?: boolean;
  refresh_pending: boolean;
  refresh_deferred?: boolean;
};

export type CorrectionUndoResult = Pick<CorrectionResult, "affected_ids" | "updated_count" | "refresh_pending" | "refresh_deferred"> & {
  restored_categories: Record<string, string>;
};

export type SpendVerdictState = "normal" | "nothing" | "everything" | "nobaseline" | "early";

export type SpendVerdictCause = { name: string; amount: number };

export type SpendVerdictNotable = {
  category: string;
  spent: number;
  multiple: number;
  excess: number;
  payments_count: number;
  cause: SpendVerdictCause[];
  pace: { spent: number; usual_by_now: number };
  // ── Spend card lifecycle additions (optional, additive — an old payload
  // without these renders exactly as before, minus the retired pace bar). ──
  // consequence_line — the priced consequence of this category running over
  // usual, one plain sentence, rendered directly below the pace line.
  // Absent when the engine has nothing priced for this category yet.
  consequence_line?: { text: string } | null;
  // prior_intent — set when this category was already filed "new normal" in
  // an earlier period and is running over usual again: carries a softened
  // repeat-ask question that replaces the default "Was this a one-off, or
  // the new normal?" prompt.
  prior_intent?: { question: string } | null;
};

// Qualifying categories that overflowed past the NOTABLE_CAP (3) — never
// rendered as their own cards, only as a quiet tag on their majority row.
export type SpendVerdictQuietFlag = {
  category: string;
  spent: number;
  multiple: number;
  excess: number;
  payments_count: number;
};

export type SpendVerdictMajorityRow = {
  category: string;
  spent: number;
  payments_count: number;
  has_baseline: boolean;
  elevated: boolean;
  /** G418: committed categories carry this instead of any pace reading. */
  committed?: CommittedFinding;
};

export type SpendVerdictUnresolved = {
  total: number;
  payments_count: number;
  ask_worthy: boolean;
  weight: "material" | "routine";
  largest: {
    id: string;
    display_name: string | null;
    raw_description: string;
    amount: number;
    date: string;
    /** The account this payment left from — optional/additive, absent on a
     *  payload cached before this field existed. Lets the ask card and its
     *  teaching-sheet handoff (SpendPage.tsx's onAskCorrect) show the real
     *  account instead of a derived, often-useless provider display name. */
    account_id?: string;
  } | null;
};

export type SpendVerdictMoved = {
  kind: "pots" | "credit_cards" | "investments" | "own_accounts";
  label: string;
  amount: number;
  payments_count: number;
  goal_names?: string[];
  /** Underlying spend categories this moved-money row aggregates (e.g.
   *  ["Savings"] for pots) — optional/additive. Lets the row route into
   *  /transactions scoped to exactly these categories; absent on an older
   *  payload leaves the row non-interactive, same as before this field
   *  existed. */
  categories?: string[];
};

export type SpendVerdictPills = { spent: number; income: number; net: number };

export type SpendVerdictPeriod = SpendPeriod;

// One point on the SpendHeader pace strip: cumulative spend by day `day`,
// `actual` always known, `usual` null when there's no baseline yet.
export type SpendVerdictPaceEntry = {
  day: number;
  actual: number;
  usual: number | null;
};

/** G493: the stored overspending result (computed at sync, read-only; null when
 *  none is stored yet). Same Out and In as Spend's `pills`. Data only: no copy. */
export type OverspendingFundedBy = { savings: number; cards: number; current_account: number };

export type OverspendingDriver = { category: string; spent: number; usual_by_now: number; excess: number };

export type OverspendingOnCourse = {
  /** False until enough days have passed to project (every projected_* is null). */
  available: boolean;
  projected_out: number | null;
  projected_in: number | null;
  /** Predicted money in still expected before payday (Left to spend's window); null when unreadable. */
  predicted_income: number | null;
  on_course_to_cross: boolean | null;
  projected_gap: number | null;
  /** Top two categories above their usual so far, positive excess only; may be empty. */
  drivers: OverspendingDriver[];
};

export type OverspendingTrendPeriod = {
  start: string;
  end: string;
  out: number;
  in: number;
  gap: number;
  from_savings: number;
  funded_by: OverspendingFundedBy;
  savings_covered: boolean;
  acknowledged: boolean;
};

export type OverspendingTrend = {
  periods_considered: number;
  /** Completed periods (of those considered, at most 4) in which savings covered part of a gap. */
  dipped_count: number;
  /** Most recent completed periods in a row with savings_covered. */
  consecutive: number;
  /** Oldest first, most recent last. */
  periods: OverspendingTrendPeriod[];
};

export type Overspending = {
  period: { start: string; end: string; length_days: number; days_elapsed: number };
  out: number;
  in: number;
  gap: number;
  crossed: boolean;
  crossed_by: number;
  /** First date cumulative Out passed cumulative In; null when not crossed. */
  crossed_on: string | null;
  /** Net money out of savings in the period (moves back in netted off). */
  from_savings: number;
  /** Sums exactly to `gap` (all zero when there is no gap). */
  funded_by: OverspendingFundedBy;
  savings_covered: boolean;
  on_course: OverspendingOnCourse;
  trend: OverspendingTrend;
  /** The user answered "one-off" for this period (asked, never inferred). */
  acknowledged: boolean;
  /** Server-validated current, fresh result that may be presented to the user. */
  display_ready?: boolean;
  /** A Home heads-up has already been granted for this pay period. */
  heads_up_seen?: boolean;
  computed_at?: string;
  schema_version?: number;
};

export type OverspendingOneOffResponse = { ok: boolean; period_end: string; acknowledged: boolean };
export type OverspendingHeadsUpResponse = { shown: boolean; period_end: string };

export type SpendVerdict = {
  data_version?: number;
  state: SpendVerdictState;
  reading: string;
  notables: SpendVerdictNotable[];
  quiet_flags: SpendVerdictQuietFlag[];
  majority: SpendVerdictMajorityRow[];
  unresolved: SpendVerdictUnresolved;
  moved: SpendVerdictMoved[];
  pills: SpendVerdictPills;
  period: SpendVerdictPeriod;
  /** Cumulative actual-vs-usual series for SpendHeader's pace-strip
   *  instrument. Optional/additive: absent on older payloads, in which case
   *  the header renders with no strip (see components/SpendHeader.tsx). */
  pace_series?: SpendVerdictPaceEntry[];
  /** Server-computed sum of `moved`, for SpendHeader's Moved cell. Optional/
   *  additive: absent on older payloads, in which case the header falls
   *  back to a two-cell Out | In row. */
  moved_total?: number;
  /** Same figure as `unresolved.total` (always counted inside `pills.spent`,
   *  the OUT figure), duplicated at the top level for symmetry with
   *  `moved_total` — SpendHeader's OUT-pill footnote reads this directly. */
  unresolved_total?: number;
  /** Whether `unresolved_total` is material enough, relative to the
   *  period's pace excess, to footnote the OUT pill and hedge the reading.
   *  Server-computed (spend_impact.is_unresolved_material) so the footnote
   *  and the reading text can never disagree. */
  unresolved_material?: boolean;
  /** G493: the stored overspending result. Current period only (offset 0);
   *  null when none is stored, absent for closed periods and older payloads. */
  overspending?: Overspending | null;
  /** The period-level priced consequence the backend now ships. Optional/
   *  additive, unread by any consumer yet — typed here so future work
   *  (a period-level consequence surface) doesn't need to touch this file
   *  again. `move`/`horizon` are populated only for the matching
   *  `consequence` kind; both null for "bills_risk"/"permission"/null. */
  impact?: {
    consequence: "bills_risk" | "move_delta" | "horizon" | "permission" | null;
    move?: { usual: number; projected: number } | null;
    horizon?: { kind: "debt" | "goal"; name: string; from_month: string; to_month: string } | null;
    /** Whether the reading's unresolved-money hedge fired this request —
     *  see `unresolved_material` above, the field actually meant for
     *  frontend use; this is the raw backend flag, unread by any consumer. */
    unresolved_hedge?: boolean;
  } | null;
};

export type PaceDetail =
  | { status: "unavailable" }
  | {
      status: "ok";
      period: {
        start: string;
        end: string;
        days_elapsed: number;
        days_left?: number;
        offset: number;
        closed: boolean;
      };
      pace: {
        state?: PaceState;
        pot?: number;
        sustainable?: number | null;
        actual: number;
        discretionary_so_far: number;
      };
      choices: PaceChoice[];
      notable_day: PaceNotableDay | null;
    };


export type Pace = {
  state: PaceState;
  pot?: number;
  days_left?: number;
  days_elapsed?: number;
  period_start?: string;
  discretionary_so_far?: number;
  sustainable?: number;
  actual?: number;
  period_allowance?: number;
  notable_day?: PaceNotableDay | null;
  split?: { commitment_total: number; discretionary_total: number; non_spend_total: number; planned_total: number; commitment_count: number; discretionary_count: number };
  series?: PaceSeriesPoint[];
};

export type SafeToSpend =
  | {
      data_version?: number;
      status: "insufficient_data";
    }
  | {
      data_version?: number;
      status: "ok";
      /** Single source of truth for what is free right now after the cash
       * forecast and set-asides. Equals safe_to_spend_cash since G413. */
      safe_to_spend: number;
      calculation_version?: number;
      next_payday: string;
      days_until_payday: number;
      /** G527: present only when the expected payday is a weekend or UK bank holiday.
       * `payday_roll_note` is plain copy ("Pay usually lands on ..."). */
      payday_rolled?: boolean;
      payday_original_date?: string;
      payday_rolled_date?: string;
      payday_roll_reason?: "weekend" | "bank_holiday";
      payday_roll_note?: string;
      /** G329: the server's one pay-period definition (same builder as
       * cashflow.period). Optional so a payload cached before it existed
       * degrades to the client seed until the next recompute. */
      period?: CashflowPeriod;
      bills_total: number;
      /** Own-account movements excluded because both accounts are already in
       * the spendable pool; exposed so the calculation can say this plainly. */
      pooled_transfers_excluded?: number;
      income_before_payday: number;
      /** G446: provenance for the exact income totals, without changing the forecast. */
      income_evidence?: IncomeForecastEvidence;
      buffer: number;
      state: "comfortable" | "tight" | "short";
      estimated: boolean;
      spendable_now?: number;
      payday_income?: number;
      card_debt?: number;
      pace?: Pace;
      last_synced?: string | null;
      /** £/period reserved for active commitments — absent or 0 when none. */
      commitments_reserved?: number;
      commitments_count?: number;
      /** Pay-period rhythm ("monthly", "weekly", "every 2 weeks") backing
       * commitments_reserved, so the line can say "each pay period
       * (monthly)" instead of the ambiguous "/period". Null/absent when
       * the user's rhythm is custom/irregular — render unqualified. */
      commitments_reserved_period_label?: string | null;
      /** Cash available after the dated forecast, buffer, plans and
       * envelopes. */
      safe_to_spend_cash?: number;
      /** Lowest projected balance after scheduled bills and pre-payday income,
       * before buffer, plans and allocations. */
      lowest_projected_balance?: number;
      /** G436: what Left to spend is made of. `accounts_total` is every counted current
       * account's own figure before its plans, added up (negatives included): balance plus
       * predicted money in less predicted money out over the pay period, an own-account transfer
       * being out on its source and in on its destination. Then `plans_total` and `buffer` come
       * off. Null/absent when the per-account figures could not be read (degraded). */
      left_to_spend_lines?: { accounts_total: number; plans_total: number; buffer: number } | null;
      /** Positive net card-balance growth observed this pay period (all
       * debits minus all credits, includes balance transfers). An information
       * fact only (G413): never subtracted from cash. */
      card_growth_total?: number;
      /** Purchases only this pay period, balance transfers/movement
       * excluded (G24). What the Home hero's "went on cards" line shows;
       * agrees exactly with the Cards page "What drove it" total. */
      card_new_spend_total?: number;
      /** RETIRED by G413: the server no longer sends this and nothing in the
       * product reads it. Kept optional only so historical /design fixtures
       * still type-check. */
      card_growth_reserved?: number;
      /** Copy treatment derived from the user's declared card terms. */
      card_growth_wording?: "carried" | "cleared_monthly" | null;
      /** Earliest learned repayment date for clear-monthly wording. */
      card_growth_due_date?: string | null;
      /** Unfilled allocation envelopes reserved from this pay period. */
      allocations_reserved?: number;
      allocations_count?: number;
      /** G231: accounts the user chose not to count towards Safe to Spend. */
      excluded_accounts_count?: number;
      excluded_accounts?: { id: string; name: string }[];
      /** Optional calculation health for rolling API deployments. */
      calculation_status?: "complete" | "degraded" | "syncing";
      /** G210: first-sync state behind a "syncing" status. */
      sync_state?: "idle" | "syncing" | "stalled" | "failed";
      unavailable_components?: string[];
      /** G506: accounts whose scheduled sync is overdue or failed, or whose consent has expired. */
      stale_accounts?: { id: string; name: string; reason: "sync_overdue" | "sync_failed" | "consent_expired"; as_of: string | null }[];
      /** Non-null only when state === "short" — which kind of shortfall.
       */
      short_reason?: "bills" | "cards" | "cards_unconfirmed" | null;  // "cards"/"cards_unconfirmed" retired by G413, fixtures only
      /** G218: the shortfall exists only because of set-asides (plans and
       * envelopes); cash after bills and buffer is not negative. Server rule
       * (net_position.plans_only_short_for); absent on older cached payloads,
       * where isPlansOnlyShort derives the same answer. */
      plans_only_short?: boolean;
    };

// ── Commitments — named future big expenses (holiday, car, fees) ─────────────

/** One funding pot linked to a commitment (goals v2 — multiple pots). */
export type CommitmentPot = {
  account_id: string;
  name: string | null;
  /** "connected" = live bank pot; "manual" = offline, updated by the user.
   * Offline pots never receive automated payday-plan legs. */
  kind: "connected" | "manual";
  /** When true the pot's whole balance counts (baseline 0) — chosen at link
   * time; otherwise only growth since linking counts. */
  count_existing: boolean;
  /** £ this pot currently contributes toward progress. */
  contributing_balance: number;
};

/** G256: the same fill rule shape set-asides carry. */
export type PlanFillRule = {
  match_type: "description_equals" | "description_contains";
  match_value: string;
};

/** G291: category evidence is separate from payment fulfilment and pot progress. */
export type PlanCategoryTracking = { category: string; destination_account_ids?: string[] };
export type PlanCategoryActivity = {
  category: string; mode: "spending" | "transfers";
  period_start: string; period_end: string; count: number;
  gross: number; refunds: number; amount: number;
  items: { id: string; date: string; label: string; amount: number }[];
};

/** G256: this pay period's fulfilment of a plan that has a fill rule. A
 * matched OUTGOING transfer from the paying account fulfils it; the sink
 * rising (`seen_in_sink`) is confirmation only. */
export type PlanFulfilment = {
  state: "fulfilled" | "partial" | "unmet";
  expected_pence: number;
  matched_pence: number;
  unmet_pence: number;
  seen_in_sink: boolean;
  matched: { date: string; amount: number; label: string }[];
};

export type PlanFillCandidates = {
  items: FillCandidate[];
  /** A rule proposed from the transfers that reached the plan's pot. Never applied for the user. */
  suggestion: (PlanFillRule & {
    fill_display_name: string;
    last_amount: number;
    last_date: string;
    occurrences_90d: number;
  }) | null;
};

export type GoalContributionPreview = {
  /** True when this is already the saved total for the live pay period. */
  unchanged?: boolean;
  period_start: string;
  period_end: string;
  target_date: string;
  requested_contribution: number;
  contribution: number;
  reserved: number;
  matched_this_period: number;
  remaining: number;
  remaining_after: number;
  later_periods: number;
  later_contribution: number | null;
  covers_remaining: boolean;
  capped: boolean;
  large_increase: boolean;
  blocked_reason: string | null;
  replaces_easing: boolean;
  preview_token: string;
};

export type AllocationContributionPreview = {
  period_start: string;
  period_end: string;
  requested_contribution: number;
  contribution: number;
  reserved: number;
  matched_this_period: number;
  next_contribution: number;
  unchanged: boolean;
  preview_token: string;
};

/** G351: a goal's contribution schedule. Amounts are integer pence, dates ISO. */
export type GoalSchedule =
  | { type: "equal" }
  | { type: "arithmetic"; start_pence: number; step_pence: number; step_unit: "day" | "week" | "period"; start_date: string; count: number | null; end_date: string | null }
  | { type: "fixed"; start_date: string; amounts_pence: number[]; unit: "period" }
  | { type: "percent_of_pay"; percent: number; start_date: string; expected_pay_pence: number | null; count: number | null; end_date: string | null };

export type GoalSchedulePeriod = { start: string; end: string; amount: number };

/** Authoritative schedule figures for the user's pay periods. Money is pounds. */
export type GoalSchedulePreview = {
  schedule: GoalSchedule;
  label: string;
  total: number;
  start_date: string;
  end_date: string;
  estimated: boolean;
  current_period: GoalSchedulePeriod;
  periods: GoalSchedulePeriod[];
  planned_to_date: number;
};

/** G475: the facts a card repayment plan row shows. Estimates, hedged when spoken. */
export type CardPlanFacts = {
  status?: "ready" | "pending" | "stale" | "unavailable";
  as_of?: string | null;
  reason?: string;
  card_name?: string | null;
  balance_owed?: number | null;
  this_period_planned?: number | null;
  paid_this_period?: number | null;
  paid_since_start?: number | null;
  paid_from_source_this_period?: number | null;
  reserved_from_source_this_period?: number | null;
  tracking_start?: string | null;
  display_period_planned?: number | null;
  amount_varies?: boolean;
  final_period_amount?: boolean;
  schedule_state?: "not_started" | "active" | "paused" | "ended";
  starts_on?: string | null;
  next_payment?: number | null;
  next_payment_date?: string | null;
  period_label?: string;
  would_clear_by_month?: string | null;
  would_clear_by?: string | null;
  /** G492: backend-proven payoff estimate. Older snapshots omit this entirely. */
  finish_estimate?: CardPlanFinishEstimate | null;
  promo?: CardPlanOfferFacts | null;
  offers?: CardPlanOfferFacts[];
};

/** A finish date is present only when the persisted forecast clears before its 0% offer ends. */
export type CardPlanFinishEstimate =
  | { status: "ready"; month: string; label: string; basis: "before_offer_end" }
  | {
      status: "unavailable";
      reason:
        | "future_plan"
        | "paused"
        | "ended"
        | "balance_cleared"
        | "offer_progress_unavailable"
        | "forecast_unavailable"
        | "no_payoff"
        | "offer_boundary";
    };

/** G492: positions, residual and target are computed and stored by the backend. */
export type CardPlanOfferFacts = {
  id?: string | null;
  until: string;
  balance: number | null;
  balance_is_offer: boolean;
  planned_by_end?: number | null;
  residual_at_end?: number | null;
  clears_before_end?: boolean;
  outlook?: "paused" | "short" | "behind" | "on_track";
  progress: {
    status: "ready" | "not_started" | "unavailable";
    reason?: string;
    basis?: "reconciled_single_offer";
    balance_as_of?: string;
    start_date?: string;
    target?: number;
    paid?: number;
    expected_by_now?: number;
    paid_percent?: number;
    expected_percent?: number;
  };
};

/** G476: one payment into a card, from both legs. `matched` means the paying account's debit was found. */
export type CardRepayment = {
  id: string;
  /** True when the rule is the payment's whole wording because no stable part was found. */
  rule_is_exact?: boolean;
  date: string | null;
  card_date: string | null;
  debit_date: string | null;
  amount: number;
  source_account_id: string | null;
  source_account_name: string | null;
  matched: boolean;
  narrative: string;
  fill_rule: PlanFillRule | null;
};

/** G476: a paying account the card's repayments came from, with its usual amount. */
export type CardRepaymentSource = {
  account_id: string; name: string; count: number; usual_amount: number; last_date: string | null;
};

/** G476: one row from the card-plan search (the card's or the paying account's). */
export type CardPlanSearchItem = {
  id: string; account_id: string; account_name: string; on_card: boolean; date: string | null;
  amount: number; direction: "in" | "out"; narrative: string; display_name: string; fill_rule: PlanFillRule | null; rule_is_exact?: boolean;
};

export type CardPlanSearch = { items: CardPlanSearchItem[]; total: number; limit: number; skip: number; has_more: boolean };

/** G475: what is already known about how a card is repaid. Empty fields mean ask. */
export type CardPlanPrefill = {
  card_account_id: string;
  card_name: string;
  /** G476: "<card name> repayment plan", never a person's name. */
  default_name?: string;
  repayments?: CardRepayment[];
  sources?: CardRepaymentSource[];
  source_choice_needed?: boolean;
  card_leg_match?: CardRepayment | null;
  recent_credits?: CardRepayment[];
  existing_plan_id: string | null;
  balance_owed: number | null;
  source_account_id: string | null;
  source_account_name: string | null;
  amount: number | null;
  amount_basis: "direct_debit" | "statement_estimate" | "fixed_payment" | "usual_repayments" | null;
  estimated: boolean;
  tracking_start: string;
  start_is_detected: boolean;
  fill_rule: PlanFillRule | null;
  schedule: GoalSchedule | null;
  detected: boolean;
};

export type Commitment = {
  /** G475: "card_repayment" for a plan whose target is a card, else absent. */
  plan_kind?: "card_repayment" | null;
  card_account_id?: string | null;
  card_plan?: CardPlanFacts;
  schedule_preview?: GoalSchedulePreview | null;
  /** G351: present only on a goal with a contribution schedule. Pounds, from the server. */
  schedule?: GoalSchedule | null;
  schedule_label?: string;
  this_period_amount?: number;
  next_periods?: GoalSchedulePeriod[];
  scheduled_total?: number;
  planned_to_date?: number;
  /** A reservation intention for this live pay period, never saved progress. */
  current_period_contribution?: Omit<GoalContributionPreview, "preview_token"> | null;
  category_tracking?: PlanCategoryTracking | null;
  /** Pause holds no contribution but retains this goal's existing pot claims. */
  paused?: boolean;
  planned_per_period_slice?: number;
  /** G256: the payment that fulfils each period's contribution, if the user chose one. */
  fill_rule?: PlanFillRule | null;
  fulfilment?: PlanFulfilment | null;
  paid_this_period?: boolean;
  paid_amount?: number;
  /** Paying account only. Funding pots remain receiving/progress accounts.
   * G230: the user's choice, or an inference from recent transfers into the
   * pot(s) (then `source_inferred` is true and nothing is stored). */
  source_account_id?: string | null;
  source_inferred?: boolean;
  source_unset?: boolean;
  source_account_name?: string | null;
  id: string;
  name: string;
  amount: number;
  target_date: string; // ISO date, first of the target month
  /** Funding pots (goals v2). Absent only on stale payloads — fall back to
   * funding_account_id. */
  funding_pots?: CommitmentPot[];
  /** @deprecated Mirrors the first pot for one release — prefer funding_pots. */
  funding_account_id: string | null;
  /** @deprecated Mirrors the first pot for one release — prefer funding_pots. */
  funding_account_name: string | null;
  source: "manual" | "can_i";
  status: "active" | "done" | "cancelled";
  progress: number;
  remaining: number;
  periods_left: number;
  per_period_slice: number;
  /** G228: the slice the engine would ask for without an easing. Equals
   * per_period_slice unless this period has been eased. */
  usual_slice?: number;
  /** G228: pounds asked of THIS period after an easing, null when not eased. */
  eased_this_period?: number | null;
  eased_mode?: "keep_date" | "keep_amount" | null;
  /** G228: the slice later periods carry (the engine's own rounding). */
  later_slice?: number | null;
  /** G228: periods eased in the rolling 12 months. */
  eased_count_12m?: number;
  /** G228: static reason easing is unavailable now, null when it may be used. */
  ease_blocked_reason?: string | null;
  /** Pay-period rhythm ("monthly", "weekly", "every 2 weeks") backing
   * per_period_slice — null when the user's rhythm is custom/irregular,
   * in which case surfaces should render unqualified ("a period"). */
  period_label?: string | null;
  on_track: boolean;
  /** Feasibility class — null when the underlying maths is unavailable. */
  feasibility?: CommitmentFeasibility | null;
  /** Hedged one-liner matching feasibility; absent when feasibility is null. */
  feasibility_note?: string;
  /** "caution" renders amber (debt-aware note); "info" is the normal slate
   * read. Falls back to feasibility === "stretch" when absent/null on older
   * payloads. */
  feasibility_tone?: "info" | "caution" | null;
  /** Sorted unique names of other ACTIVE goals sharing >=1 funding pot with
   * this one (the pot ledger — a pound is claimed by only the oldest goal).
   * Empty when this goal shares no pot with anything else. */
  shared_pot_goals: string[];
  /** Spend -> Plan bridge: set only when this period's spend is running far
   * enough ahead of usual that it could plausibly squeeze this plan's own
   * per-period slice. null otherwise (list_commitments only). */
  pace_note?: { text: string; link: "spend" } | null;
  /** Set when Penny (agent mode v1) created this goal via a confirmed
   * proposal, rather than the user creating it by hand. Origin badge only —
   * see Allocation's own `created_via` comment for the full doctrine. */
  created_via?: "penny" | null;
};

/** "surplus" fits the monthly spare rate; "savings" likely dips into savings;
 * "stretch" is neither (attention — amber, never red); "funded" has nothing
 * left to save (remaining <= 0) — render exactly like "surplus". */
export type CommitmentFeasibility = "surplus" | "savings" | "stretch" | "funded";

/** Live current-period planning data, separate from forecast arithmetic. */
export type AccountPlanData = {
  id: string;
  record_id: string;
  kind: "allocation" | "goal";
  /** G475: set when the "goal" is a card repayment plan, so rows say repayment, not goal. */
  plan_kind?: "card_repayment" | null;
  card_account_id?: string;
  name: string;
  destination: string;
  destination_account_ids: string[];
  source_account_id: string | null;
  source_basis: "chosen" | "recent-transfers" | "unknown";
  /** G230: true when the source is a guess from recent transfers. */
  inferred?: boolean;
  source_account_name?: string | null;
  period_amount: number;
  filled_amount: number | null;
  remaining: number;
  /** G256: set when a goal plan carries a fill rule. */
  fulfilment?: PlanFulfilment | null;
  /** G256: the contribution was paid this period (why remaining reads 0). */
  paid_this_period?: boolean;
  paid_amount?: number;
  active: boolean;
};

/** Per-pot conflict detail on a commitment preview — who ELSE is drawing
 * from this pot (through the shared pot ledger) and what's left free. */
export type CommitmentPreviewPot = {
  account_id: string;
  also_funding: { name: string; amount: number }[];
  free: number;
};

/** Soft, non-blocking debt-aware consent step shown before a CREATE saves,
 * when the draft would run while the user's card plan is short or the draft
 * itself is a "stretch". Inform and price, never advise or block — the
 * backend never rejects a save based on this; it's purely a UI gate. */
export type CommitmentConsent = {
  required: boolean;
  title: string;
  lines: string[];
  actions: { anyway: string; later_date: string; debt_first: string };
};

/** Live verdict for a draft commitment — POST /commitments/preview. */
export type CommitmentPreview = {
  per_period_slice: number;
  periods_left: number;
  /** Balance counted up front from count-existing funding pots. */
  starting_progress?: number;
  feasibility: CommitmentFeasibility | null;
  feasibility_note?: string;
  feasibility_tone?: "info" | "caution" | null;
  /** One entry per submitted funding pot — live pot-ledger conflicts. */
  pots_detail: CommitmentPreviewPot[];
  consent: CommitmentConsent | null;
};

/** Per-pay-period envelope (GET/POST/PATCH/DELETE /allocations). Simpler than
 * a Commitment: one fixed amount per period, one fill RULE, no target
 * date/pot ledger. `remaining` is the UNFILLED portion of amount_per_period
 * this period — filled money has already left the balances, so
 * runway/safe-to-spend arithmetic must only ever subtract `remaining`,
 * never `amount_per_period` (that would double-subtract the part already
 * gone). `period_start`/`period_end` are server-authoritative — the card
 * never computes its own period, it just displays what the backend says is
 * "this period" so it resets in step with the data.
 *
 * Owner decision, 2026-08-29 (verbatim): "the same rule we have for the
 * offline account is what we should reuse here, can be exact match or
 * contains, and the effective date can be selected or choose the start of
 * the payment period." The fill rule (`match_type`/`match_value`) is the
 * SAME description-rule mechanism the offline-account mirror rules use —
 * not a whole transaction series. Category-type rules are not offered
 * here: an envelope fills from a specific payment, not a spend category.
 *
 * `recurrence` (owner correction, 2026-08-29, second round: "an allocation
 * isn't necessarily every month, it can be just once"): "every_period"
 * behaves as above forever; "once" applies ONLY to the pay period it was
 * created in — `period_start`/`period_end` then reflect that FIXED period,
 * not today's. Once that period is over the allocation is `completed`:
 * `remaining` is always 0 (it reserves nothing further) but the record
 * stays in listings — never deleted — so history stays honest. */
export type Allocation = {
  /** Current-period intention only. The recurring amount is unchanged. */
  current_period_contribution?: Omit<AllocationContributionPreview, "preview_token"> | null;
  category_tracking?: PlanCategoryTracking | null;
  /** An explicitly chosen outgoing payment on the paying account. Legacy
   * incoming-payment rules retain their separate flat matching fields. */
  fill_rule?: { match_type: "description_equals" | "description_contains"; match_value: string } | null;
  /** An intended receiving account, not an automatic payment rule. */
  destination_account_id?: string | null;
  /** Explicit paying account. Omitted legacy choices may be suggested separately. */
  source_account_id?: string | null;
  /** Manual allocations reserve from their source but never auto-match an
   * incoming payment.  Existing allocations retain payment matching. */
  tracking_mode?: "manual" | "existing_payment";
  id: string;
  name: string;
  amount_per_period: number;
  /** Total asked for this pay period, including any matched payment.
   * A current-period choice may be above or below the recurring amount. */
  period_amount?: number;
  /** G217: the one-period reduction in pounds, or null. Lapses with the period. */
  period_override?: number | null;
  fill_account_id: string;
  /** "description_equals" (exact, case-insensitive, trimmed) or
   * "description_contains" (substring of description + merchant_name). */
  match_type: "description_equals" | "description_contains";
  /** The text the rule matches against. */
  match_value: string;
  /** Cleaned label for the rule, e.g. "Saving Challenge (2026)" — defaults
   * server-side to the cleaned match_value when not separately given, so
   * the UI can say "fed by X" without re-deriving anything client-side. */
  fill_display_name: string;
  /** Date (YYYY-MM-DD) fill-matching starts counting from. Defaults to the
   * current pay period's start at creation — i.e. unchanged behaviour
   * unless explicitly set later/earlier. */
  effective_from: string;
  recurrence: "every_period" | "once";
  /** True once a "once" allocation's fixed period is in the past. Always
   * false for "every_period". A completed allocation reserves nothing
   * (`remaining` is always 0) but is kept, not deleted. */
  completed: boolean;
  /** True while today is still before the pay period containing
   * `effective_from` — the reserve hasn't started yet, so `remaining` is 0
   * (same double-count-guard shape as `completed`, opposite reason: this
   * one hasn't started rather than having finished). Always false once
   * `effective_from`'s period has arrived, and always false when
   * `completed`. */
  pending: boolean;
  active: boolean;
  filled_this_period: number;
  /** Unfilled remainder this period — the figure that reduces available cash. */
  remaining: number;
  period_start: string;
  period_end: string;
  /** Set when Penny (agent mode v1) created this envelope via a confirmed
   * proposal, rather than the user creating it by hand in the sheet. Origin
   * badge only — "set up with Penny", whisper-tier, no gradient, no icon
   * theatre (owner decisions locked). Absent/null on every hand-created
   * allocation and on any payload cached before agent mode existed. */
  created_via?: "penny" | null;
};

/** One entry from GET /allocations/fill-candidates?account_id=... — a
 * recent (90d) incoming transaction series on that account, grouped by
 * series_key. Powers the "which payment fills it?" picker step in
 * AllocationSheet. */
export type FillCandidate = {
  series_key: string;
  display_name: string;
  /** Validated matching text when a cleaned label differs from the feed. */
  match_value?: string;
  last_amount: number;
  last_date: string;
  occurrences_90d: number;
  is_transfer?: boolean;
  matched_pot_ids?: string[];
};

/** Hand-off from "Can I…?" — a ready-to-save commitment prefill. */
export type CanIOffer = {
  name: string;
  amount: number;
  target_date: string;
  per_period: number;
};

/** GET /can-i/suggestions — persistent, personalised chips for the bounded
 * Penny oracle conversation + prompt bar. Backend contract (may not be live
 * yet — every call site degrades to an empty/omitted read).
 *
 * `chip_id`/`params` (2026-09-06, Penny usage ring round) let a personalised
 * suggestion be answered for free through POST /penny/chip instead of a full
 * /can-i round-trip — currently only `chip_id: "can_i_amount"` with
 * `params: { amount, occasion }`. Both optional: a suggestion without a
 * `chip_id` behaves exactly as before (populates/sends as free text). See
 * PennyConversation.tsx's `sendChip`. */
export type CanISuggestionChip = { label: string; chip_id?: string; params?: Record<string, unknown> };
export type CanISuggestions = {
  chips: CanISuggestionChip[];
  context_line: string;
};

/** POST /penny/chip response (2026-09-06). `kind` tells the caller how this
 * was answered:
 * - "engine"/"explain": `answer` is a ready-to-render string, no LLM call
 *   was made — see PennyConversation.tsx's `sendChip`, which renders it as
 *   a normal (unmarked) assistant bubble.
 * - "llm": the backend has no free answer for this chip; the caller falls
 *   back to an ordinary api.canI() round-trip with the chip's own label as
 *   the typed question.
 * `facts` is opaque/unused today, typed loosely so a future chip can carry
 * structured data without another type change here. */
export type PennyChipResponse = {
  chip_id: string;
  kind: "engine" | "explain" | "llm";
  answer?: string;
  facts?: Record<string, unknown>;
};

/** A screen's structured, deterministic snapshot of what it is CURRENTLY
 * showing (B39, 2026-09-14) — the `view` argument to `api.canI` below.
 * Defined here rather than in components/PennySheetProvider.tsx (which
 * re-exports it) purely to avoid a module cycle: that file already imports
 * `api`/`SubscriptionInfo` from this one. See PennySheetProvider.tsx's own
 * copy of this doc comment (`setPennyScreenView`) for the full rationale on
 * what's deliberately included/excluded — kept there, not duplicated here,
 * since that's the file screens actually read when publishing one. */
export type PennyViewFigure = { key: string; label: string; value: string };
export type PennyScreenView = {
  route: string;
  scope?: string;
  verdict?: string;
  figures: PennyViewFigure[];
  asOf: string;
};

/** Thrown by api.canI on a 402 with `detail.code === "PENNY_LIMIT_REACHED"`
 * — the monthly Penny message cap (see /subscription's `usage.penny_limit`/
 * `penny_remaining`). Callers should catch this specifically (`instanceof
 * PennyLimitError`) to flip the composer into its resting state and record
 * the fresh usage figures, rather than showing the generic ErrorRetry
 * bubble a plain network/server error gets. Still an `Error` subclass, so a
 * caller that doesn't know about this type sees an ordinary rejection. */
export class PennyLimitError extends Error {
  readonly code = "PENNY_LIMIT_REACHED" as const;
  readonly used: number;
  readonly limit: number;
  readonly resets_on: string;
  readonly tier: string;
  constructor(detail: { used: number; limit: number; resets_on: string; tier: string }) {
    super("Penny message limit reached for this month");
    this.used = detail.used;
    this.limit = detail.limit;
    this.resets_on = detail.resets_on;
    this.tier = detail.tier;
  }
}

/** G248: POST /can-i answers 409 PENNY_CONVERSATION_FULL before any model call
 * when the stored chat has reached its turn cap. Callers show the composer's
 * "chat is full" state, never a generic error. */
export class PennyConversationFullError extends Error {
  readonly code = "PENNY_CONVERSATION_FULL" as const;
  constructor() { super("This chat is full. Start a new chat to carry on."); }
}

/** POST /can-i response. `headline`/`facts`/`out_of_scope` are additive —
 * an older backend returns only `reply`/`offer`, and callers must degrade
 * gracefully (render `reply` as plain body text) when they're absent.
 *
 * `explainer`/`topic` are the fold-in of the retired TaxChat popup: a
 * general-knowledge answer (e.g. tax) that isn't grounded in the user's own
 * balances, so it gets no verdict headline, just a markdown `reply` under a
 * quiet topic label. Checked in PennyConversation's `ask()` BEFORE the
 * `headline` branch, since a backend could in principle set both. */
export type CanIResponse = {
  reply: string;
  offer?: CanIOffer | null;
  /** The backend sends explicit JSON `null` here on the explainer/tax path
   * and on the AI-unavailable fallback, not just "field absent" — `| null`
   * reflects that wire shape (see backend/app/routers/can_i.py's resp_body
   * literals). Every call site already uses a truthy check, so `null` and
   * `undefined` behave identically today. */
  headline?: string | null;
  facts?: string[];
  out_of_scope?: boolean;
  explainer?: boolean;
  /** Explicit JSON `null` on every non-explainer path (same reasoning as
   * `headline` above), `"tax"` on the one path that's live today. */
  topic?: string | null;
  /** Agent mode v1 — two more branches, mutually exclusive with each
   * other on any one response. `proposal`
   * is present when Penny drafted a concrete action that needs an explicit
   * yes; `consent_required` is present instead, with no proposal, when the
   * ask was action-shaped but the user has never said yes to Penny acting
   * on their behalf at all — see PennyConversation.tsx's ProposalMsg /
   * ConsentMsg for how each renders. */
  proposal?: PennyProposal | null;
  consent_required?: boolean;
  /** G251: a typed table the app draws itself (see lib/pennyTable.ts). */
  table?: import("./pennyTable").PennyTableBlock | null;
  /** G252: a typed chart spec the app draws itself (see lib/pennyChart.ts). */
  chart?: import("./pennyChart").PennyChartSpec | null;
  /** G334: a typed move-route card the app draws itself (see lib/pennyMovePlan.ts). */
  move_plan?: import("./pennyMovePlan").PennyMovePlan | null;
  /** G254: true when the answer loop failed on the server (not a refusal, not
   * stored): `reply` says so plainly and the client offers Try again. */
  retry?: boolean;
  /** G248: present when the question was sent with a conversation id. */
  conversation?: { id: string; turn_count?: number; at_cap?: boolean; missing?: boolean; error?: boolean; skipped?: boolean };
};

/** G248: Penny chat history, see backend/app/services/penny_conversations.py. */
export type PennyConversationSummary = {
  id: string;
  title: string;
  created_at: string | null;
  updated_at: string | null;
  /** One line: the last Penny reply. */
  preview: string;
  turn_count: number;
  at_cap: boolean;
};
export type PennyConversationTurn = { role: "user" | "assistant"; text: string; ts?: string | null; proposal_id?: string; proposal?: PennyStoredProposal | null; table?: import("./pennyTable").PennyTableBlock | null; chart?: import("./pennyChart").PennyChartSpec | null; move_plan?: import("./pennyMovePlan").PennyMovePlan | null };
export type PennyConversation = PennyConversationSummary & { turns: PennyConversationTurn[] };

/** Agent mode v1's confirm card (owner decisions locked: confirm-as-is, no
 * inline edits, one-time consent, origin badges, 15-min server-enforced
 * TTL) — Penny drafted a concrete action (an envelope, a goal, a one-off)
 * and needs an explicit yes before anything happens. `params` is opaque to
 * this frontend (whatever POST /penny/proposals/{id}/execute needs
 * server-side to actually create the thing) and is never read or edited
 * here — only `summary`/`consequence` render, because inline editing isn't
 * offered at all: if the user wants it different, they say so in chat and
 * get a fresh proposal. `proposal_id` is short-lived; an expired/cancelled
 * execute attempt rejects with a human `detail` string (see
 * api.executePennyProposal). See PennyConversation.tsx's ProposalMsg /
 * ProposalConfirmCard. */
export type PennyProposal = {
  proposal_id: string;
  kind: string;
  summary: string;
  consequence: string;
  params: Record<string, unknown>;
  /** B59: the changed field, so the card can say what moves from what to what.
   * Null when a proposal has no single before and after. */
  before?: string | null;
  after?: string | null;
  entity?: string | null;
  destructive?: boolean;
};

/** B59: the compact proposal block stored on an assistant turn, so a restored
 * chat rebuilds the card. `status` is the proposal's live state at read time. */
export type PennyStoredProposal = {
  /** Safe scheduled-goal display fields, read from the live pending envelope. */
  params?: Record<string, unknown>;
  proposal_id: string;
  kind: string;
  summary: string;
  consequence: string;
  before: string | null;
  after: string | null;
  entity: string | null;
  destructive: boolean;
  status: "pending" | "executed" | "cancelled" | "expired";
};

export type CompanionAction = {
  label: string;
  route: string;
  kind?: string;
};

export type MoveMapAccount = {
  account_id: string;
  name: string;
  provider: string;
  balance: number;
  /** G359: server sentence label that tells two same-bank accounts apart, e.g. "your Barclays current account". */
  display_label?: string | null;
};

export type MoveMap = {
  from: MoveMapAccount & {
    safe_note: string;
    /**
     * £ already held back this period for own-account allocations (e.g. a
     * "Saving Challenge" envelope) THIS source funds — 0 when none. Disclosure
     * only: the move amount above already accounts for it server-side (see
     * backend/app/services/companion.py's `_reserved_for_allocations`, owner
     * fix 2026-08-31).
     */
    reserved_for_allocations?: number;
    /** G428: "savings" when this source is a savings account (a suggestion in the watch tone). Absent for a current account. */
    source_kind?: "savings";
  };
  to: MoveMapAccount & { incoming: string };
};

export type PlanMove = {
  headline: string;
  amount?: number;
  move_map: MoveMap;
};

export type PlanDestBill = {
  label: string;
  amount: number;
  /** Original occurrence identity for a planned move that can be skipped. */
  key?: string;
  /** ISO date for this individual payment, rather than the plan's earliest date. */
  expected_date?: string | null;
  /** G502: stable occurrence id that skip sends. */
  occurrence_id?: string | null;
  days_past_due?: number;
  /** Only overdue own-transfer occurrences expose the per-month skip action. */
  can_skip?: boolean;
};
export type PlanDest = {
  account_id: string;
  name: string;
  /** G359: see MoveMapAccount.display_label. */
  display_label?: string | null;
  provider: string;
  balance: number;
  needs_total: number;
  needs_by: string;
  /** Label of the latest bill's date (G184); absent on older cached plans. */
  needs_by_last?: string;
  /** ISO dates behind `needs_by` / `needs_by_last`. */
  needs_by_date?: string | null;
  needs_by_last_date?: string | null;
  bills: PlanDestBill[];
  // True when this destination has no in-window bill at all — the account
  // is simply overdrawn right now (a live balance read, not a projection).
  // `needs_total`/`bills`/`needs_by` carry no meaning in that case.
  is_overdraft?: boolean;
};

export type PaydayProposal = {
  key: string;
  merchant: string;
  amount: number;
  occurrences: number;
  schedule: { type: string; weekday?: number };
  schedule_label: string;
  payday_phrase: string;
  pay_period_config: unknown;
  next_date: string;
  last_seen: string;
  account_id: string;
};

export type ConfirmPaydayResponse = {
  ok: boolean;
  payday: string;
  schedule: { type: string; weekday?: number };
  schedule_label: string;
  payday_phrase: string;
  pay_period_config: unknown;
  merchant: string;
  amount: number;
  period: { start: string; end: string };
};

/** A goal or set-aside whose money leaves from an account (G350). */
export type PaydayPlanReason = {
  name: string;
  kind: "goal" | "card_plan" | "set_aside";
  amount: number;
};

/** One move the plan left out this month (G350). */
export type PaydayPlanLeftOut = {
  name: string;
  kind: "set_aside" | "goal" | "usual" | "destination";
  amount: number;
};

/** Set when the moves still add up to more than the pay after leaving legs out (G350). */
export type PaydayPlanOverSalary = {
  total: number;
  pay: number;
  short: number;
  /** True when the moves exceed the pay; false when they fit the pay but the salary account cannot spare them. */
  over_pay?: boolean;
  /** Whole pounds the salary account can spare after what it keeps for its own bills. */
  spare?: number;
};

export type PaydayPlanSalary = {
  account_id: string;
  name: string;
  provider: string;
  amount: number;
  stays: number;
  /** G350: goal and set-aside money sourced from this account that the plan keeps here rather than moving. */
  keeps?: (PaydayPlanReason & { source_assumed?: boolean })[];
};

export type PaydayPlanDest = {
  account_id: string;
  name: string;
  provider: string;
  balance: number;
  bills_total: number;
  bill_count: number;
  spend_typical: number;
  buffer: number;
  target: number;
  move: number;
  usual: number | null;
  /**
   * @deprecated G402: always "spend". One formula for every row (bills leaving
   * the account + declared needs sourced from it, a buffer only when bills
   * leave it); account type is never consulted. The card does not read it.
   * Kept so older frozen fixtures still type-check. Formerly (G129): which
   * target/move formula this destination followed, "savings" or "spend".
   */
  destination_kind?: "savings" | "spend";
  /**
   * @deprecated G402: always false. A savings pot is never a payday plan
   * destination any more and habitual mirroring is gone; the plan carries
   * `habitual_note` instead. Kept so older frozen fixtures still type-check.
   * Formerly: true when this was a savings pot with nothing owed (no bills)
   * but a habitual amount still moving — an accumulation top-up, not a
   * shortfall to cover (G129, G128 note). Server-computed; never infer this from
   * `target === 0`, which only ever held by accident of a backend defect
   * (G129) now fixed. Optional only for the same frozen-fixture reason as
   * `destination_kind` above.
   */
  habitual_top_up?: boolean;
  /**
   * Active commitment(s) (goals v2) whose per-period slice is flooring this
   * dest's move — e.g. ["Summer holiday"] on a Saving Challenge leg. Absent
   * when no commitment routes here. See backend/app/services/companion.py's
   * `_active_commitment_slices` and the `_dest_entry["commitment_names"]`
   * assignment in the payday-plan dest-building loop.
   */
  commitment_names?: string[]; // no longer emitted (G350); kept for frozen fixtures
  /**
   * Goals and set-asides this account is the SOURCE of (G350): their money
   * leaves from here, so this row's move includes them. Absent when none.
   * Goal and set-aside money is tracked at its source, never at the pot it
   * ends up in. See `_plan_source_needs` in backend/app/services/companion.py.
   */
  reasons?: PaydayPlanReason[];
  /**
   * Sum of MOVEMENT bills on this account excluded from `bills_total`
   * because their learned destination is one of the user's own accounts
   * (backend/app/services/companion.py's `_is_own_transfer_bill`, owner
   * directive 2026-08-29: the plan sizes off payments and card cadence,
   * "not taking into account any transfers"). Disclosure only — not yet
   * rendered by PaydayPlanCard.
   */
  own_transfers_skipped?: number;
};

/**
 * Items scheduled ON payday itself (2026-08-28 decision: payday-day items
 * belong to the NEXT pay period's arithmetic, not the one ending today, but
 * stay visible as a distinct "payday split"). Present on a `payday_plan`
 * CompanionItem only when payday-day bills/movements exist — see
 * backend/app/services/companion.py section 5c and app/services/
 * pay_period.py's is_payday_day.
 */
export type PaydaySplit = {
  total: number;
  count: number;
  expected_in: number;
  accounts: { account_id: string; name: string; out: number }[];
};

/**
 * Present only when an account funding the payday_split is genuinely at
 * risk: its payday-morning balance, INCLUDING any confirmed payday-day
 * income already vetted for that account, still falls short of what
 * leaves it on payday (G163, 2026-09-25 — replaces the old "if the salary
 * is late" conservatism, which assumed the salary away by construction).
 * Omitted entirely (not null) when no account is at risk — see
 * companion.py section 5c. `copy` arrives pre-written and hedged; render
 * it verbatim, never re-derive its wording.
 */
export type PaydaySplitRisk = {
  account_id: string;
  name: string;
  shortfall: number;
  copy: string;
};

/**
 * One entry inside an "unfunded_move" CompanionItem's `moves` list — a
 * pending OWN transfer (movement) the conservative walk says the source
 * account can't fund. Shape confirmed against the actual emission in
 * backend/app/services/companion.py's `_um_moves` build (2026-08-27, the
 * owner's due-but-unfunded-movement extension), NOT the earlier placeholder
 * spec this was first drafted against — `key` (not `name`) is the series
 * identifier api.skipUpcomingOccurrence needs as its `key` param,
 * `expected_date` is already the ORIGINAL due date (backend resolves
 * original_date ?? expected_date before emitting), and `amount` arrives
 * pre-rounded to whole pounds (`int(round(...))` server-side), not pence.
 */
export type UnfundedMoveEntry = {
  key: string;
  label: string;
  amount: number;
  expected_date: string | null;
  /** G502: stable occurrence id that skip sends (falls back to expected_date for older responses). */
  occurrence_id?: string | null;
  days_past_due: number;
  source_account_id: string;
  source_name: string;
  source_bank: string;
  // G42 (2026-09-11): the reused cover-plan source finder's verdict for
  // THIS move's account — null on every field when no viable source
  // exists (the card's `body` then carries today's original notice
  // sentence instead). `suggested_from_name` is only populated for a
  // single-source suggestion; a split across multiple sources leaves it
  // null and `suggested_from_count` says how many, matching the sibling
  // "move" card's own singular-vs-multi-row split.
  suggested_amount?: number | null;
  suggested_from_name?: string | null;
  suggested_from_count?: number;
  suggested_covers_all?: boolean | null;
  // G44 (2026-09-11): the FULL per-leg breakdown behind `suggested_amount`
  // — one entry per source account, in the same shape MoveCard's own
  // `move_map.from` legs use (account_id/name/provider/amount), so
  // UnfundedMoveCard can render each source as its own row via the shared
  // MoveSourcesLedger component (HomeBrief.tsx) instead of only stating a
  // count. Empty array (not null/undefined) when no viable source was
  // found, matching `suggested_from_count`'s 0 convention — the per-leg
  // amounts always sum to `suggested_amount` (backend-asserted, see
  // backend/tests/test_unfunded_move.py).
  suggested_sources?: { account_id: string; name: string; provider: string; amount: number; savings?: boolean }[];
  /** G428: plain sentence naming the one savings account suggested for what current accounts cannot cover (watch tone). */
  suggested_cover_note?: string;
};

/**
 * The ranked fact shown between a Home brief card's headline and its
 * supporting detail. The backend supplies this as presentation data so the
 * UI never has to recover a financial figure or date by parsing prose.
 */
export type CompanionBriefLead = {
  value: string;
  companion: string;
};

/**
 * G217: payload of an `allocation_shortfall` item (backend/app/services/
 * companion.py section 6b). An account whose payments clear but which goes
 * short once this period's set-asides are applied. The shortfall belongs to
 * the set-aside, never to a bill.
 */
export type AllocationShortfallData = {
  /** Pounds short this period, attributed to the set-aside. */
  shortfall: number;
  /** True when the paying account is inferred from recent transfers. */
  estimated: boolean;
  paying_account: { account_id: string; name: string; provider: string };
  /** The allocation Reduce opens, with the per-period amount that clears the gap. */
  allocation: { id: string; name: string; period_amount: number; suggested_amount: number };
  other_allocation_count: number;
  /** Legs from the shared source finder, phrased as a recommendation (the app never moves money). Empty when no account can safely spare it. */
  moves: { amount: number; move_map: MoveMap }[];
};

/** G414: the plans covered by the account's combined suggested move. */
export type PlanShortfallData = {
  shortfall: number;
  estimated: boolean;
  paying_account: { account_id: string; name: string; provider: string };
  plans: { id: string; name: string; remaining: number; period_amount: number; kind: "goal" | "allocation" }[];
};

/**
 * G228: payload of a `plan_easing` item (backend/app/services/companion.py
 * section 6c). A goal plan whose paying account is short this period with no
 * safe move to cover it. `state` is "eligible" (one action), "capped" (the
 * reason, no action) or "deferred" (this period is already eased).
 */
export type PlanEasingData = {
  state: "eligible" | "capped" | "deferred";
  plan: { id: string; name: string };
  /** Pounds short this period, 0 for a deferred plan. */
  gap: number;
  usual_slice: number;
  /** The most that can come off this period: the whole usual contribution. */
  max_easing: number;
  periods_left: number;
  target_date: string;
  later_slice: number | null;
  eased_this_period: number | null;
  eased_mode: "keep_date" | "keep_amount" | null;
  eased_count_12m: number;
  cap_reason: string | null;
  paying_account_name: string | null;
};

/** One way of making up an easing, with the engine's own figures. */
export type PlanEaseOption = {
  later_slice: number | null;
  date_moves_periods: number;
  target_date: string;
  /** Static refusal copy from the server, null when allowed. */
  refused: string | null;
};

/** GET /commitments/{id}/ease-preview: both modes for one contribution. */
export type PlanEasePreview = {
  contribution: number;
  usual_slice: number;
  /** Pounds still to save before this period's contribution. */
  remaining: number;
  /** Pounds still to save once this period's contribution is made. */
  remaining_after: number;
  later_periods: number;
  blocked_reason: string | null;
  keep_date: PlanEaseOption;
  keep_amount: PlanEaseOption;
};

export type CompanionItem = {
  id: string;
  type: "move" | "rhythm" | "celebration" | "info" | "needle" | "ask" | "cliff" | "trajectory" | "payday_plan" | "intent_pace" | "unfunded_move" | "allocation_shortfall" | "plan_easing";
  headline: string;
  body: string;
  action: CompanionAction | null;
  estimated: boolean;
  brief_lead?: CompanionBriefLead;
  /**
   * G103, trajectory items only. The signifier the card should wear, decided
   * server-side because only the debt engine knows whether a balance that is
   * not coming down is also costing interest. "positive" = coming down,
   * "watch" = not coming down and either accruing interest or facing a known
   * 0% cliff, "neutral" = drift that is not costing anything yet. Absent on
   * any item persisted before G103, and on every other item type; CliffCard
   * falls back to the pre-G103 "watch" in that case.
   */
  tone?: "neutral" | "watch" | "positive";
  /**
   * G103, trajectory items only. Direction of the three-month movement in
   * what is owed. Drives the card's icon only — the direction is always
   * spoken in `headline` too, never carried by icon or colour alone.
   */
  trend?: "rising" | "falling" | "flat" | "unknown";
  move_map?: MoveMap;
  /** Present when type === "allocation_shortfall". */
  allocation_shortfall?: AllocationShortfallData;
  plan_shortfall?: PlanShortfallData;
  /** Present when type === "plan_easing". */
  plan_easing?: PlanEasingData;
  // `PlanMove[]` when type === "move" (MoveCard's leg list). When type ===
  // "unfunded_move" the backend reuses this SAME field name for an
  // unrelated shape (see UnfundedMoveEntry above, confirmed against
  // backend/app/services/companion.py's `_um_moves`/item_doc build,
  // 2026-08-27) — kept declared as `PlanMove[]` here rather than a widened
  // union so MoveCard's existing `m.move_map` reads stay soundly typed;
  // UnfundedMoveCard casts its own read of `item.moves` to
  // `UnfundedMoveEntry[]` instead, since `item.type` is the true
  // discriminant at runtime even though these two optional fields can't
  // share a TS-narrowable shape under one flat interface.
  moves?: PlanMove[];
  summary?: string;
  residual?: string;
  /** G428: when current accounts cannot cover it alone, the engine's plain sentence naming the one savings account suggested for the rest (watch tone). */
  cover_note?: string;
  cover_split?: { current_amount: number; savings_amount: number; savings_name: string; uncovered: number };
  overflow_note?: string;
  income_note?: string;
  assumed_incomes?: { name: string; amount: number; expected_date: string; basis?: "confirmed" | "reliable" | "steady" | null; estimated?: boolean }[];
  /** G359: set on the ask that carries a hedged income prompt ("confirm_salary" or "payday_funds_moves"). */
  income_note_kind?: "confirm_salary" | "payday_funds_moves";
  plan_dest?: PlanDest;
  /** G496: on the no-source cover item, the goals and set-asides a review could free. */
  last_resort?: LastResort;
  /** G212: account row for a cover plan card with no transfer source (readable name, balance and payments in one line). */
  dest_row?: { title: string; detail: string };
  covered?: boolean;
  sources_safe?: boolean;
  /**
   * True when at least one source leg's contribution to this move was
   * reduced by an envelope (allocation) reservation — see
   * `MoveMap.from.reserved_for_allocations` and backend/app/services/
   * companion.py's `_reserved_for_allocations` (owner fix, 2026-08-31).
   * Drives the assurance line's "...and envelopes" extra clause.
   */
  envelope_reserved?: boolean;
  amount?: number;
  secondary_action?: CompanionAction | null;
  /**
   * Review fix (G157, blocker 3): the small kind label AskGenericCard shows
   * above the headline ("Card detail" today) was hardcoded for the one ask
   * type that first used that card; a second ask type (ask:payer_lapsed)
   * rendered through it with the wrong label. The backend now sends the
   * right label per item; absent on any ask item persisted before this,
   * which the card falls back to "Card detail" for.
   */
  kind_label?: string;
  proposal?: PaydayProposal;
  // payday_plan fields — present when type === "payday_plan"
  total?: number;
  preview?: boolean;
  /**
   * ISO date of the REAL next payday this preview's simulated salary credit
   * is dated at (2026-08-29 FIX B — "the payday plan should forecast how we
   * should move money for the next period not today"). Present only on a
   * genuine `preview: true` item; drives the dated, hedged heading in
   * PaydayPlanCard. Absent on a live item — there's nothing to hedge, the
   * plan is the live one for the current window.
   *
   * G164 (2026-09-26): there is no `executed` state any more — the payday
   * plan is purely advisory, so once the pay lands there is nothing left to
   * validate or report; a plan whose destinations already clear on their
   * own the moment it would first be proposed (the user's own standing
   * orders got there first) is never persisted or built at all, so it
   * never reaches the frontend as an item.
   */
  next_pay?: string;
  dests?: PaydayPlanDest[];
  salary?: PaydayPlanSalary;
  trimmed?: boolean;
  /**
   * G402: true when the user has a habitual payday transfer the plan did not
   * include (no row for that account, or a move below the usual amount). The
   * card then says so in one line beside the "stays with you" figure.
   */
  habitual_note?: boolean;
  /** G350: present only when the suggested moves exceed the expected pay. */
  over_salary?: PaydayPlanOverSalary | null;
  /** G350: moves left out of this month's plan (empty when nothing was). */
  left_out?: PaydayPlanLeftOut[];
  /** G354: the one pay period this plan covers (ISO start/end, short label). */
  plan_period?: { start: string; end: string; label: string };
  payday_split?: PaydaySplit;
  payday_split_risk?: PaydaySplitRisk;
  // payload — present when type === "rhythm"; carries category, multiple, spent, period_end, dominant
  payload?: {
    category?: string;
    multiple?: number;
    spent?: number;
    period_end?: string;
    dominant?: { name: string; amount: number; date: string } | null;
  } | null;
};

/**
 * Per-account read of the cover-plan source finder's own usability test
 * (backend `_account_usable_by_finder`, G50, 2026-09-12). `short` mirrors
 * the finder's two ACCOUNT-INTRINSIC conditions for picking a leg, not a
 * client-side guess and not a plain "headroom <= 0" read:
 *   1. `headroom` (spare capacity after the account's own bills and the
 *      £10 buffer) must be at least £5 — an account with, say, £2 spare is
 *      never picked in any combination, so it counts as short too.
 *   2. a CURRENT (non-savings) account additionally counts as short when
 *      its own running balance goes negative, even with positive headroom;
 *      savings and offline accounts are exempt from this second check in
 *      the finder, so the same balance shape on a savings pot is NOT short.
 * NOT mirrored: the finder's per-call exclusions (this account IS the
 * destination being funded, it's toggled off, it's already been used
 * elsewhere this request) — those describe one specific funding attempt,
 * not a standing fact about the account, so they're out of scope for this
 * destination-independent read. G110 (2026-09-16): present on plain
 * `GET /today` too (Home's "spend from" line, lib/spendFromAccount.ts),
 * not just `GET /today/cover-plan` — same underlying snapshot, one more
 * key on a response Home already fetches every load, no extra backend work.
 */
// G114 (2026-09-17): `headroom` is the STANDING figure — bills/income netted
// off, unaffected by any live cover-plan move — which is what Settings'
// cover-plan sources card legitimately wants ("can this account ever be a
// source"). `spend_from_headroom` is a second, narrower figure: `headroom`
// less any amount a currently-displayed cover-plan move card is already
// taking out of this account. Home's spend-from line (lib/spendFromAccount.ts)
// must read `spend_from_headroom`, not `headroom` — spending the standing
// figure can make the account's own live move card impossible. Optional so
// older cached payloads (pre-G114) degrade to the standing figure rather
// than breaking; see spendFromAccount.ts's rankByHeadroom for the fallback.
//
// G436 (Kevin 2026-11-07): `spend_from_headroom` is the account's OWN Available,
// signed: its lowest point before payday (min of After payments and Lowest after
// payments, G238), less its own goals and set-asides, less any move set aside out
// of it (G410), plus any suggested move in from another CURRENT account. A
// suggested move from savings (G428) is shown on the destination
// (`covered_by_move`) but never added. It is negative when no current account
// covers the shortfall. No pool, no preference order, no allocation: the figures
// of every counted current account add up to Left to spend (less the lines in
// `left_to_spend_lines`). The client reads it as-is and never re-derives.
export type AccountEligibility = {
  short: boolean;
  headroom: number;
  spend_from_headroom?: number;
  /** G436: positive only because of a suggested move in from another current account. */
  spend_from_requires_move?: boolean;
  /** G436: the closing figure of the account's own walk (balance + predicted money in - out), before its plans. */
  after_payments_and_money_in?: number;
  /** G436: the account runs below zero before this money arrives (a warning, never part of the figure). */
  dips_below_zero?: { money_in_date: string };
  /** G436: the amount counted from suggested moves in from other current accounts (absent when none). */
  moves_in_total?: number;
  /** RETIRED by G436 (G414's preference-filled allocation); never sent now. Optional so old payloads and /design fixtures still type-check. */
  allocation_unassigned?: number;
  /** RETIRED by G436, see above. */
  allocation_order?: number;
  is_current_account?: boolean;
  /** G436: only sent for a non-current account (its protected move capacity). */
  account_headroom_raw?: number;
  /** RETIRED by G436 (there is no pool cap). */
  spend_from_capped?: boolean;
  // G238: the ONE per-account position (backend services/account_position.py),
  // the same figures Upcoming's account sheet shows. `spend_from_headroom`
  // is min(after_payments_and_plans, low_point_and_plans) less moves; it is 0 (not
  // shown) when `uncertain`. Pounds; null when unknown or uncertain.
  after_payments?: number | null;
  plans_reserved?: number;
  after_payments_and_plans?: number | null;
  // Mid-period minimum running balance, and that minus plans (null when uncertain).
  low_point?: number | null;
  low_point_and_plans?: number | null;
  uncertain?: boolean;
  estimated?: boolean;
  // G410 (2026-11-03): the earmark of a live suggested cover move, from the same
  // legs and move gate as the move card (absent when nothing is earmarked, so
  // a dismissed or no-longer-needed move leaves no trace). Source side:
  // `earmarked_total` is already excluded from `spend_from_headroom`.
  // Destination side: `covered_by_move` is what the suggested move would
  // cover and `short_after_cover` what would still be short. The walk figures
  // above are untouched; display only.
  earmarks_out?: { to_account_id: string; to_name: string; amount: number }[];
  earmarked_total?: number;
  covered_by_move?: { amount: number; shortfall?: number; savings_amount?: number; current_amount?: number; from: { account_id: string; name: string; amount: number; display_label?: string | null; source_kind?: "savings" }[] };
  short_after_cover?: number;
  /** G496: read-only last resort when no account can cover the gap; absent otherwise. */
  last_resort?: LastResort;
};

/** G496: goals and set-asides paid from a still-short account, largest first. Recommendation only. */
export type LastResort = {
  gap: number;
  total_frees: number;
  covers_gap: boolean;
  sentence: string;
  options: {
    plan_id: string;
    record_id: string;
    kind: "goal" | "set_aside";
    name: string;
    remaining: number;
    frees: number;
    covers_gap: boolean;
  }[];
};

export type TodayResponse = {
  data_version?: number;
  status: "ok";
  items: CompanionItem[];
  account_eligibility?: Record<string, AccountEligibility> | null;
  /** G493: the stored overspending result (null when none is stored). Read-only. */
  overspending?: Overspending | null;
};

export type CoverPlanResponse = TodayResponse;

export type SavingsAccountOption = {
  account_id: string;
  name: string;
  provider: string;
  balance: number;
  selected: boolean;
  manual: boolean;
};

export type SavingsInsights = {
  configured: boolean;
  accounts: SavingsAccountOption[];
  current_savings: number;
  target_amount: number;
  target_type: "months" | "amount" | null;
  target_months: number | null;
  pct_funded: number;
  months_funded: number;
  monthly_income: number;
  monthly_spending: number;
  monthly_surplus: number;
  months_to_target: number;
  funded_date: string | null;
  has_data: boolean;
};

export type SavingsGoalInput = {
  target_type: "months" | "amount";
  target_months?: number;
  target_amount?: number;
  account_ids: string[];
};

export function authHeaders(): HeadersInit {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

// A121 (pentest IOS-07/IOS-03, HIGH): the request gate. Thrown/rejected
// instead of a plain Error so callers can tell "the app lock refused this"
// apart from a real network failure and stay silent rather than showing an
// error toast for something that isn't a fault.
export class AppLockedError extends Error {
  constructor() {
    super("Request refused: Sorted is locked.");
    this.name = "AppLockedError";
  }
}

export function isAppLockedError(e: unknown): e is AppLockedError {
  return e instanceof AppLockedError;
}

// Every network call this module makes goes through the bare identifier
// `fetch` — get/post/del just below, plus every hand-rolled call further
// down in `api`. Verified: every one of those ~65 call sites already builds
// its headers from authHeaders() (this file has no unauthenticated fetch to
// accidentally over-gate), so shadowing the global here, once, is the
// single choke point every one of them passes through — there is no actual
// "the fetch wrapper" already in this file (get/post/del are three separate
// functions, and most other calls skip them entirely for FormData uploads,
// custom retry, etc.), so this shadow IS that wrapper, retrofitted in the
// one place common to all of them.
//
// Deliberately a rejected PROMISE, not a synchronous throw: most call sites
// below are plain, non-`async` arrow functions
// (`id => fetch(...).then(r => toJson(r))`), where a synchronous throw
// during evaluation of fetch's own arguments would escape the call as an
// uncaught exception at the CALL SITE, not a `.catch`-able rejection —
// exactly the "issues NO fetch, rejects with AppLockedError" contract this
// exists to guarantee needs a promise either way. `globalThis.fetch` is
// read lazily on every call (not captured once at module load) so a test
// stubbing `global.fetch` before calling an `api.*` method is honoured.
//
// Exemptions, matched on the request URL's PATHNAME (ignoring query/hash),
// not a substring of the raw URL string, so a request to an unrelated path
// cannot spoof an exemption by carrying one in a query parameter (e.g.
// `/foo?next=/auth/logout`), and `/auth/logout-not-really` does not match
// either since pathname equality (via endsWith on a full path segment
// boundary the API_BASE prefix already guarantees) requires the path to
// end exactly there.
//
//   - POST /auth/logout (A118) — revoking your OWN session is always safe
//     and desirable regardless of lock state, and A118's server-side
//     revocation is the entire point of that item (today, the client only
//     forgets the token locally; a stolen-but-not-yet-expired token stays
//     valid for up to 7 days otherwise). Independent review of THIS item
//     (A121) found that without this exemption, that guarantee would
//     depend on caller order: components/BiometricLock.tsx's
//     signOutInstead() happens to clear the lock signal before calling
//     logout(), so today the gate is already open by the time the
//     revocation call fires — but that is incidental and undocumented, not
//     a property of the gate itself. A future logout() caller that runs
//     while still locked (A124's auto-logout-on-401 handler) would have
//     its revocation POST silently rejected by this gate and swallowed by
//     A118's own try/catch, leaving the token valid for 7 days — exactly
//     the finding A118 exists to close.
//   - POST /auth/session/validate (A125) — components/AuthProvider.tsx's
//     mount-time check and its A124 focus/visibilitychange/resume
//     revalidate both need to keep confirming the session, including a
//     revoked-elsewhere 401, WHILE the device is biometric-locked, so a
//     phone left locked in a pocket still discovers a remote sign-out
//     rather than silently going stale until the next unlock. Added when
//     both call sites were moved from a raw `fetch` onto this shared
//     `gatedFetch`, closing the structural gap the A121 review raised
//     (A125): those two sites, plus lib/nativeAuth.ts's pre-session Apple/
//     Google exchange calls, previously bypassed this gate entirely by
//     construction rather than by an explicit, reviewable exemption.
// H168: the launch-time minimum-version check also runs while locked (and
// before sign-in): it reads nothing about the user and must be able to tell an
// out-of-date build to update even when the device is biometric-locked.
const APP_LOCK_EXEMPT_PATHS = ["/auth/logout", "/auth/session/validate", "/auth/version-status"];

function isAppLockExemptPath(input: RequestInfo | URL): boolean {
  try {
    let pathname: string;
    if (typeof Request !== "undefined" && input instanceof Request) {
      pathname = new URL(input.url).pathname;
    } else if (input instanceof URL) {
      pathname = input.pathname;
    } else {
      // Plain string — may be relative (this file's own calls are, e.g.
      // "/api/auth/logout"), so resolve against a throwaway base purely to
      // reach a proper `.pathname` with query/hash stripped; the base
      // itself is never used for anything but that parse. The cast is
      // safe: the two `instanceof` checks above have already excluded
      // Request and URL, so only the `string` arm of `RequestInfo | URL`
      // can reach here — TS just can't narrow that through the compound
      // `typeof Request !== "undefined"` guard on its own.
      pathname = new URL(input as string, "http://localhost").pathname;
    }
    return APP_LOCK_EXEMPT_PATHS.some((p) => pathname.endsWith(p));
  } catch {
    return false;
  }
}

function fetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  // A29: public design previews can render product components which call
  // this client internally. Refuse reads AND writes before any request
  // leaves the browser, including the app-lock exemptions. Check at call
  // time so client-side navigation into and out of /design is covered.
  if (typeof window !== "undefined" && /^\/design(?:\/|$)/.test(window.location?.pathname ?? "")) {
    return Promise.reject(new Error("Preview only. Nothing has been saved."));
  }
  if (isAppLocked() && !isAppLockExemptPath(input)) return Promise.reject(new AppLockedError());
  return globalThis.fetch(input, init).then((r) => { if (r.ok && isEndpointCacheWrite(input, init)) invalidateEndpoint(...TRANSACTIONS_CHANGED_KEYS); return r; });
}

// G425: the client endpoint cache (lib/endpointCache.ts) mirrors the server's
// data version: any successful write drops the money endpoints, so a dismissal,
// edit, set-aside or sync can never be followed by a cached pre-write payload.
// Excluded: reads, preferences (PreferencesContext invalidates only for the
// money fields, matching the server), category icon appearance, Penny chat turns and chips, auth and
// push registration, and the read-only POSTs (can-i, the cashflow, commitment,
// schedule and spend-intent previews, card payment-match preview, receipt
// scan), none of which move a cached figure.
const ENDPOINT_CACHE_WRITE_EXEMPT = /\/(?:policy-notice|preferences|categories\/icon|penny\/(?:chat|stream|history|chip)|auth|push|telemetry|analytics\/event|can-i|cashflow\/preview-rule|commitments\/(?:schedule-)?preview|spend\/intent-preview|card-terms\/(?:extract|[^/?]+\/payment-match-preview)|baskets\/scan-receipt)(?:[/?]|$)/;
function isEndpointCacheWrite(input: RequestInfo | URL, init?: RequestInit): boolean {
  const method = (init?.method ?? (typeof Request !== "undefined" && input instanceof Request ? input.method : "GET")).toUpperCase();
  if (method === "GET" || method === "HEAD" || method === "OPTIONS") return false;
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  return !ENDPOINT_CACHE_WRITE_EXEMPT.test(url);
}

// Test-only escape hatch: scripts/app-lock.test.mjs exercises the gate
// (including the /auth/logout exemption above) directly with raw URLs,
// since A118 (which adds the real api.logout() caller) is a sibling branch
// and does not exist here yet — the exemption is matched by path, so it
// works regardless of which of A118/A121 merges first. Same function as
// the shadowed `fetch` above, just reachable without importing the
// shadowed identifier itself.
export const gatedFetch = fetch;

// B31: server-side backstop on the native purchase gate (backend/app/routers/billing.py's
// _reject_native_platform) — see that function's own comment for the full
// reasoning on how strong a signal this is (a backstop against the
// accidental and careless case, not a security control, since anything
// the client sends is forgeable) and why an absent header is read as
// web, not refused.
//
// Deliberately duplicates nativeAuth.ts's canPurchaseInApp() fail-closed
// check (`Capacitor.isNativePlatform()`, any detection error treated as
// native) rather than importing it — nativeAuth.ts itself imports `api`
// from this file, so importing the other way would be a top-level
// circular import. Same small-duplication precedent as that file's own
// safeSerialize().
function isNativePurchaseContext(): boolean {
  try {
    return Capacitor.isNativePlatform();
  } catch {
    return true; // fail closed: treat an unknown platform as native
  }
}

function platformHeaders(): HeadersInit {
  if (!isNativePurchaseContext()) return {};
  let platform = "native";
  try {
    platform = Capacitor.getPlatform();
  } catch {
    /* keep the generic "native" value */
  }
  // H168: the build version, once the launch check has cached it.
  return { "X-Client-Platform": platform, ...versionHeaders() };
}

// H168: GET /auth/version-status. Unauthenticated-capable, fails open (any
// error resolves to "no update required"), and sends the platform and build
// version explicitly so it never depends on the cache being warm.
async function appVersionStatus(platform: string, version: string): Promise<{ update_required: boolean; store_url?: string }> {
  try {
    const res = await fetch(`${API_BASE}/auth/version-status`, {
      headers: { "X-Client-Platform": platform, "X-Client-Version": version, ...authHeaders() },
    });
    if (!res.ok) return { update_required: false };
    return await res.json();
  } catch {
    return { update_required: false };
  }
}

// Private go-live readiness board (/ops/go-live) — see
// backend/app/routers/ops.py + backend/app/services/backlog.py.
export type GoLiveDoc = { markdown: string; updated_at: string };
// E6: /ops/health (owner-only). Host and build facts from GET /ops/health;
// LLM usage and sync stats come from the existing /admin endpoints.
export type OpsHealth = {
  build: { release: string | null; release_short: string | null; environment: string; sentry_dsn_set: boolean };
  memory: { total_mb: number; available_mb: number; used_pct: number } | null;
  disk: { total_gb: number; free_gb: number; used_pct: number | null } | null;
  load: { cpus: number; load_1m: number; load_5m: number; load_15m: number } | null;
  uptime_hours: number | null;
  sentry: { configured: boolean; environment: string; links: { label: string; url: string }[] };
  mongo: { ok: boolean; ping_ms: number | null };
  // A167: Finexer webhook freshness; null when the summary could not be built.
  finexer_webhooks?: {
    signing_configured: boolean;
    last_received_at: string | null;
    minutes_ago: number | null;
    authorized_consents: number;
    consents_without_webhook: number;
    stale_hours: number;
    line: string;
    api_calls_today: number;
    api_calls_yesterday: number;
    webhook_syncs_today: number;
    poll_syncs_today: number;
    user_syncs_today: number;
    user_syncs_yesterday: number;
    history_syncs_today: number;
    history_syncs_yesterday: number;
  } | null;
  // A176: how fresh the bank's own data is; null when it could not be built.
  finexer_sync?: {
    alert: boolean;
    stale_hours: number;
    authorized_consents: number;
    consents_without_bank_data: number;
    consents_stale: number;
    oldest_bank_data_at: string | null;
    sync_429s_24h: number;
    sync_errors_24h: number;
    consents: { last_synced_to: string | null; age_hours: number | null }[];
    line: string;
  } | null;
  // A182: per consent, no ids. Null when it could not be built.
  finexer_consents?: {
    consents: {
      bank: string | null;
      status: string | null;
      renewed_at: string | null;
      next_reconfirm_by: string | null;
      reconfirm_overdue: boolean;
      history_requested_from: string | null;
      failure_code: string | null;
      failure_message: string | null;
    }[];
    reconfirm_due: number;
    failed: number;
  } | null;
  // A184: the last List events reconcile (counts only); null when it could not be built.
  finexer_events?: OpsFinexerEvents | null;
  // G443: the own-transfer judge's last run counts, summed over users (aggregate only).
  transfer_judge?: OpsTransferJudge | null;
  // G542: shadow payment_link summary stored at sync (counts only, users unnamed).
  payment_links?: OpsPaymentLinks | null;
};
export type OpsPaymentLinkCounts = {
  label?: string;
  total: number;
  unresolved: number;
  unresolved_pct: number | null;
  disagree: number;
  compared: number;
  disagree_pct: number | null;
  computed_at: string | null;
};
export type OpsPaymentLinks = {
  ok: boolean;
  users?: number;
  overall?: OpsPaymentLinkCounts;
  per_user?: OpsPaymentLinkCounts[];
};
export type OpsTransferJudge = {
  ok: boolean;
  prompt_version?: number;
  runs?: number;
  last_run_at?: string | null;
  capped_users?: number;
  candidates?: number;
  judged?: number;
  skipped_cap?: number;
  skipped_attempts?: number;
  skipped_run_limit?: number;
  errors?: number;
  stale?: number;
};
export type OpsFinexerEvents = {
  last_completed_at: string | null;
  minutes_ago: number | null;
  last_attempt_at: string | null;
  last_status: string | null;
  last_reason: string | null;
  received: number;
  missed: number;
  replayed: number;
  failed: number;
};
export type OpsFinexerEventsRun = {
  ran: boolean;
  complete: boolean;
  reason: string | null;
  received: number;
  missed: number;
  replayed: number;
  failed: number;
};
// E9: GET /ops/webhooks/recent (owner-only, allowlist projection).
export type OpsRecentWebhooks = {
  recent_webhooks: { received_at: string; provider: string; event_type: string; outcome: string; reason?: string }[];
  webhook_counts_24h: Record<string, Record<string, number>>;
  counts_truncated: boolean;
};
// E10: GET/PUT/DELETE /ops/settings (owner-only). Built from a server registry:
// non-secret operational settings only.
export type OpsSetting = {
  key: string;
  label: string;
  group: string;
  type: "bool" | "int" | "float" | "str";
  value: boolean | number | string | null;
  source: "database" | "env" | "default";
  default: boolean | number | string | null;
  min: number | null;
  max: number | null;
  confirm_on: boolean;
  help: string;
};
export type OpsCollector = {
  name: string;
  title: string;
  state: "ok" | "timed_out" | "not_configured" | "omitted" | "error";
  status: "ok" | "warn" | "crit" | "unknown";
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  values: Record<string, any>;
  as_of: string | null;
  note: string | null;
};
export type OpsTrendSummary = { n: number; min: number | null; avg: number | null; max: number | null; points: number[] };
export type OpsTrends = {
  metrics: Record<string, { label: string; unit: string; h24: OpsTrendSummary; d7: OpsTrendSummary }>;
  error?: boolean;
};
// E8: GET /ops/health/alerts and POST /ops/health/alerts/test.
export type OpsAlert = {
  key: string;
  state: "open" | "resolved";
  severity: "warn" | "crit" | null;
  title: string | null;
  body: string | null;
  first_seen: string | null;
  last_notified: string | null;
  resolved_at: string | null;
  count: number;
};
export type OpsAlerts = {
  enabled: boolean;
  config?: { cooldown_hours: number; warn_streak: number; hourly_cap: number };
  open: OpsAlert[];
  history: OpsAlert[];
  cap?: { sent_this_hour: number; suppressed_this_hour: number };
  error_types_last_hour?: number;
  error?: boolean;
};
export type OpsAlertTest = {
  sent: boolean;
  throttled: boolean;
  enabled: boolean;
  retry_after_s?: number;
  delivery?: { attempted: number; delivered: number; failed: number };
  note?: string | null;
};
export type OpsLlmUsage = {
  month: string;
  totals: { cost_usd: number; calls: number; users: number };
  by_pipeline: { pipeline: string; cost_usd: number; calls: number; avg_latency_ms: number }[];
};
export type OpsSyncStats = {
  last_reconcile: { reconciled?: number; skipped_on_upload?: number; skipped_fresh?: number; overflow?: number; at?: string } | null;
  tips_research: { status: string; line: string | null };
  finexer_requests: { count: number; mean: number; max: number };
  orphaned_revocations: { pending: number };
};

export type GoLiveResponse = {
  files: {
    todo?: GoLiveDoc;
    compliance?: GoLiveDoc;
    pricing?: GoLiveDoc;
  };
  items: GoLiveItem[];
  questions: GoLiveQuestion[];
};
export type GoLiveActionResponse = GoLiveResponse & { committed: boolean };

// E12: owner-only People page (backend/app/routers/ops_people.py). A null
// field means "not recorded" (never invented): signed_up_at is never stored,
// last_active_at is the closest stored thing to a last sign-in.
export type OpsPerson = {
  // Opaque (a hash of the normalised address): safe in a URL, never an email.
  id: string;
  email: string;
  owner: boolean;
  allowlist_status: "invited" | "revoked" | "none";
  // E13: what sign-in would do with this person, from the server's one rule.
  access: "owner" | "allowed" | "no_access" | "revoked";
  source: "owner" | "invite" | "migrated" | "open_signup" | "backfill";
  invited_at: string | null;
  signed_up: boolean;
  signed_up_at: string | null;
  last_active_at: string | null;
  sign_in_method: string | null;
  plan: string | null;
  plan_status: string | null;
  trial_ends_at: string | null;
  on_trial: boolean;
  /** C46: the plan is an Apple Sandbox test purchase, not a paying customer. */
  plan_is_test?: boolean;
  banks_connected: number | null;
  accounts: number | null;
  last_sync: string | null;
  penny_messages_this_month: number | null;
  // G469: counts and dates only, never a description.
  transfer_matcher?: OpsTransferMatcher | null;
};
export type OpsTransferMatcher = {
  month: string;
  sent_this_month: number;
  monthly_cap: number;
  waiting: number;
  last_run: {
    at: string | null;
    status: string;
    candidates: number;
    judged: number;
    skipped_cap: number;
    skipped_run_limit: number;
    skipped_attempts: number;
    errors: number;
    stale: number;
    prompt_version: number;
  } | null;
};
// E14: one person's subscription, as the owner sees it
// (backend/app/routers/ops_people_subscription.py).
export type OpsSubscription = {
  tier: "statements" | "lite" | "standard" | "plus";
  billing_period: string | null;
  provider: "none" | "stripe" | "apple" | "google";
  provider_live: boolean;
  live_provider: "stripe" | "apple" | "google" | null;
  status: "active" | "trialing" | "past_due" | "expired" | "default" | string;
  trial_started_at: string | null;
  trial_ends_at: string | null;
  renews_at: string | null;
  cancels_at: string | null;
  has_paid_subscription: boolean;
  /** C46: the plan in force is an Apple Sandbox (TestFlight or App Review) test purchase. */
  is_test_purchase?: boolean;
  tier_source: string | null;
  manual_grant: { tier: string | null; expires_at: string | null; lapsed: boolean } | null;
  can_reset_trial: boolean;
  penny: {
    monthly_allowance: number | null;
    used: number;
    remaining: number | null;
    topup_messages: number;
    packs: { messages: number; remaining: number; source: string; expires_at: string | null; is_test?: boolean }[];
  };
  mcp: { allowance: number | null; used: number; remaining: number | null };
  pack_ids: string[];
  /** C48: times this person's Apple ID held a subscription owned by another Sorted account (masked owner and time only). */
  apple_mismatch?: { count: number; recent: { at: string | null; owner_hint: string | null }[] };
};
export type OpsAuditEntry = {
  at: string | null;
  actor: string | null;
  action: "invite" | "allow" | "backfill" | "revoke" | "restore" | "erase" | string;
  target: string | null;
  detail: string | null;
};
export type OpsPeopleResponse = {
  // E13: true when open sign-up is on, so people with no access can still sign in.
  open_signup?: boolean;
  people: OpsPerson[];
  next_cursor: string | null;
  audit: OpsAuditEntry[];
  not_recorded: string[];
};
// B20: admin-composed offer broadcasts — owner-only compose/preview/send
// surface (backend/app/routers/broadcast.py) plus the in-app-card half any
// signed-in user reads (`GET /offers`). Never carries the raw recipient
// list to the browser, only a count and a masked sample — see
// broadcast.py's `_public_broadcast`.
export type BroadcastAudience =
  | { type: "everyone" }
  | { type: "tier"; tier: "statements" | "lite" | "standard" | "plus" }
  | { type: "state"; state: "penny_cap" };

export type BroadcastRecord = {
  id: string;
  title: string;
  body: string;
  url: string;
  audience: BroadcastAudience;
  status: "draft" | "sending" | "sent";
  recipient_count: number;
  recipient_sample: string[];
  created_at: string;
  created_by: string;
  sent_at: string | null;
  dry_run: boolean | null;
  results: {
    recipient_count: number;
    delivered: number;
    skipped_optout: number;
    skipped_already_sent: number;
  } | null;
};

export type OfferCardData = {
  id: string;
  title: string;
  body: string;
  url: string;
  sent_at: string;
};

export type GoLiveItemAction =
  | { action: "done"; commit?: string }
  | { action: "reopen" }
  | { action: "todo" }
  | { action: "start" }
  | { action: "block"; reason: string }
  | { action: "reject"; reason: string }
  | { action: "note"; text: string }
  | { action: "owner"; owner: GoLiveOwner }
  | { action: "priority"; priority: "p1" | "p2" | "p3" }
  | { action: "unblocks"; questions: string[] }
  | { action: "uat"; link: string }
  | { action: "approve"; choice: string }
  | { action: "cancel"; reason: string };

/** Thrown by get<T>/post<T> on a non-2xx response. Carries the HTTP
 * `status` and the raw `detail` from the JSON error body (if any) so a
 * caller that needs to branch on the failure kind (a 402 tier gate, a 409
 * conflict, ...) can check `err.status` instead of string-matching
 * `message`. `message` itself is already humanised via
 * humanizeErrorDetail below: a structured tier-gate `detail` becomes its
 * `message` field or a friendly fallback, and a non-JSON body keeps
 * today's plain `${status} ${statusText}` line unchanged. */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;
  constructor(status: number, detail: unknown, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

// A124: global 401 handling. A session revoked elsewhere (another device's
// sign-out, account deletion, the dormant sweep) used to be experienced as a
// wall of per-card errors — every card's own fetch 401s and each renders
// whatever error state it happens to have, never a clean sign-out. get<T>/
// post<T>/del<T> below, plus toJson (the shared parser every hand-rolled
// `fetch(...).then(r => toJson(r))` call in this file already routes
// through), all funnel a 401 through reportIfUnauthorized so AuthProvider
// only has to register ONE hook to react everywhere at once.
//
// This is a closed, explicit exemption list, not an "/auth/" prefix match:
// several bank-LINKING routes also happen to live under /auth/ (finexer,
// yapily, truelayer, the legacy provider — see LEGACY_BANK_ID above) and
// those are ordinary authenticated calls that must still trigger sign-out on
// a revoked session. Only the login/session-check surface, and the one
// truly public route this file calls, are exempt:
//   - POST /auth/session/validate — the re-validation check itself. A 401
//     here means "you are not signed in", which is the exact case
//     AuthProvider is asking about, not a surprise revoke to react to.
//     AuthProvider calls this with a raw `fetch`, not get/post/del, so this
//     entry is defensive (a future caller routing it through this file)
//     rather than live today.
//   - GET /auth/google, /auth/google/callback, /auth/google/mobile,
//     /auth/google/mobile-callback, POST /auth/google/native, POST
//     /auth/apple/native, GET /auth/mobile/poll — the Google/Apple sign-in
//     round trip. This app has no separate "sign-up" route: the same OAuth
//     flow doubles as sign-up, gated server-side by the invite allowlist.
//     All of these are called via lib/nativeAuth.ts's own raw `fetch`, not
//     through this file's helpers, so these entries are defensive too.
//   - POST /auth/logout (A118) — the explicit sign-out call. A 401 here just
//     means the token was already revoked (another device signed out
//     everywhere first); the caller is signing out anyway, so it must NOT
//     raise the "signed out on another device" flow on the device that
//     tapped logout. AuthProvider.logout() calls api.logout() (which routes
//     through toJson) BEFORE clearing the token locally.
//   - GET /health — the one route this file calls that needs no bearer at
//     all (backend/app/core/auth.py's `_OPEN_PATHS`), so it can never
//     genuinely 401 on a revoked session either way.
const UNAUTHORIZED_HOOK_EXEMPT_PATHS = [
  "/auth/session/validate",
  "/auth/google",
  "/auth/google/callback",
  "/auth/google/mobile",
  "/auth/google/mobile-callback",
  "/auth/google/native",
  "/auth/apple/native",
  "/auth/mobile/poll",
  "/auth/logout",
  "/health",
];

function isUnauthorizedHookExempt(responseUrl: string): boolean {
  let pathname: string;
  try {
    pathname = new URL(responseUrl).pathname;
  } catch {
    pathname = responseUrl.split("?")[0] || responseUrl;
  }
  // A124 review tightening: `pathname.endsWith(exempt)` exempted anything
  // ENDING in an exempt suffix — "/push/health" would have matched "/health"
  // the same as "/health" itself, and a future nested route under a
  // protected router could accidentally inherit an exemption it never
  // earned. Strip only a leading "/api" (the one path prefix this app's own
  // deployments put in front of every real route — see API_BASE), then
  // require EXACT equality against the exempt list, not a suffix match.
  const normalized = pathname.startsWith("/api/") ? pathname.slice(4) : pathname;
  return UNAUTHORIZED_HOOK_EXEMPT_PATHS.includes(normalized);
}

type UnauthorizedHandler = () => void;
let unauthorizedHandler: UnauthorizedHandler | null = null;
// Debounce: three cards firing the same stale token in parallel must still
// only sign the user out once. Set the instant the FIRST 401 is seen (not
// after the handler runs), so two 401s that resolve back-to-back before the
// handler's own state updates commit still only fire it once.
let unauthorizedFired = false;

/** Registered by AuthProvider once on mount. `null` unregisters (component
 * teardown, though AuthProvider itself never unmounts in practice). */
export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

/** Call once a session is confirmed good — a fresh sign-in, or a
 * session/validate call that came back ok — so a LATER revocation of that
 * new session can fire the handler again. Without this, the gate stays
 * shut forever after the first sign-out-elsewhere of a tab's lifetime. */
export function resetUnauthorizedGate(): void {
  unauthorizedFired = false;
}

function reportIfUnauthorized(res: Response): void {
  if (res.status !== 401 || isUnauthorizedHookExempt(res.url) || unauthorizedFired) return;
  unauthorizedFired = true;
  try {
    unauthorizedHandler?.();
  } catch {
    /* a broken handler must never break the caller's own rejection below */
  }
}

async function apiErrorFromResponse(res: Response): Promise<ApiError> {
  const fallback = `${res.status} ${res.statusText}`;
  let detail: unknown;
  try {
    const body = await res.json();
    if (body?.detail !== undefined) detail = body.detail;
  } catch {
    /* body wasn't JSON, keep the status line as the message */
  }
  return new ApiError(res.status, detail, humanizeErrorDetail(detail, fallback));
}

// A fetch that dies on a flaky network (e.g. WiFi→mobile handover mid-transfer)
// otherwise hangs indefinitely and pages spin forever waiting on Promise.all.
// Abort stalled GETs and retry once — GETs are safe to repeat.
async function get<T>(path: string, attempt = 0): Promise<T> {
  const resource = typeof window !== "undefined" ? upcomingReadResource(path) : null;
  const epoch = upcomingUpdates.snapshot().epoch;
  const token = getToken();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 25_000);
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      headers: authHeaders(),
      signal: controller.signal,
    });
    if (!res.ok) {
      reportIfUnauthorized(res);
      throw await apiErrorFromResponse(res);
    }
    let data = await res.json();
    if (resource) {
      if (!await upcomingUpdates.waitForWrites(epoch) || token !== getToken()) throw new Error("Financial read superseded by a session change");
      if (!upcomingUpdates.accepts(resource, data, epoch)) {
        // One fresh read after the receipt, never polling or promoting an
        // older snapshot to the acknowledged version.
        const fresh = await fetch(`${API_BASE}${path}`, { headers: authHeaders(), signal: controller.signal });
        if (!fresh.ok) { reportIfUnauthorized(fresh); throw await apiErrorFromResponse(fresh); }
        data = await fresh.json();
        if (token !== getToken() || !upcomingUpdates.accepts(resource, data, epoch)) throw new Error("The latest figures are still being prepared. Please retry the refresh.");
      }
      upcomingUpdates.observe(resource, data);
    }
    return data as T;
  } catch (e) {
    const aborted = e instanceof DOMException && e.name === "AbortError";
    const networkErr = e instanceof TypeError; // fetch network failure
    if ((aborted || networkErr) && attempt < 1 && (!resource || (epoch === upcomingUpdates.snapshot().epoch && token === getToken()))) return get<T>(path, attempt + 1);
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

async function post<T>(path: string, body?: unknown, extraHeaders?: HeadersInit): Promise<T> {
  return upcomingWrite<T>(path, "POST", body, extraHeaders);
}

async function upcomingWrite<T>(path: string, method: "POST" | "DELETE", body?: unknown, extraHeaders?: HeadersInit): Promise<T> {
  const change = typeof window !== "undefined" ? upcomingWriteChange(path, method, body, currentUpcomingMutationTarget()) : null;
  const token = getToken();
  const headers = { "Content-Type": "application/json", ...authHeaders(), ...extraHeaders };
  const operation = change ? upcomingUpdates.begin(change) : null;
  if (operation) invalidateEndpoint("today", "safe-to-spend", "cashflow");
  const write = async () => {
    if (operation && (operation.epoch !== upcomingUpdates.snapshot().epoch || token !== getToken())) throw new Error("Upcoming write superseded by a session change");
    const res = await fetch(`${API_BASE}${path}`, { method, headers, body: body ? JSON.stringify(body) : undefined });
    if (!res.ok) { reportIfUnauthorized(res); throw await apiErrorFromResponse(res); }
    return await res.json() as T;
  };
  try {
    const receipt = operation ? await upcomingUpdates.run(operation, write) : await write();
    if (operation) {
      if (token !== getToken()) throw new Error("Upcoming write superseded by a session change");
      if (method === "DELETE" && (receipt as { terms?: unknown }).terms === null) upcomingUpdates.noop(operation);
      else upcomingUpdates.acknowledge(operation, receipt);
    }
    return receipt;
  } catch (error) {
    if (operation) upcomingUpdates.fail(operation);
    throw error;
  }
}

async function patch<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    reportIfUnauthorized(res);
    throw await apiErrorFromResponse(res);
  }
  return res.json();
}

async function del<T>(path: string): Promise<T> {
  return upcomingWrite<T>(path, "DELETE");
}

// A handful of 402s (app.core.subscription's check_open_banking_allowed /
// check_statement_upload_allowed) carry a STRUCTURED `detail` object
// ({code, current_tier, limit, kind, message, ...}) rather than the plain
// string every other `detail` in this file is. Turning that straight into
// `new Error(detail)` stringifies the object to "[object Object]" — this
// picks `detail.message` (the backend already writes one for every gate)
// or, failing that, a friendly fallback keyed by `code`, so the upload
// sheet's existing error text (see StatementUpload.tsx) reads as a
// sentence instead of a stack-trace-looking blob.
const TIER_GATE_FALLBACK_MESSAGES: Record<string, string> = {
  OPEN_BANKING_NOT_IN_TIER: "Bank connections are not included in the Statements plan.",
  STATEMENT_UPLOAD_LIMIT_REACHED: "You have used this month's statement uploads. More are available next month.",
};

function humanizeErrorDetail(detail: unknown, fallback: string): string {
  if (typeof detail === "string" && detail) return detail;
  if (detail && typeof detail === "object") {
    const d = detail as { message?: string; code?: string; limit?: number; resets_on?: string };
    if (typeof d.message === "string" && d.message) return d.message;
    if (d.code === "STATEMENT_UPLOAD_LIMIT_REACHED" && d.limit != null && d.resets_on) {
      return `You have used this month's ${d.limit} statement uploads. More are available from ${d.resets_on}.`;
    }
    if (d.code && TIER_GATE_FALLBACK_MESSAGES[d.code]) return TIER_GATE_FALLBACK_MESSAGES[d.code];
  }
  return fallback;
}

// Every hand-rolled `fetch(...).then(r => r.json())` call below used to skip
// the ok check that get<T>/post<T> do — a FastAPI error body is still valid
// JSON, so those promises resolved on 4xx/5xx and callers never saw a
// rejection (design re-gate P0: teaching sheet reported success on a 401).
// Route every one of them through this so a non-2xx always throws.
async function toJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    reportIfUnauthorized(res);
    const fallback = `${res.status} ${res.statusText}`;
    let detail: unknown = fallback;
    try {
      const body = await res.json();
      if (body?.detail) detail = body.detail;
    } catch {
      /* body wasn't JSON — keep the status line */
    }
    throw new Error(humanizeErrorDetail(detail, fallback));
  }
  return res.json();
}

export type UserProfile = {
  full_name: string;
  name_tokens: string[];
  onboarding_complete: boolean;
  /** G482: the name the sign-in provider shared, for pre-filling onboarding. */
  given_name?: string;
  family_name?: string;
};

export type FuelStation = {
  node_id: string;
  brand: string | null;
  name: string | null;
  postcode: string | null;
  city: string | null;
  lat: number;
  lng: number;
  distance_km: number;
  ppl: number;
  updated: string | null;
  is_supermarket: boolean;
};

export type FuelNearby = {
  grade: string;
  grade_label: string;
  anchor: { lat: number; lng: number };
  radius_km: number;
  paid_ppl: number | null;
  count: number;
  cheapest_ppl: number | null;
  median_ppl: number | null;
  savings_ppl: number | null;
  snapshot_fetched_at: string | null;
  stations: FuelStation[];
};

export type BasketItem = {
  name: string;
  qty: number;
  unit_price: number | null;
  line_price: number | null;
  category: string;
};

export type Basket = {
  id: string;
  shop: string | null;
  purchased_at: string | null;
  date_estimated?: boolean;
  currency: string;
  total: number | null;
  item_count: number;
  items: BasketItem[];
  created_at: string | null;
};

export type ItemTrend = {
  key: string;
  name: string;
  latest: number;
  previous: number;
  pct_change: number;
  currency: string;
  store: string | null;
  date: string | null;
};

export type StorePrice = {
  key: string;
  name: string;
  cheapest_store: string;
  cheapest_price: number;
  dearest_store: string;
  dearest_price: number;
  saving: number;
  currency: string;
};

export type BasketInsights = {
  receipt_count: number;
  item_trends: ItemTrend[];
  store_prices: StorePrice[];
  headline: string | null;
};

export type NeedleClosed = {
  period_start: string;
  period_end: string;
  card_delta: number;
  month_end_cash: number;
  lines: { headline: string; movement: string; cash: string; streak?: string };
};

export type NeedleSummary = {
  status: string;
  last_closed: NeedleClosed | null;
  current: { card_delta_so_far: number; cash_now: number; days_to_payday: number; days_into_period: number };
};

export type CardsStoryCard = {
  account_id: string;
  name: string;
  // Clean, disambiguated label for display (G15, backend/app/services/card_names.py):
  // bank prefix, title-cased shouty descriptors, holder-name fallback, last
  // four digits (or an ordinal) when two cards would otherwise share a
  // name. `name` above stays the raw bank descriptor for matching/search;
  // always render `display_name` in the UI, never `name`.
  display_name: string;
  provider: string;
  balance: number;
  delta: number;
  apr: number | null;
  // Outlook fields (G10, 2026-09-09) — sourced from the debt-plan engine
  // (backend/app/services/debt_plan.py) and matched onto this card by
  // account_id. Null/absent when the debt plan has nothing for this card,
  // or degraded entirely (see CardsStory.extra_to_clear below).
  payoff_month: string | null; // "YYYY-MM", the engine's own month label
  promo_end: string | null; // "YYYY-MM", only set while a 0% promo is live
  apr_pct: number | null; // rate in effect this month, from confirmed card_terms
  paying_interest: boolean | null;
  monthly_interest_now: number | null;
  cleared_monthly: boolean | null;
};

export type CardsStory = {
  status: string;
  period: { start: string; end: string; days_elapsed: number };
  movement: { delta: number; new_spend: number; payments: number; moved_between_cards: number; not_counted?: number; not_counted_in?: number };
  per_card: CardsStoryCard[];
  drivers: { category: string; total: number }[];
  pattern_line: string | null;
  trajectory: { period_end: string; delta: number }[];
  // Top level, straight from the debt-plan engine's own extra_to_clear;
  // null when there's nothing carried, the plan is unavailable, or every
  // carried card already clears without extra.
  extra_to_clear: { extra_per_month: number; debt_free_month: string } | null;
};

// ── Card terms (asked, never inferred — open banking has no APR data) ──────
export type CardPromoKind = "purchases" | "balance_transfer" | "both";
export type BtOffer = { ends: string | null; fee_pct: number | null; note: string | null };
export type CardOfferType = "purchase" | "balance_transfer" | "money_transfer" | "cash";
/** Optional G470 facts preserve the original compact promo contract for older cards. */
export type CardPromo = {
  kind: CardPromoKind;
  apr_pct: number;
  until: string;
  id?: string;
  offer_type?: CardOfferType;
  balance?: number;
  revert_apr_pct?: number;
  as_of?: string;
};

export type ExtractedCardOffer = {
  offer_type: CardOfferType;
  apr_pct: number;
  balance: number | null;
  ends: string | null;
  revert_apr_pct: number | null;
  /** Existing promo id suggested by the server, never a claim it has saved. */
  match: string | null;
};
export type ExistingCardOffer = {
  id: string | null;
  offer_type: CardOfferType | null;
  kind: CardPromoKind;
  apr_pct: number;
  balance: number | null;
  ends: string | null;
};
export type CardOfferCandidate = {
  account_id: string;
  name: string | null;
  issuer: string;
  last4: string | null;
  existing: ExistingCardOffer[];
  offer_matches: (string | null)[];
};
export type CardOffersExtraction = {
  status: "ok";
  source: { kind: "pdf" | "image" };
  proposal: {
    issuer: string | null;
    last4: string | null;
    statement_date: string | null;
    purchase_apr_pct: number | null;
    cash_apr_pct: number | null;
    offers: ExtractedCardOffer[];
    ended: Omit<ExtractedCardOffer, "match">[];
    warnings: string[];
  };
  match: {
    status: "matched" | "ambiguous" | "not_found";
    account_id: string | null;
    reason?: "issuer_mismatch" | "several_cards" | "no_digits" | "digits_not_found" | "no_card_matches";
    candidates: CardOfferCandidate[];
    existing: ExistingCardOffer[];
    offer_matches: (string | null)[];
  };
};
export type CardOffersConfirmBody = {
  statement_date?: string | null;
  purchase_apr_pct?: number | null;
  cash_apr_pct?: number | null;
  offers?: {
    id?: string;
    offer_type: CardOfferType;
    apr_pct: number;
    balance?: number | null;
    ends: string;
    revert_apr_pct?: number | null;
  }[];
  remove_ids?: string[];
};

export type CardTerms = {
  apr_pct: number | null;
  cash_apr_pct?: number | null;
  rates_as_of?: string | null;
  promos: CardPromo[];
  min_payment_note: string | null;
  bt_offers: BtOffer[];
  status: "confirmed" | "skipped" | null;
  confirmed_at: string | null;
  product_key: string | null;
  usage: "clear_monthly" | "carry" | null;
  /** Optional statement schedule. Open banking does not provide this. */
  statement_close_day?: number | null;
  /** Exactly one due rule may be present. */
  payment_due_day?: number | null;
  payment_due_days_after_close?: number | null;
  payment_method?: "full" | "minimum" | "fixed" | "manual" | null;
  payment_account_id?: string | null;
  fixed_payment_amount?: number | null;
  /** G413: which of the paying account's payments is this card's bill. */
  payment_match?: CardPaymentMatch | null;
  /** G441: the person's own amount for one statement. Applies only to the close it names. */
  statement_amount_override?: { close_date: string; amount: number } | null;
};

/** G413: "contains" holds text such as a reference tail; "payment" holds the
 * series key of a payment picked from the paying account. */
export type CardPaymentMatch =
  | { kind: "contains"; text: string }
  | CardExactPaymentMatch
  | { kind: "payment"; series_key: string; label?: string };

/** Exact descriptions are prepared by the server. Only a masked label and
 * salted fingerprint come back; unchanged rules retain both opaque fields. */
export type CardExactPaymentMatch = { kind: "exact"; text: string; fingerprint?: string; salt?: string };
export type CardPaymentAccount = { id: string; name: string; provider: string };
export type CardPaymentDebit = {
  id: string; description: string; amount: number; date: string;
  contains_text: string; exact_match: CardExactPaymentMatch | null;
};
export type CardPaymentHistory = {
  status: string; payments: CardPaymentDebit[]; next_offset: number | null;
  from: string; through: string; history_from: string | null; history_complete: boolean;
};
export type CardPaymentMatchPreview = {
  status: string; rule: CardPaymentMatch | null; match_count: number;
  latest: { date: string; amount: number; description: string } | null;
  from: string; through: string; history_from: string | null; history_complete: boolean;
  ambiguous: boolean; reason: string | null;
};

export type CardPayerPayment = { series_key: string; label: string; last_amount: number; last_date: string | null };

/** Evidence supplied by the server's one statement-bill calculation. The
 * client renders it and never derives a payment from card transactions. */
export type CardStatementBill = {
  statement_start: string;
  statement_close: string;
  payment_due: string;
  estimated_bill: number | null;
  payment_amount: number | null;
  payment_remaining: number | null;
  paid_since_close: number;
  spending_since_close: number;
  next_payment_due: string;
  payment_method: "full" | "minimum" | "fixed" | "manual" | null;
  payment_account_id: string | null;
  status: "estimated" | "incomplete_history" | "amount_unknown" | "payment_unverified" | "paid" | "source_unavailable";
  reason: string | null;
  estimated: boolean;
  next_payday: string | null;
  due_before_payday?: boolean | null;
  /** G413: only present when the card has a match rule. "unmatched" means no
   * payment matched it in the last two statements. */
  rule_status?: "matched" | "unmatched" | "unknown";
  /** G441: the amount was typed in by the person, not estimated. */
  user_entered?: boolean;
  /** G444: how the estimate was made, amounts only. Absent when the card has no balance yet. */
  working?: CardStatementWorking | null;
};

/** G444: the components of the closed-statement estimate. */
export type CardStatementWorking = {
  /** What the card owed when its balance was read, positive. */
  balance_owed: number;
  balance_as_of: string | null;
  spent_since_close: number;
  credits_since_close: number;
  pending_excluded: number;
  stale_excluded: number;
  stale_excluded_count: number;
  /** What the card alone says, even when the person has entered an amount over it. */
  card_estimate: number | null;
};

export type CardTermsCard = {
  account_id: string;
  name: string;
  provider: string;
  balance: number;
  currency: string;
  source: string;
  terms: CardTerms | null;
  ask_eligible: boolean;
  statement_bill?: CardStatementBill | null;
  /** A181 bank-reported class ("credit_card", "charge_card"), null when unknown. */
  card_class?: string | null;
};

export type CardTermsList = {
  status: string;
  cards: CardTermsCard[];
  /** Honest-phrasing hook: a representative rate is not the user's own rate. */
  rate_note: string;
};

export type CardTermsLookup = {
  status: string;
  product_key: string | null;
  display_name: string | null;
  representative_apr: number | null;
  stale: boolean;
  candidates: string[];
  lookup_status: string;
  source_url: string | null;
  ambiguous: boolean;
  rate_basis: string;
  rate_note: string;
};

export type CardTermsSaveBody = {
  status: "confirmed" | "skipped";
  apr_pct?: number | null;
  cash_apr_pct?: number | null;
  promos?: CardPromo[];
  min_payment_note?: string | null;
  bt_offers?: BtOffer[];
  product_key?: string | null;
  usage?: "clear_monthly" | "carry" | null;
  statement_close_day?: number | null;
  payment_due_day?: number | null;
  payment_due_days_after_close?: number | null;
  payment_method?: "full" | "minimum" | "fixed" | "manual" | null;
  payment_account_id?: string | null;
  fixed_payment_amount?: number | null;
  payment_match?: CardPaymentMatch | null;
};

export type CardPaymentSaveBody = Pick<CardTermsSaveBody,
  "statement_close_day" | "payment_due_day" | "payment_due_days_after_close" |
  "payment_method" | "payment_account_id" | "fixed_payment_amount" | "payment_match">;
export type CardRatesSaveBody = Pick<CardTermsSaveBody,
  "status" | "apr_pct" | "cash_apr_pct" | "promos" | "min_payment_note" | "bt_offers" | "product_key">;

export interface CycleStoryPeriod {
  start: string;
  end: string;
  closed: boolean;
  days_elapsed: number;
  days_to_payday: number;
}

export interface CycleStoryChapters {
  opening: { income_in: number; count: number };
  cliff: { week1_spend: number; period_spend: number; week1_pct: number; commitments: { payee: string; total: number }[] } | null;
  switch?: { week1_card_pct: number; rest_card_pct: number; switch_day: string | null } | null;
  spending?: {
    total_spend: number;
    income_in: number;
    top_categories: { category: string; total: number }[];
  };
  cards?: {
    present: boolean;
    material: boolean;
    new_spend: number;
    payments: number;
    delta: number;
    share_of_spend: number;
    /** Per-card spend breakdown, sorted new_spend descending, dormant cards
     *  excluded. Optional: older cached stories predate this field. */
    breakdown?: Array<{ account_id: string; name: string; provider: string; new_spend: number; delta: number }>;
  };
  moves: Record<"card_feeding" | "ritual_saving" | "deliberate_saving" | "buffer_draws" | "other_shuffles", { count: number; total: number }>;
  keeping: { set_aside: number; drawn_back: number; external: number; kept: number };
  close: { month_end_cash: number; card_delta: number; streak_weeks: number | null } | null;
  self_facts: { traits: { id: string; title: string; choice: string | null }[]; fired: Record<string, boolean> };
}

export interface CycleStoryNarrative {
  opening: string;
  month: string;
  moves: string;
  keeping: string;
  close: string;
  self: string;
  source: string;
}

export interface CycleStoryTomorrow {
  push_title: string;
  push_body: string;
  brief_headline: string;
  brief_body: string;
}

export interface CycleStory {
  status: "ok" | "no_data";
  early_days?: boolean;
  period?: CycleStoryPeriod;
  chapters?: CycleStoryChapters;
  narrative?: CycleStoryNarrative;
  cards_link?: boolean;
  tomorrow?: CycleStoryTomorrow;
  is_preview?: boolean;
  persona?: string;
  is_demo?: boolean;
}

// ── Debt plan rate-segment shape ───────────────────────────────────────────
// Shared by DebtPlanSummary below; GET /debt-plan/summary is the only
// surviving debt-plan route (the full narrated view and its types were
// retired with the old standalone debt-plan page).
export type DebtPlanRateSegment = {
  from: string;               // "YYYY-MM"
  until: string | null;       // "YYYY-MM" or null
  apr_pct: number | null;
  source: "promo" | "standard" | "unknown";
  kind: string | null;
};

// "What-if" overrides for the Spend page's debt_burndown widget — local
// experimentation on top of the real stored balances/APRs, persisted like
// any other widget preference (never written back to card_terms/accounts).
// `monthly: null` and an empty `aprs` map means "use the real figures".
export type DebtBurndownOverrides = {
  monthly: number | null;
  aprs: Record<string, number>;
};

// Per-card debt summary (GET /debt-plan/summary) — totals buckets + per-card
// balance/rate schedule/demonstrated monthly payment, all pulled from the
// same 90s-cached deterministic plan the Planning "Card plan" entry card
// already reads (no extra cashflow fetch or LLM narration call).
// index 0 of a card's rate_schedule is always "the segment covering now".
export type DebtPlanSummary = {
  totals: {
    buckets: { carried_total: number; float_total: number };
    // Σ demonstrated monthly paydown across cards carrying a balance. null
    // when no carried card has enough history for a movement figure —
    // distinct from a genuine £0.
    monthly_payment: number | null;
  };
  cards: {
    account_id: string;
    name: string;
    debt: number;
    currency: string;
    classification: "cleared_monthly" | "carried_zero" | "carried_interest" | "unclear" | null;
    monthly: number | null;
    rate_schedule: DebtPlanRateSegment[];
  }[];
  // Total card balance projected forward month by month at the demonstrated
  // paydown pace (same _amortise walk that produces Penny's payoff months
  // — a chart built off this can never drift from Penny's own answers).
  // Optional/additive: absent when the frontend is deployed ahead of the
  // backend field, in which case SpendTrends' debt_burndown widget treats
  // it exactly like an older payload (quiet empty state, never a crash).
  // month is "YYYY-MM"; the array is anchored with the current month at
  // today's total and can run up to HORIZON_MONTHS long when any card never
  // clears at the current pace, see debt_plan.py.
  projection?: { month: string; total: number }[];
};

// Whether a given native (Capacitor) device token is actually registered
// with the backend, not just whether the OS granted permission.
export type NativePushStatus = {
  registered: boolean;
  platform: "android" | "ios" | null;
};

// Per-transport delivery tally in a TestPushResult's `result`. `webpush`
// genuinely has no `configured` key (there's no separate "is web push set
// up" concept the way there is a VAPID/FCM/APNs credential check), so it
// deliberately omits the field rather than padding it in.
export type PushDeliveryStats = { attempted: number; delivered: number; failed: number; pruned: number };
export type PushDeliveryStatsWithConfig = PushDeliveryStats & { configured: boolean };

// Response for a one-off test push fanned out to every device registered
// for this user. `detail` is only populated on the ok:false path (no
// devices registered). `result` is the optional per-transport breakdown;
// nothing reads it today, it's here so the type matches what the backend
// actually returns.
export type TestPushResult = {
  ok: boolean;
  sent: boolean;
  devices: { apns: number; fcm: number; webpush: number };
  detail?: string;
  result?: {
    apns: PushDeliveryStatsWithConfig;
    fcm: PushDeliveryStatsWithConfig;
    webpush: PushDeliveryStats;
  };
};

// A single external identity linked to this account (Phase 1: Apple only).
// `relay` is true when the email is an Apple "Hide My Email" private relay
// address rather than the user's real one — surfaced so Settings can say so.
// `auto` is true when this identity created its own account via OPEN_SIGNUP
// (an Apple relay sign-in with no prior account to link from) rather than
// being explicitly linked from an existing account.
export type LinkedIdentity = {
  provider: "apple";
  relay: boolean;
  auto: boolean;
  email_masked: string;
  linked_at: string | null;
};

export type IdentitiesResponse = {
  primary_email: string;
  linked: LinkedIdentity[];
};

// One leg (credit or debit) of a suggested cross-account transfer pair —
// mirrors backend/app/routers/analytics.py's `_pair_leg` field-for-field.
// `category` is the effective category (custom_category always wins, though
// a suggested pair never has one — manual choices exclude a leg entirely).
export type TransferPairLeg = {
  id: string;
  account_id: string;
  date: string;
  amount: number;
  currency?: string;
  description: string | null;
  merchant_name: string | null;
  category: string | null;
};

// A candidate cross-account transfer pair the sync-time byte-identical
// matcher missed — see GET /transactions/transfer-pair-suggestions.
// `pair_key` is the two transaction _ids sorted and joined ("id1:id2"),
// stable across requests, used both to dismiss (permanent, per-instance)
// and to key React lists.
export type TransferPairSuggestion = {
  pair_key: string;
  date_diff_days: number;
  credit: TransferPairLeg;
  debit: TransferPairLeg;
  // G442: a recurring series is one question. `pair_key`/`credit`/`debit` are the
  // newest pair; `series.pairs` lists every pair one answer covers. Absent on a
  // payload cached before the backend sent it.
  series?: { key: string; count: number; first_date: string; pairs: { pair_key: string; credit_id: string; debit_id: string }[] };
  // G442: the model's one-line reason when it could not tell (verdict unclear).
  ai_reason?: string;
};

// G442: a recurring transfer series Sorted filed by itself from a model verdict
// (GET /transactions/ai-filed-transfers), listed under "Filed automatically" so
// the user can undo it.
export type AiFiledTransfer = {
  series_key: string;
  count: number;
  amount: number;
  currency: string | null;
  credit_account_id: string;
  debit_account_id: string;
  first_date: string | null;
  last_date: string | null;
  reason: string | null;
  pairs: { credit_id: string; debit_id: string }[];
};

// GET /dismissed-series — mirrors backend/app/routers/analytics.py field
// for field. Two genuinely distinct provenances:
//
//   "user"   rows come from `dismissed_recurring` in preferences — a bare
//            list of series-key strings, no dismissal timestamp stored.
//            `dismissed_at` reflects that: it's nullable rather than
//            invented.
//
//   "engine" rows come from `engine_vetoed_recurring` — the recurring
//            judge's own vetoes, which DO store a reason, a confidence
//            score and a real `vetoed_at`, so those are allowed to be
//            non-null in practice, but the type still admits null because
//            an old/partial record shouldn't crash the page.
//
// Both provenances share the same enrichment fields, and all of them are
// nullable: a series the backend can't enrich still comes back with its
// raw `key` so the row has something honest to show (fall back to `key`
// as the display name, omit any detail line whose field is null).
export type DismissedUserRow = {
  key: string;
  display_name: string | null;
  bank: string | null;
  typical_amount: number | null;
  cadence_label: string | null;
  last_seen: string | null;
  dismissed_at: string | null;
};

export type DismissedEngineRow = {
  key: string;
  display_name: string | null;
  bank: string | null;
  typical_amount: number | null;
  cadence_label: string | null;
  last_seen: string | null;
  reason: string | null;
  confidence: number | null;
  vetoed_at: string | null;
};

export type DismissedSeriesResponse = {
  user: DismissedUserRow[];
  engine: DismissedEngineRow[];
};

export type MiscategorisedCount = { count: number; ids: string[]; pair_count?: number; review_total?: number };

export type SyncStatus = {
  state: "idle" | "syncing" | "stalled" | "failed";
  /** True until a connection's first pull and mandatory calculations finish. */
  first_sync?: boolean;
  /** Includes settled connections, which are absent from the progress rows. */
  has_connections?: boolean;
  /** A182: present (true) only when the bank reconfirmation prompt is switched on. */
  reconfirm_prompt_enabled?: boolean;
  connections: {
    provider: "finexer" | "truelayer";
    connection_id?: string | null;
    bank?: string | null;
    started_at?: string | null;
    error?: string | null;
    /** G214: this connection's own phase (server-evaluated, never a client clock). */
    state?: "syncing" | "stalled" | "failed";
    /** G214: "new-bank" never synced; "background" is a re-sync of a bank that has data. */
    kind?: "new-bank" | "background";
    phase?: "fetching" | "computing";
    /** G214: when this connection last synced (background rows only). */
    last_synced?: string | null;
  }[];
};

// A108: `native=1` tells the backend the consent will open in the in-app
// browser, so the callback renders the hand-off page that returns by deep link.
function linkQuery(provider?: string, native?: boolean): string {
  const q: string[] = [];
  if (provider) q.push(`provider=${encodeURIComponent(provider)}`);
  if (native) q.push("native=1");
  return q.length ? `?${q.join("&")}` : "";
}

export const api = {
  appVersionStatus,
  health: () => get<{ status: string; truelayer_configured: boolean }>("/health"),
  getPolicyNotice: async (): Promise<{ notice: PolicyNotice | null }> => {
    const bound = boundedSignal(25_000);
    try {
      return await toJson<{ notice: PolicyNotice | null }>(await fetch(`${API_BASE}/policy-notice`, {
        headers: authHeaders(), cache: "no-store", signal: bound.signal,
      }));
    } finally { bound.dispose(); }
  },
  acknowledgePolicyNotice: async (id: string): Promise<{ acknowledged: boolean }> => {
    const bound = boundedSignal(15_000);
    try {
      return await toJson<{ acknowledged: boolean }>(await fetch(`${API_BASE}/policy-notice/${encodeURIComponent(id)}/acknowledge`, {
        method: "POST", headers: authHeaders(), signal: bound.signal,
      }));
    } finally { bound.dispose(); }
  },
  getProfile: () => get<UserProfile>("/profile"),
  updateProfile: async (full_name: string, complete = true): Promise<UserProfile> => {
    const body: Record<string, unknown> = { full_name, complete };
    const res = await fetch(`${API_BASE}/profile`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(body),
    });
    reportIfUnauthorized(res);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Failed to save");
    return data as UserProfile;
  },
  fuelNearby: (opts: { grade: string; paid?: number; lat?: number; lng?: number; radiusKm?: number }) => {
    const p = new URLSearchParams({ grade: opts.grade });
    if (opts.paid !== undefined) p.set("paid", String(opts.paid));
    if (opts.lat !== undefined) p.set("lat", String(opts.lat));
    if (opts.lng !== undefined) p.set("lng", String(opts.lng));
    if (opts.radiusKm !== undefined) p.set("radius_km", String(opts.radiusKm));
    return get<FuelNearby>(`/fuel/nearby?${p.toString()}`);
  },
  scanReceipt: async (image: string): Promise<Basket> => {
    const res = await fetch(`${API_BASE}/baskets/scan-receipt`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ image }),
    });
    reportIfUnauthorized(res);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || "Couldn't scan that receipt");
    return data as Basket;
  },
  listBaskets: () => get<Basket[]>("/baskets"),
  basketInsights: () => get<BasketInsights>("/baskets/insights"),
  getBasket: (id: string) => get<Basket>(`/baskets/${encodeURIComponent(id)}`),
  deleteBasket: (id: string) =>
    fetch(`${API_BASE}/baskets/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ ok: boolean }>(r)),
  accounts: () => get<Account[]>("/accounts"),
  // A113: per-connection bank consent (provider, status, expiry, account
  // count) — GET /accounts never carried this, so the Accounts surface
  // couldn't show when a consent ends until this was wired up. See
  // backend/app/routers/accounts.py:list_connections.
  connections: () => get<Connection[]>("/connections"),
  syncAccounts: () => post<{ message: string; total_accounts: number; paused?: boolean }>("/accounts/sync"),
  /** A179: refresh one connected bank account from its bank. Always 200; a
   *  refused or slow refresh is described in the body, never a raw 429. */
  refreshAccount: (id: string) =>
    post<AccountRefreshResult>(`/accounts/${encodeURIComponent(id)}/refresh`, {}),
  /** G210: first-sync state for Home (idle / syncing / stalled / failed). */
  getSyncStatus: () => get<SyncStatus>("/sync/status"),
  transactions: (accountId: string, opts?: {
    page?: number; pageSize?: number; q?: string; category?: string; days?: number;
    txnType?: "debit" | "credit";
    activityOrder?: boolean;
    pendingPage?: number;
  }) => {
    const p = new URLSearchParams();
    if (opts?.page) p.set("page", String(opts.page));
    if (opts?.pageSize) p.set("page_size", String(opts.pageSize));
    if (opts?.q) p.set("q", opts.q);
    if (opts?.category) p.set("category", opts.category);
    if (opts?.days) p.set("days", String(opts.days));
    if (opts?.txnType) p.set("txn_type", opts.txnType);
    if (opts?.pendingPage) p.set("pending_page", String(opts.pendingPage));
    if (opts?.activityOrder) p.set("activity_order", "true");
    const qs = p.toString();
    return get<PagedTransactions>(`/accounts/${accountId}/transactions${qs ? `?${qs}` : ""}`);
  },
  accountCategories: (accountId: string, txnType?: "debit" | "credit") =>
    get<AccountCategorySummary[]>(`/accounts/${accountId}/categories${txnType ? `?txn_type=${txnType}` : ""}`),
  kpis: () => get<KPIs>("/kpis"),
  safeToSpend: (opts?: { series?: boolean }) => get<SafeToSpend>(`/safe-to-spend${opts?.series ? "?include=series" : ""}`),
  paceDetail: (offset = 0) => get<PaceDetail>(`/pace/detail?offset=${offset}`),
  categorySignals: (offset = 0) => get<CategorySignals>(`/spend/category-signals?offset=${offset}`),
  spendVerdict: (offset = 0) => get<SpendVerdict>(`/spend/verdict?offset=${offset}`),
  recordOverspendingOneOff: (periodEnd: string) =>
    post<OverspendingOneOffResponse>("/spend/overspend/one-off", { period_end: periodEnd }),
  deleteOverspendingOneOff: (periodEnd: string) =>
    del<OverspendingOneOffResponse>(`/spend/overspend/one-off?period_end=${encodeURIComponent(periodEnd)}`),
  claimOverspendingHeadsUp: (periodEnd: string) =>
    post<OverspendingHeadsUpResponse>("/spend/overspend/heads-up", { period_end: periodEnd }),
  dismissUnresolvedAsk: (txnId: string) =>
    post<{ ok: boolean }>("/spend/verdict/dismiss-unresolved", { txn_id: txnId }),
  cashflow: () => get<CashflowData>("/cashflow"),
  getMirror: (refresh = false) =>
    get<MirrorPortrait>(`/mirror${refresh ? "?refresh=1" : ""}`),
  // F2: OAuth 2.1 authorisation server. getOAuthRequest/decideOAuthRequest
  // back the /oauth/consent page; listOAuthConnections/revokeOAuthConnection
  // back F4's "Connected assistants" settings card.
  getOAuthRequest: (reqId: string) => get<OAuthRequestDetails>(`/oauth/request/${encodeURIComponent(reqId)}`),
  decideOAuthRequest: (reqId: string, approve: boolean, grantedScopes?: string[]) =>
    post<{ redirect: string }>("/oauth/decision", buildDecisionBody(reqId, approve, grantedScopes)),
  listOAuthConnections: () => get<OAuthConnectionsResponse>("/oauth/connections"),
  revokeOAuthConnection: (clientId: string) =>
    fetch(`${API_BASE}/oauth/connections/${encodeURIComponent(clientId)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ ok: boolean; revoked: number }>(r)),
  // F3/F4: the caller's own `/mcp` calls, most recent first.
  //
  // F14: `opts.cursor`/`opts.client` back the full, paginated audit log
  // page (app/mcp-activity/McpActivityPage.tsx), which always passes
  // `month: "all"` to drop the year_month filter server-side so it can
  // browse the caller's whole TTL-bounded history instead of one month at
  // a time; `year_month` in the response is then `null`. `next_cursor`/
  // `clients` are always present in the response (see
  // backend/app/routers/mcp.py get_mcp_audit). F15: the "Connected
  // assistants" Settings card used to be this helper's other caller (its
  // own unpaginated first-page fetch behind a "View activity" expander) —
  // that inline list is gone, so /mcp-activity is now the only caller.
  getMcpAudit: (month?: string, limit = 10, opts?: { cursor?: string; client?: string }) => {
    const params = new URLSearchParams();
    if (month) params.set("month", month);
    params.set("limit", String(limit));
    if (opts?.cursor) params.set("cursor", opts.cursor);
    if (opts?.client) params.set("client", opts.client);
    return get<{
      year_month: string | null;
      calls: McpAuditCall[];
      next_cursor: string | null;
      clients: string[];
    }>(`/mcp/audit?${params.toString()}`);
  },
  setMirrorChoice: (trait_id: string, choice: "keep" | "change") =>
    post<{ ok: boolean; trait_id: string; choice: string }>("/mirror/choice", { trait_id, choice }),
  transportSummary: () => get<TransportSummary>("/transport/summary"),
  oldestTransaction: () => get<{ date: string | null }>("/transactions/oldest"),
  goalsSummary: () => get<{ goals: GoalSummary[] }>("/goals/summary"),
  // 365 is a deliberate default, not a leftover — see lib/useAllTransactions.ts's
  // module-cache comment for the window audit behind it (SpendTrends'
  // PeriodCompareWidget only ever needs ~6 pay periods back, but the
  // AccountsPage rule-builder's match-preview pool wants as much real
  // history as it can get).
  allTransactions: (days = 365) => get<Transaction[]>(`/transactions?days=${days}`),
  dismissRecurring: (key: string) => post<{ ok: boolean } & ForecastMutationReceipt>("/cashflow/dismiss-recurring", { key }),
  paymentCheckNotThisOne: (billKey: string) => post<{ ok: boolean }>("/cashflow/payment-check/not-this-one", { bill_key: billKey }),
  paymentCheckAnswer: (billKey: string, answer: "yes" | "no") => post<{ ok: boolean; stale?: boolean; message?: string }>("/cashflow/payment-check/answer", { bill_key: billKey, answer }),
  skipUpcomingOccurrence: (key: string, date: string) => post<{ ok: boolean } & ForecastMutationReceipt>("/cashflow/skip-occurrence", { key, date }),
  restoreRecurring: (key: string) => post<{ ok: boolean } & ForecastMutationReceipt>("/cashflow/restore-recurring", { key }),
  // "Set aside" (/planning/dismissed): the two provenances behind a
  // dismissed/vetoed recurring series never fully overlap in what they
  // store (see DismissedUserRow/DismissedEngineRow below), so the backend
  // hands back two separate arrays rather than one normalised shape.
  // Enrichment fields (display_name, bank, typical_amount, cadence_label,
  // last_seen) are nullable: a series the backend can't enrich still comes
  // back with its raw key so the row has something honest to show.
  dismissedSeries: () => get<DismissedSeriesResponse>("/dismissed-series"),
  // Quiet "Delete" affordance, both provenances: hides the row from this
  // list without touching the underlying exclusion (it was already out of
  // projections). hidden:false is the undo.
  hideDismissedSeries: (key: string, provenance: "user" | "engine", hidden: boolean) =>
    post<{ ok: boolean }>("/dismissed-series/hide", { key, provenance, hidden }),
  // Engine-row "Bring back": a user override of the recurring judge's own
  // veto, the series returns to projections. No corresponding "un-override"
  // endpoint exists, so this action's toast does not offer undo.
  overrideDismissedSeries: (key: string) => post<{ ok: boolean }>("/dismissed-series/override", { key }),
  editUpcoming: (params: { key: string; date: string; new_date?: string | null; new_amount?: number | null; scope: "one" | "future" }) =>
    post<{ ok: boolean } & ForecastMutationReceipt>("/cashflow/edit-upcoming", params),
  clearUpcomingOverride: (params: { key: string; date: string }) =>
    post<{ ok: boolean } & ForecastMutationReceipt>("/cashflow/clear-override", params),
  previewUpcomingRule: (params: { key: string; text: string; anchor_date: string }) =>
    post<{ ok: boolean; schedule?: Record<string, unknown>; label?: string; next_dates?: string[]; error?: string }>("/cashflow/preview-rule", params),
  applyUpcomingRule: (params: { key: string; schedule: Record<string, unknown> }) =>
    post<{ ok: boolean; label?: string } & ForecastMutationReceipt>("/cashflow/apply-rule", params),
  clearUpcomingRule: (params: { key: string }) =>
    post<{ ok: boolean } & ForecastMutationReceipt>("/cashflow/clear-rule", params),
  deleteUserAccount: async (): Promise<{ deleted: boolean }> => {
    const res = await fetch(`${API_BASE}/account`, {
      method: "DELETE",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ confirm: "DELETE" }),
    });
    reportIfUnauthorized(res);
    if (!res.ok) throw new Error("Delete failed");
    return res.json();
  },
  insights: () => get<Insight[]>("/insights"),
  // A67: the legacy (UAT-only) provider's two endpoints. Named and pathed
  // off LEGACY_BANK_ID rather than spelled out, because an object property
  // is never tree-shaken — `truelayerProviders:` and `/auth/truelayer/link`
  // shipped in the production bundle verbatim before this change, whether
  // or not anything called them. With LEGACY_BANK_ID inlined as "" in a
  // production build there is no such path to ship. Both refuse outright
  // when the provider is absent, so a caller that forgets to check
  // LEGACY_BANK_AVAILABLE fails closed instead of requesting "/auth//link".
  legacyBankProviders: () => LEGACY_BANK_AVAILABLE
    ? get<{ id: string; name: string; logo: string }[]>(`/auth/${LEGACY_BANK_ID}/providers`)
    : Promise.reject(new Error("This bank connection method is not available.")),
  legacyBankConnectLink: (provider?: string, native?: boolean) => LEGACY_BANK_AVAILABLE
    ? get<{ auth_url: string }>(`/auth/${LEGACY_BANK_ID}/link${linkQuery(provider, native)}`)
    : Promise.reject(new Error("This bank connection method is not available.")),
  finexerProviders: () => get<{ id: string; name: string; logo: string; bg_colors?: string[]; health_status?: string; supported_kinds: string[]; coverage_captured_on: string | null }[]>("/auth/finexer/providers"),
  /** A182: confirm in the app that Sorted may keep reading this bank's data (90-day
   *  reconfirmation). No bank login; never extends the consent's end date. */
  finexerReconfirm: (consentId: string) =>
    post<{ ok: boolean; renewed_at: string; next_reconfirm_by: string | null }>(
      `/auth/finexer/consents/${encodeURIComponent(consentId)}/reconfirm`,
    ),
  finexerConnectLink: (provider?: string, native?: boolean) => get<{ auth_url: string; connection_id: string }>(`/auth/finexer/link${linkQuery(provider, native)}`),
  // A193: how the user's most recent consent (last 30 minutes) ended, server-side.
  finexerPending: () => get<{ connection_id: string | null; status: string | null; provider: string | null }>("/auth/finexer/pending"),
  mockData: () => get<unknown>("/test/mock-data"),
  validateSession: () =>
    fetch(`${API_BASE}/auth/session/validate`, {
      method: "POST",
      headers: authHeaders(),
    }).then((r) => r.ok),
  // A118: server-side session revocation on explicit logout (the token
  // otherwise survives on disk after clearToken() and keeps authenticating
  // for its full 7-day expiry). Called from AuthProvider.logout() BEFORE
  // clearToken(), since authHeaders() reads the token at call time.
  // ~4s abort so a hung connection can never leave the user stuck on Sign
  // out; the caller treats any rejection (including the abort) as
  // best-effort and still clears locally.
  logout: async () => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 4000);
    try {
      return await fetch(`${API_BASE}/auth/logout`, {
        method: "POST",
        headers: authHeaders(),
        signal: controller.signal,
      }).then((r) => toJson<{ ok: boolean }>(r));
    } finally {
      clearTimeout(timer);
    }
  },
  patchTransaction: (id: string, data: { category: string; additional_ids?: string[]; defer_recompute?: boolean }) =>
    fetch(`${API_BASE}/transactions/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(data),
    }).then((r) => toJson<PatchTransactionResult>(r)),
  similarTransactions: (id: string, scope: "all" | "future") =>
    get<Transaction[]>(`/transactions/${id}/similar?scope=${scope}`),
  // Global, paginated, searchable transaction list spanning every connected
  // source — backs the /transactions hub (Task 2). Read-only, no writes.
  // `from`/`to` (ISO dates) scope to a pay period as a removable chip on the
  // hub — mirrors backend/app/routers/transactions.py's `from`/`to` query
  // params field-for-field. Both optional; omitted means all history.
  transactionsSearch: (params: { q?: string; page?: number; page_size?: number; category?: string; categories?: string[]; transaction_id?: string[]; filed_series?: string; merchants?: string; days?: number; from?: string; to?: string; txn_type?: "debit" | "credit"; activity_order?: boolean; pending_page?: number } = {}) => {
    const p = new URLSearchParams();
    if (params.q) p.set("q", params.q);
    if (params.page) p.set("page", String(params.page));
    if (params.page_size) p.set("page_size", String(params.page_size));
    // `categories` is the repeated-query-param form (one `categories=` per
    // name, no delimiter) — a custom category name can legally contain a
    // comma, so this is the only unambiguous way to send several names at
    // once (e.g. a "money you moved" row spanning Savings/Transfer/custom
    // pots). Wins server-side over `category` when present and non-empty.
    if (params.categories && params.categories.length > 0) {
      for (const c of params.categories) p.append("categories", c);
    } else if (params.category) {
      p.set("category", params.category);
    }
    // Historical evidence uses exact, opaque transaction IDs. Keep these as
    // repeated parameters rather than joining them, so legacy IDs remain
    // lossless and the server can fail closed on malformed source scopes.
    if (params.transaction_id && params.transaction_id.length > 0) {
      for (const id of params.transaction_id) p.append("transaction_id", id);
    }
    // An opaque filed-series key is resolved by the server against the
    // authenticated user's saved transfer evidence. It is deliberately one
    // scalar, never reconstructed from labels, accounts or merchant text.
    if (params.filed_series !== undefined) p.set("filed_series", params.filed_series);
    if (params.merchants) p.set("merchants", params.merchants);
    if (params.days) p.set("days", String(params.days));
    if (params.from) p.set("from", params.from);
    if (params.to) p.set("to", params.to);
    if (params.txn_type) p.set("txn_type", params.txn_type);
    if (params.pending_page) p.set("pending_page", String(params.pending_page));
    if (params.activity_order) p.set("activity_order", "true");
    const qs = p.toString();
    return get<PagedTransactions>(`/transactions/search${qs ? `?${qs}` : ""}`);
  },
  correctionScope: (id: string) =>
    get<CorrectionScopeCounts>(`/transactions/${encodeURIComponent(id)}/correction-scope`),
  applyCorrection: (id: string, body: CorrectionRequest) =>
    post<CorrectionResult>(`/transactions/${encodeURIComponent(id)}/correction-scope`, body),
  undoCorrection: (id: string, operationId: string, deferRecompute: boolean) =>
    post<CorrectionUndoResult>(`/transactions/${encodeURIComponent(id)}/correction-scope/undo`, {
      operation_id: operationId, defer_recompute: deferRecompute,
    }),
  refreshCorrection: (id: string, operationId: string) =>
    post<{ refresh_pending: boolean }>(`/transactions/${encodeURIComponent(id)}/correction-scope/refresh`, { operation_id: operationId }),
  // Legacy movement resolution remains available to existing callers.
  resolveMovement: (id: string, body: {
    defer_recompute?: boolean;
    resolution: "mine-here" | "mine-goal" | "mine-offline" | "mine-savings" | "mine-investment" | "mine-card" | "someone-else" | "spending";
    goal_id?: string;
    offline_pot_name?: string;
    destination_name?: string;
    note?: string;
    category?: string;
  }) =>
    fetch(`${API_BASE}/transactions/${encodeURIComponent(id)}/resolve-movement`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(body),
    }).then((r) => toJson<ResolveMovementResult>(r)),
  syncAll: () => post<{ message: string }>("/accounts/sync", {}),
  autoCategorise: () => post<{ message: string }>("/transactions/auto-categorise", {}),
  /** `context` (added 2026-08-25) is LLM grounding ONLY — e.g. "Planning
   * screen: £165 free · 4 days left" — passed as its own field, NEVER
   * concatenated into `question`. The backend's deterministic gates
   * (`_extract_amount`, the spend/planning/debt domain router's tier-1
   * checks, `_is_out_of_scope`, `_is_tax_question`) all read `question`
   * verbatim; folding a context string like a bare "£165" into it makes an
   * amount-free question look amount-bearing and silently breaks routing.
   * See PennyConversation.tsx's `send()` for the one call site that uses
   * this, and its header comment for the incident this fixes.
   *
   * `screen` (added 2026-08-26) is a DIFFERENT kind of context from
   * `context` above: cheap structured data (one of PennyAskContext's enum
   * values, e.g. "planning"/"spend") sent on EVERY request while the sheet
   * is open, because any question mid-conversation can reference "this
   * page" and the backend needs to know what that page is each time, not
   * just at the start.
   *
   * `view` (B39, 2026-09-14) is the structured sibling of `screen`: what
   * that screen is actually RENDERING right now (headline figures with
   * their on-screen labels, the verdict word/sentence, period/card
   * identity), not just its name. Also sent on every request, same cadence
   * as `screen` (never one-shot). See PennyConversation.tsx's
   * `ask()`/`send()` for the call site, and
   * components/PennySheetProvider.tsx's own `PennyScreenView` doc comment
   * (`setPennyScreenView`) for the full rationale on what's included and
   * deliberately left out, and for where a screen publishes one. */
  // A hand-rolled fetch, not the plain `post<T>` helper: a 402 here carries
  // a STRUCTURED `detail` object (`{code, used, limit, resets_on, tier}`),
  // not the human string every other `detail` on this file is. `post<T>`'s
  // generic `throw new Error(`${status} ${statusText}`)` would lose that
  // shape entirely, and PennyConversation.tsx's resting-composer flow needs
  // it (see PennyLimitError above) to know the limit/reset date without a
  // second round-trip to /subscription.
  canI: async (
    question: string,
    history?: Array<{ role: "user" | "assistant"; content: string }>,
    context?: string,
    screen?: string,
    view?: PennyScreenView,
    conversationId?: string
  ): Promise<CanIResponse> => {
    const res = await fetch(`${API_BASE}/can-i`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ question, history, context, screen, view, ...(conversationId ? { conversation_id: conversationId } : {}) }),
    });
    reportIfUnauthorized(res);
    if (res.status === 402) {
      let detail: unknown = null;
      try {
        detail = (await res.json())?.detail;
      } catch {
        /* body wasn't JSON — fall through to the generic error below */
      }
      if (detail && typeof detail === "object" && (detail as { code?: string }).code === "PENNY_LIMIT_REACHED") {
        throw new PennyLimitError(detail as { used: number; limit: number; resets_on: string; tier: string });
      }
      throw new Error("402 Payment Required");
    }
    if (res.status === 409) {
      let detail: unknown = null;
      try { detail = (await res.json())?.detail; } catch { /* not JSON */ }
      if (detail && typeof detail === "object" && (detail as { code?: string }).code === "PENNY_CONVERSATION_FULL") {
        throw new PennyConversationFullError();
      }
    }
    if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
    return res.json();
  },
  // G248: Penny chat history. canI turns a 409 PENNY_CONVERSATION_FULL into
  // PennyConversationFullError; appendPennyTurns reports at_cap in its body.
  listPennyConversations: () => get<{ conversations: PennyConversationSummary[]; max_conversations: number; max_turns: number }>("/penny/conversations"),
  getPennyConversation: (id: string) => get<PennyConversation>(`/penny/conversations/${encodeURIComponent(id)}`),
  createPennyConversation: () => post<PennyConversation>("/penny/conversations", {}),
  appendPennyTurns: (id: string, turns: Array<{ role: "user" | "assistant"; text: string; proposal_id?: string }>) =>
    post<{ turn_count: number; at_cap: boolean }>(`/penny/conversations/${encodeURIComponent(id)}/turns`, { turns }),
  deletePennyConversation: (id: string) => del<{ deleted: boolean }>(`/penny/conversations/${encodeURIComponent(id)}`),
  // POST /penny/chip — cheap, engine-answered chip questions (see
  // lib/pennyScreenConfig.tsx's `chipId` and CanISuggestionChip's `chip_id`
  // above). Never counts against the Penny message allowance. Returns
  // `null` on a 404 (unknown chip id — an older/rolling backend, or a chip
  // id this frontend build knows about that the deployed API doesn't yet)
  // so every call site can fall back to an ordinary api.canI() round-trip
  // the same way a `kind: "llm"` response asks them to. See
  // PennyConversation.tsx's `sendChip`.
  pennyChip: async (
    chip_id: string,
    params?: Record<string, unknown>,
    screen?: string
  ): Promise<PennyChipResponse | null> => {
    const res = await fetch(`${API_BASE}/penny/chip`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ chip_id, params, screen }),
    });
    reportIfUnauthorized(res);
    if (res.status === 404) return null;
    if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
    return res.json();
  },
  // May 404 until the backend ships it — every caller wraps this in .catch()
  // and treats a failure as "no suggestions yet" (empty chips, no context line).
  canISuggestions: () => get<CanISuggestions>("/can-i/suggestions"),
  // Agent mode v1 — Confirm/Cancel on a ProposalConfirmCard. Both routed
  // through `toJson` (not the plain `post` helper) so an expired/cancelled/
  // already-actioned proposal rejects with the backend's own human `detail`
  // string rather than a bare "409 Conflict" — PennyConversation.tsx renders
  // that string verbatim rather than inventing its own error copy.
  // Idempotent server-side per the contract; PennyConversation.tsx also
  // guards double-taps client-side (a proposal card disables itself the
  // instant Confirm is pressed, before this call even starts).
  executePennyProposal: (proposalId: string) =>
    fetch(`${API_BASE}/penny/proposals/${encodeURIComponent(proposalId)}/execute`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
    }).then((r) => toJson<{ ok: boolean; result?: unknown; kind?: string }>(r)),
  cancelPennyProposal: (proposalId: string) =>
    fetch(`${API_BASE}/penny/proposals/${encodeURIComponent(proposalId)}/cancel`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
    }).then((r) => toJson<{ ok: boolean }>(r)),
  // Agent mode v1's one-time consent moment (ConsentCard). Records consent;
  // preferences then carry a `penny_agent_consent` timestamp (see
  // getPreferences below).
  grantPennyAgentConsent: () => post<{ penny_agent_consent: string }>("/penny/agent-consent", {}),
  // B13: Settings' "Turn off" control (and Penny's own "stop setting things
  // up" chat phrase, handled server-side) both land here. Clears
  // `penny_agent_consent` back to falsy AND cancels every one of the user's
  // still-unconfirmed proposals in the same call — see
  // backend/app/services/penny_tools.py's revoke_agent_consent for why the
  // two happen together. Callers should follow a successful call with
  // PreferencesContext's refreshPreferences() so `rawPrefs.penny_agent_consent`
  // (read by SettingsPage.tsx) reflects the off state immediately.
  revokePennyAgentConsent: () =>
    fetch(`${API_BASE}/penny/agent-consent`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ penny_agent_consent: null; proposals_cancelled: number }>(r)),
  previewGoalSchedule: (schedule: GoalSchedule) =>
    post<GoalSchedulePreview>("/commitments/schedule-preview", { schedule }),
  reviseScheduledGoalProposal: (id: string, body: { schedule: GoalSchedule; source_account_id: string }) =>
    post<PennyProposal>(`/penny/proposals/${encodeURIComponent(id)}/scheduled-goal-revision`, body),
  listCommitments: () => get<{ items: Commitment[] }>("/commitments"),
  /** G475: what is already known about how one card is repaid; read-only. */
  cardPlanPrefill: (cardAccountId: string) =>
    get<CardPlanPrefill>(`/commitments/card-plan-prefill?card_account_id=${encodeURIComponent(cardAccountId)}`),
  /** G476: search the card's and its paying account's own transactions by text or amount; read-only. */
  cardPlanSearch: (cardAccountId: string, sourceAccountId: string, q: string, skip = 0) =>
    get<CardPlanSearch>(`/commitments/card-plan-search?card_account_id=${encodeURIComponent(cardAccountId)}&source_account_id=${encodeURIComponent(sourceAccountId)}&q=${encodeURIComponent(q)}&skip=${skip}`),
  /** G475: one repayment plan per card, paid from one account. */
  createCardPlan: (body: {
    card_account_id: string;
    source_account_id: string;
    name?: string;
    amount_per_period?: number;
    start_date?: string;
    schedule?: GoalSchedule;
    fill_rule?: PlanFillRule | null;
  }) => post<Commitment>("/commitments", body),
  getCommitment: (id: string) => get<Commitment>(`/commitments/${encodeURIComponent(id)}`),
  previewGoalContribution: (id: string, contributionPence: number) =>
    get<GoalContributionPreview>(`/commitments/${encodeURIComponent(id)}/contribution-preview?contribution_pence=${contributionPence}`),
  setGoalContribution: (id: string, body: { contribution_pence: number; period_end: string; preview_token: string }) =>
    fetch(`${API_BASE}/commitments/${encodeURIComponent(id)}/contribution`, {
      method: "PUT", headers: { "Content-Type": "application/json", ...authHeaders() }, body: JSON.stringify(body),
    }).then(r => toJson<Commitment>(r)),
  /** G228: the engine's figures for easing a plan to `contribution` pounds this period. Nothing is saved. */
  previewPlanEase: (id: string, contribution: number) =>
    get<PlanEasePreview>(`/commitments/${encodeURIComponent(id)}/ease-preview?contribution_pence=${Math.round(contribution * 100)}`),
  /** G228: ease a plan for the current pay period only. There is no undo; editing the plan is the way back. */
  easePlan: (id: string, contribution: number, mode: "keep_date" | "keep_amount") =>
    fetch(`${API_BASE}/commitments/${encodeURIComponent(id)}/ease`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ contribution_pence: Math.round(contribution * 100), mode }),
    }).then((r) => toJson<Commitment>(r)),
  createCommitment: (body: {
    category_tracking?: PlanCategoryTracking | null;
    source_account_id?: string | null;
    /** G230: true only when the user picks "Not set" (never inferred). */
    source_unset?: boolean;
    /** G256: sent only when the user chose or removed a rule. */
    fill_rule?: PlanFillRule | null;
    name: string;
    amount: number;
    target_date: string;
    /** G351: when present the server derives amount and target_date from it. */
    schedule?: GoalSchedule;
    /** Goals v2 — multiple pots, each with a count-existing choice. */
    funding_pots?: { account_id: string; count_existing: boolean }[];
    /** @deprecated Single-pot shape — prefer funding_pots. */
    funding_account_id?: string | null;
    source?: "manual" | "can_i";
  }) => post<Commitment>("/commitments", body),
  updateCommitment: (id: string, body: {
    category_tracking?: PlanCategoryTracking | null;
    paused?: boolean;
    source_account_id?: string | null;
    source_unset?: boolean;
    fill_rule?: PlanFillRule | null;
    name?: string;
    amount?: number;
    target_date?: string;
    /** G351: replaces the schedule; null returns to equal amounts. */
    schedule?: GoalSchedule | null;
    /** Goals v2 — replaces the pot set; baselines re-capture server-side. */
    funding_pots?: { account_id: string; count_existing: boolean }[];
    /** @deprecated Single-pot shape — prefer funding_pots. */
    funding_account_id?: string | null;
    status?: "active" | "done" | "cancelled";
    contribute_delta?: number;
  }) =>
    fetch(`${API_BASE}/commitments/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(body),
    }).then((r) => {
      reportIfUnauthorized(r);
      if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
      return r.json();
    }) as Promise<Commitment>,
  previewCommitment: (
    amount: number,
    target_date: string,
    funding_pots?: { account_id: string; count_existing: boolean }[],
    commitment_id?: string,
    schedule?: GoalSchedule | null,
  ) =>
    post<CommitmentPreview>("/commitments/preview", {
      amount,
      target_date,
      ...(funding_pots !== undefined ? { funding_pots } : {}),
      ...(commitment_id ? { commitment_id } : {}),
      ...(schedule ? { schedule } : {}),
    }),
  cancelCommitment: (id: string) =>
    fetch(`${API_BASE}/commitments/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => {
      reportIfUnauthorized(r);
      if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
    }),

  // Allocations — per-pay-period envelopes. See the `Allocation` type for
  // the remaining-vs-amount distinction; every read here is the enriched
  // server shape, no client-side fill/remaining maths.
  // Wrapped in `items`, same shape as GET /commitments (verified live
  // 2026-08-29 against the real endpoint, NOT a bare array).
  listAccountPlans: () => get<{ items: AccountPlanData[] }>("/account-plans").then((d) => d.items),
  listAllocations: () => get<{ items: Allocation[] }>("/allocations").then((d) => d.items),
  // GET /allocations/fill-candidates — powers the "which payment fills it?"
  // picker step, own accounts only, most-recent series first.
  allocationFillCandidates: (accountId: string) =>
    get<{ items: FillCandidate[] }>(`/allocations/fill-candidates?account_id=${encodeURIComponent(accountId)}`)
      .then((d) => d.items),
  // G256: recent payments leaving a plan's paying account, plus a rule
  // suggested from the transfers that reached its pots. Nothing is written.
  planFillCandidates: (sourceAccountId: string, potIds: string[], includeSourcePayments = false) =>
    get<PlanFillCandidates>(`/commitments/fill-candidates?source_account_id=${encodeURIComponent(sourceAccountId)}&pot_ids=${encodeURIComponent(potIds.join(","))}${includeSourcePayments ? "&include_source_payments=true" : ""}`),
  planCategoryActivity: (body: {
    preview?: boolean;
    kind: "goal" | "set-aside"; source_account_id: string;
    destination_account_ids?: string[]; category: string;
    commitment_id?: string; allocation_id?: string; effective_from?: string;
  }) => post<PlanCategoryActivity>("/plans/category-activity", body),
  createAllocation: (body: {
    fill_rule?: Allocation["fill_rule"];
    category_tracking?: PlanCategoryTracking | null;
    destination_account_id?: string | null;
    source_account_id?: string | null;
    name: string;
    amount_per_period: number;
    fill_account_id: string;
    match_type: "description_equals" | "description_contains";
    match_value: string;
    recurrence: "every_period" | "once";
    /** Optional — date (YYYY-MM-DD). Omit to default to the current pay
     * period's start. */
    effective_from?: string;
    /** Optional — defaults server-side to the cleaned match_value. */
    fill_display_name?: string;
    tracking_mode?: "manual" | "existing_payment";
  }) => post<Allocation>("/allocations", body),
  updateAllocation: (id: string, body: {
    fill_rule?: Allocation["fill_rule"];
    category_tracking?: PlanCategoryTracking | null;
    destination_account_id?: string | null;
    source_account_id?: string | null;
    name?: string;
    amount_per_period?: number;
    fill_account_id?: string;
    match_type?: "description_equals" | "description_contains";
    match_value?: string;
    fill_display_name?: string;
    tracking_mode?: "manual" | "existing_payment";
    effective_from?: string;
    recurrence?: "every_period" | "once";
    active?: boolean;
  }) =>
    fetch(`${API_BASE}/allocations/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(body),
    }).then((r) => toJson<Allocation>(r)),
  /** G318: change the current-period total, preserving the recurring amount. */
  previewAllocationContribution: (id: string, contributionPence: number) =>
    get<AllocationContributionPreview>(`/allocations/${encodeURIComponent(id)}/contribution-preview?contribution_pence=${contributionPence}`),
  setAllocationContribution: (id: string, body: { contribution_pence: number; period_end: string; preview_token: string }) =>
    fetch(`${API_BASE}/allocations/${encodeURIComponent(id)}/contribution`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(body),
    }).then((r) => toJson<Allocation>(r)),
  /** G217: reduce what an allocation asks for in the CURRENT pay period only. */
  setAllocationPeriodOverride: (id: string, amount: number) =>
    fetch(`${API_BASE}/allocations/${encodeURIComponent(id)}/period-override`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ amount }),
    }).then((r) => toJson<Allocation>(r)),
  deleteAllocation: (id: string) =>
    fetch(`${API_BASE}/allocations/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ ok: boolean }>(r)),

  getDebtPlanSummary: () => get<DebtPlanSummary>("/debt-plan/summary"),
  // offset: 0 = current pay period (default), negative = prior closed
  // periods — scopes the Spend page banner's count to the requested period
  // (a series counts only if at least one of its transactions falls inside
  // it). The review-sheet list (getMiscategorised, below) stays all-time.
  // pair_count — additive: suggested cross-account transfer pairs (see
  // getTransferPairSuggestions below) with a leg dated inside the requested
  // period. Folds into the Spend banner's total alongside `count`.
  // review_total — additive, all-time: mirrors exactly what the review sheet
  // shows (series + pairs, uncapped-series-count + capped-pairs-count).
  // Authoritative for the Spend banner when present; older cached payloads
  // without it fall back to the period-scoped count/pair_count above.
  getMiscategorisedCount: (offset = 0) => get<MiscategorisedCount>(`/transactions/miscategorised-count?offset=${offset}`),
  getMiscategorised: () =>
    get<{ items: import("@/lib/transferReview").MiscategorisedItem[]; separate_items?: import("@/lib/transferReview").MiscategorisedItem[] }>("/transactions/miscategorised"),
  dismissMiscategorised: (id: string) => post<{ ok: boolean }>(`/transactions/${id}/dismiss-miscategorised`, {}),
  dismissMiscategorisedSeries: (seriesKey: string) =>
    post<{ ok: boolean }>("/transactions/dismiss-miscategorised-series", { series_key: seriesKey }),
  // Cross-account transfer-pair suggestions — companion to the
  // miscategorised-transfers guardrail above. A candidate pair the sync-time
  // byte-identical matcher missed (different descriptions on the two legs);
  // confirming teaches the engine the description PAIR so future occurrences
  // auto-match at the next sync.
  getTransferPairSuggestions: () => get<{ items: TransferPairSuggestion[] }>("/transactions/transfer-pair-suggestions"),
  confirmTransferPair: (creditId: string, debitId: string, deferRecompute = false) =>
    post<{ ok: boolean; credit_category: string; debit_category: string; learned: boolean }>(
      "/transactions/confirm-transfer-pair",
      { credit_id: creditId, debit_id: debitId, ...(deferRecompute ? { defer_recompute: true } : {}) },
    ),
  getAiFiledTransfers: () => get<{ items: AiFiledTransfer[] }>("/transactions/ai-filed-transfers"),
  getFiledTransfers: (query: FiledTransfersQuery = {}) => {
    const params = new URLSearchParams();
    if (query.from) params.set("from", query.from);
    if (query.to) params.set("to", query.to);
    if (query.source) params.set("source", query.source);
    if (query.page != null) params.set("page", String(query.page));
    if (query.page_size != null) params.set("page_size", String(query.page_size));
    return get<FiledTransfersResponse>(`/transactions/filed-transfers${params.size ? `?${params}` : ""}`);
  },
  undoFiledTransfer: (seriesKey: string) => post<FiledTransfersUndoResult>("/transactions/filed-transfers/undo", { series_key: seriesKey }),
  undoAiTransfer: (seriesKey: string, deferRecompute = true) =>
    post<{ ok: boolean; undone: number }>("/transactions/undo-ai-transfer",
      { series_key: seriesKey, ...(deferRecompute ? { defer_recompute: true } : {}) }),
  finishTransferReview: () => post<{ ok: boolean; recomputed?: boolean; pending?: boolean }>("/transactions/finish-transfer-review", {}),
  dismissTransferPair: (pairKey: string) =>
    post<{ ok: boolean }>("/transactions/dismiss-transfer-pair", { pair_key: pairKey }),
  savingsInsights: () => get<SavingsInsights>("/savings/insights"),
  saveSavingsGoal: (goal: SavingsGoalInput) =>
    fetch(`${API_BASE}/savings/goal`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(goal),
    }).then((r) => toJson<SavingsInsights>(r)),
  deleteSavingsGoal: () =>
    fetch(`${API_BASE}/savings/goal`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ configured: boolean }>(r)),
  addSavingsManualAccount: (body: { name: string; balance: number }) =>
    fetch(`${API_BASE}/savings/manual-account`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(body),
    }).then((r) => toJson<SavingsInsights>(r)),
  updateSavingsManualAccount: (id: string, body: { name?: string; balance?: number }) =>
    fetch(`${API_BASE}/savings/manual-account/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(body),
    }).then((r) => toJson<SavingsInsights>(r)),
  deleteSavingsManualAccount: (id: string) =>
    fetch(`${API_BASE}/savings/manual-account/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<SavingsInsights>(r)),
  getPreferences: () => get<{
    hide_net_worth: boolean;
    pay_split_reference?: "50-30-20" | "conscious" | "first";
    open_last_chat?: boolean;
    show_tips?: boolean;
    /** G455: deployment capability, from the backend's TIPS_ENABLED flag. */
    tips_enabled?: boolean;
    dark_mode?: boolean;
    penny_appearance?: import("@/lib/pennyAppearance").PennyAppearance;
    notification_prefs?: NotificationPrefs;
    income_bracket?: string;
    income_value?: number;
    pension_annual?: number;
    has_child_benefit?: boolean;
    home_pinned_accounts?: string[];
    home_pinned_cards?: string[];
    recurring_categories?: string[];
    dismissed_recurring?: string[];
    spend_widgets?: string[] | null;
    home_pinned_widget?: string | null;
    debt_burndown_overrides?: DebtBurndownOverrides | null;
    cover_plan_excluded_accounts?: string[];
    /** ISO timestamp of when the user accepted Penny's one-time agent-mode
     * consent (POST /penny/agent-consent), or null/absent if they never
     * have. SettingsPage.tsx reads this to reflect consent state; see that
     * row's own comment for why it's currently read-only. */
    penny_agent_consent?: string | null;
    /** Monotonic write counter on the whole preferences document (G45 v3),
     * bumped on every PATCH regardless of which field changed or which
     * caller made it (Settings' own toggles, or Penny's
     * set_cover_plan_exclusions proposal replaying this same endpoint).
     * PreferencesContext.tsx/lib/preferencesVersion.ts use this to reject a
     * GET snapshot that is older than the last one the app has already
     * accepted, without ever assuming "written elsewhere" means "stale". */
    version?: number;
  }>("/preferences"),
  getTaxAnnualisedIncome: () => get<{ annualised_income: number | null }>("/tax/annualised-income"),
  updatePreferences: (body: Partial<{
    hide_net_worth: boolean;
    pay_split_reference: "50-30-20" | "conscious" | "first";
    open_last_chat: boolean;
    show_tips: boolean;
    dark_mode: boolean;
    penny_appearance: import("@/lib/pennyAppearance").PennyAppearance;
    pay_period_config: unknown;
    notification_prefs: NotificationPrefs;
    income_bracket: string;
    income_value: number;
    pension_annual: number;
    has_child_benefit: boolean;
    home_pinned_accounts: string[];
    home_pinned_cards: string[];
    recurring_categories: string[];
    spend_widgets: string[];
    home_pinned_widget: string | null;
    debt_burndown_overrides: DebtBurndownOverrides | null;
    /** Whole-list replace: "set the exclusion list to exactly these
     * accounts". Kept for callers that genuinely need that shape (Penny's
     * set_cover_plan_exclusions proposal); the backend makes this safe
     * against a concurrent SettingsPage.tsx toggle with a compare-and-swap
     * retry on the document's `version` (G54). SettingsPage.tsx itself no
     * longer sends this key -- see cover_plan_exclude_add/remove below. */
    cover_plan_excluded_accounts: string[];
    /** G54: single-account delta ops, backed by atomic Mongo $addToSet/
     * $pull -- never read the array first, so two of these (or one of
     * these racing a cover_plan_excluded_accounts full-list-set) can never
     * lose each other's change regardless of write order. This is what a
     * single Settings toggle means ("exclude/un-exclude THIS one account"),
     * and is what SettingsPage.tsx's runCoverToggle now sends instead of
     * the whole array. */
    cover_plan_exclude_add: string[];
    cover_plan_exclude_remove: string[];
  }>) =>
    fetch(`${API_BASE}/preferences`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(body),
    }).then((r) => toJson<{ hide_net_worth: boolean; show_tips?: boolean; open_last_chat?: boolean; dark_mode?: boolean; version?: number }>(r)),
  getCategories: () => get<CategoriesResponse>("/categories"),
  getCategoryGroups: () => get<CategoryGroupsResponse>("/categories/groups"),
  saveCategoryGroup: (name: string, kind: CategoryKind, revision: string) => patch<{ saved: true }>("/categories/group", { name, kind, revision }),
  resetCategoryGroups: (revision: string) => post<{ saved: true }>("/categories/groups/reset", { revision }),
  addCategory: (name: string, kind: CategoryKind = "discretionary", iconKey?: string) =>
    post<CategoriesResponse>("/categories", { name, kind, ...(iconKey ? { icon_key: iconKey } : {}) }),
  saveCategoryIcon: (name: string, iconKey: string | null) =>
    patch<CategoriesResponse>("/categories/icon", { name, icon_key: iconKey }),
  deleteCategory: (name: string) =>
    fetch(`${API_BASE}/categories/${encodeURIComponent(name)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ deleted: string }>(r)),
  getChatSession: () => get<{ session_id: string; messages: { role: string; content: string }[] }>("/debt/chat/session"),
  newChatSession: () => post<{ session_id: string; messages: [] }>("/debt/chat/new", {}),
  // Budget-page API functions (getBudgets/setBudgets/budgetChat/*BudgetChatSession/
  // budgetPaceProfile) removed 2026-08-30 (owner decision, option C) — the
  // /budget page and its backend router were retired as zombie code.
  syncHistory: () => post<{ message: string; total_accounts: number }>("/accounts/sync-history"),
  /** G231: count (or stop counting) an account towards Safe to Spend. The
   *  server refuses with a plain reason when the account pays something this
   *  pay period; that reason arrives as the thrown Error's message. */
  setAccountCounted: (accountId: string, include: boolean) =>
    fetch(`${API_BASE}/accounts/${encodeURIComponent(accountId)}`, {
      method: "PATCH",
      headers: { ...authHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify({ include_in_safe_to_spend: include }),
    }).then((r) => toJson<{ id: string; include_in_safe_to_spend: boolean }>(r)),
  deleteAccount: (accountId: string) =>
    fetch(`${API_BASE}/accounts/${encodeURIComponent(accountId)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ deleted: string }>(r)),

  // Offline (manually-tracked) accounts
  manualAccounts: () => get<ManualAccount[]>("/manual-accounts"),
  createManualAccount: (body: { name: string; balance: number; account_type: ManualAccountType }) =>
    post<ManualAccount>("/manual-accounts", body),
  updateManualAccount: (id: string, body: { name?: string; balance?: number; account_type?: ManualAccountType }) =>
    fetch(`${API_BASE}/manual-accounts/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(body),
    }).then((r) => toJson<ManualAccount>(r)),
  deleteManualAccount: (id: string) =>
    fetch(`${API_BASE}/manual-accounts/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ deleted: string }>(r)),

  // Offline-account ledger (hand-added + rule-posted entries)
  manualTransactions: (accountId: string) =>
    get<Transaction[]>(`/manual-accounts/${encodeURIComponent(accountId)}/transactions`),
  addManualTransaction: (accountId: string, body: { description: string; amount: number; transaction_type: "credit" | "debit"; date?: string }) =>
    post<Transaction>(`/manual-accounts/${encodeURIComponent(accountId)}/transactions`, body),
  updateManualTransaction: (accountId: string, txId: string, body: Partial<{ description: string; amount: number; transaction_type: "credit" | "debit"; date: string }>) =>
    fetch(`${API_BASE}/manual-accounts/${encodeURIComponent(accountId)}/transactions/${encodeURIComponent(txId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(body),
    }).then((r) => toJson<Transaction>(r)),
  deleteManualTransaction: (accountId: string, txId: string) =>
    fetch(`${API_BASE}/manual-accounts/${encodeURIComponent(accountId)}/transactions/${encodeURIComponent(txId)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ deleted: string }>(r)),

  // Transaction-mirror rules
  manualAccountRules: () => get<ManualAccountRule[]>("/manual-account-rules"),
  createManualAccountRule: (body: {
    name: string; target_account_id: string;
    match_type: RuleMatchType; match_value: string; sign: RuleSign;
    source_account_id?: string | null;
    match_field?: RuleMatchField | null; backfill?: boolean;
  }) => post<ManualAccountRule>("/manual-account-rules", body),
  updateManualAccountRule: (id: string, body: Partial<{
    name: string; match_type: RuleMatchType; match_value: string; sign: RuleSign; active: boolean;
    source_account_id: string | null;
    match_field: RuleMatchField | null; backfill: boolean;
  }>) =>
    fetch(`${API_BASE}/manual-account-rules/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(body),
    }).then((r) => toJson<ManualAccountRule>(r)),
  deleteManualAccountRule: (id: string) =>
    fetch(`${API_BASE}/manual-account-rules/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ deleted: string }>(r)),

  // Yapily (UK open banking)
  yapilyInstitutions: (country = "GB") =>
    get<{ id: string; name: string; logo: string; countries: string[] }[]>(`/auth/yapily/institutions?country=${country}`),
  yapilyRequisition: (institution_id: string) =>
    post<{ link: string; requisition_id: string }>("/auth/yapily/requisition", { institution_id }),
  yapilySync: () => post<{ message: string }>("/yapily/sync", {}),
  deleteYapilyConnection: (consentToken: string) =>
    fetch(`${API_BASE}/yapily/connections/${encodeURIComponent(consentToken)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ deleted: string }>(r)),

  // Bank statement upload (any UK bank, PDF or CSV)
  uploadStatement: async (file: File, password?: string) => {
    const form = new FormData();
    form.append("file", file);
    if (password) form.append("password", password);

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 150_000); // 2.5 min

    let r: Response;
    try {
      r = await fetch(`${API_BASE}/statement/upload`, {
        method: "POST",
        headers: authHeaders(),
        body: form,
        signal: controller.signal,
      });
    } catch (err: unknown) {
      clearTimeout(timer);
      if (err instanceof DOMException && err.name === "AbortError") {
        throw new Error("The request timed out — the file may be too large or the server is busy. Please try again.");
      }
      const msg = err instanceof Error ? err.message : String(err);
      throw new Error(`Network error: ${msg}`);
    }
    clearTimeout(timer);
    reportIfUnauthorized(r);

    if (!r.ok) {
      const fallback = `Server error (${r.status})`;
      let detail: unknown = fallback;
      try {
        const body = await r.json();
        if (body?.detail) detail = body.detail;
      } catch {
        try { detail = (await r.text()) || fallback; } catch { /* ignore */ }
      }
      throw new Error(humanizeErrorDetail(detail, fallback));
    }

    return r.json() as Promise<{
      inserted: number;
      skipped: number;
      account_id: string;
      bank_name: string;
      account_number: string;
      balance: number | null;
    }>;
  },

  // Investment accounts
  getInvestmentAccounts: () => get<InvestmentAccount[]>("/investment/accounts"),

  uploadInvestmentStatement: async (file: File, password?: string) => {
    const form = new FormData();
    form.append("file", file);
    if (password) form.append("password", password);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 150_000);
    let r: Response;
    try {
      r = await fetch(`${API_BASE}/investment/upload`, {
        method: "POST",
        headers: authHeaders(),
        body: form,
        signal: controller.signal,
      });
    } catch (err: unknown) {
      clearTimeout(timer);
      if (err instanceof DOMException && err.name === "AbortError") throw new Error("Request timed out. Please try again.");
      throw new Error(err instanceof Error ? err.message : String(err));
    }
    clearTimeout(timer);
    reportIfUnauthorized(r);
    if (!r.ok) {
      let detail = `Server error (${r.status})`;
      try { const b = await r.json(); if (b?.detail) detail = b.detail; } catch { try { detail = await r.text() || detail; } catch { /* ignore */ } }
      throw new Error(detail);
    }
    return r.json() as Promise<{ account_id: string; provider: string; account_type: string; total_value: number; holdings_count: number }>;
  },

  getInvestmentHoldings: (id: string) =>
    get<InvestmentHolding[]>(`/investment/accounts/${encodeURIComponent(id)}/holdings`),

  deleteInvestmentAccount: (id: string) =>
    fetch(`${API_BASE}/investment/accounts/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ deleted: string }>(r)),

  refreshInvestmentPrices: async (id: string) => {
    const r = await fetch(`${API_BASE}/investment/accounts/${encodeURIComponent(id)}/refresh`, {
      method: "POST",
      headers: authHeaders(),
    });
    reportIfUnauthorized(r);
    if (!r.ok) {
      const b = await r.json().catch(() => ({})) as Record<string, unknown>;
      throw new Error((b?.detail as string) || `Error ${r.status}`);
    }
    return r.json() as Promise<{ updated: number; new_total: number; status: "updated" | "skipped" | "failed" | "unavailable" }>;
  },

  investmentNotes: (accountId: string) =>
    get<InvestmentNote[]>(`/investment/accounts/${encodeURIComponent(accountId)}/notes`),

  uploadInvestmentNote: async (accountId: string, file: File, password?: string) => {
    const form = new FormData();
    form.append("file", file);
    if (password) form.append("password", password);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 150_000);
    let r: Response;
    try {
      r = await fetch(`${API_BASE}/investment/accounts/${encodeURIComponent(accountId)}/notes/upload`, {
        method: "POST",
        headers: authHeaders(),
        body: form,
        signal: controller.signal,
      });
    } catch (err: unknown) {
      clearTimeout(timer);
      if (err instanceof DOMException && err.name === "AbortError") throw new Error("Request timed out. Please try again.");
      throw new Error(err instanceof Error ? err.message : String(err));
    }
    clearTimeout(timer);
    reportIfUnauthorized(r);
    if (!r.ok) {
      let detail = `Server error (${r.status})`;
      try { const b = await r.json(); if (b?.detail) detail = b.detail; } catch { try { detail = await r.text() || detail; } catch { /* ignore */ } }
      throw new Error(detail);
    }
    return r.json() as Promise<{ note: InvestmentNote; account: InvestmentAccount }>;
  },

  uploadInvestmentNoteColdStart: async (file: File, password?: string): Promise<{ note: InvestmentNote; account: InvestmentAccount }> => {
    const form = new FormData();
    form.append("file", file);
    if (password) form.append("password", password);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 150_000);
    let r: Response;
    try {
      r = await fetch(`${API_BASE}/investment/notes/upload`, {
        method: "POST",
        headers: authHeaders(),
        body: form,
        signal: controller.signal,
      });
    } catch (err: unknown) {
      clearTimeout(timer);
      if (err instanceof DOMException && err.name === "AbortError") throw new Error("Request timed out. Please try again.");
      throw new Error(err instanceof Error ? err.message : String(err));
    }
    clearTimeout(timer);
    reportIfUnauthorized(r);
    if (!r.ok) {
      let detail = `Server error (${r.status})`;
      try { const b = await r.json(); if (b?.detail) detail = b.detail; } catch { try { detail = await r.text() || detail; } catch { /* ignore */ } }
      throw new Error(detail);
    }
    return r.json() as Promise<{ note: InvestmentNote; account: InvestmentAccount }>;
  },

  deleteInvestmentNote: async (noteId: string) => {
    const r = await fetch(`${API_BASE}/investment/notes/${encodeURIComponent(noteId)}`, {
      method: "DELETE",
      headers: authHeaders(),
    });
    reportIfUnauthorized(r);
    if (!r.ok) {
      const b = await r.json().catch(() => ({})) as Record<string, unknown>;
      throw new Error((b?.detail as string) || `Error ${r.status}`);
    }
    return r.json() as Promise<{ deleted: string; account: InvestmentAccount }>;
  },

  challenges: () => get<ChallengesData>("/challenges"),
  getRules: () => get<{ rules: { id: string; description: string; pattern: string; category: string; created_at: string }[] }>("/rules"),
  parseRule: (text: string) => post<{ pattern: string; category: string } | { error: string }>("/rules/parse", { text }),
  // `affected` — {id, previous_category} for every sibling transaction the
  // new rule recategorised (backend/app/services/categorisation.py
  // apply_single_rule), so TeachingSheet's "Undo" can revert each one
  // precisely instead of only the primary transaction (fix-round HIGH finding).
  addRule: (description: string, pattern: string, category: string, deferRecompute = false) =>
    post<{
      id: string; description: string; pattern: string; category: string;
      affected: { id: string; previous_category: string | null }[];
      affected_ids?: string[];
    }>("/rules", { description, pattern, category, ...(deferRecompute ? { defer_recompute: true } : {}) }),
  setTransactionPlanned: (id: string, planned: boolean) =>
    fetch(`${API_BASE}/transactions/${encodeURIComponent(id)}/planned`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ planned }),
    }).then((r) => toJson<{ updated: string; planned: boolean }>(r)),
  deleteRule: (id: string) =>
    fetch(`${API_BASE}/rules/${encodeURIComponent(id)}`, { method: "DELETE", headers: authHeaders() }).then((r) => toJson<{ deleted: string }>(r)),
  getGrow: () => get<GrowView>("/grow"),
  getSavingsInsights: () => get<SavingsInsight[]>("/savings-insights"),
  /** "Your money shape" — the /spend/shape hero + "What works for you"
   *  evidence card (see shared/src/types.ts's MoneyShape for the full
   *  contract). Callers should tolerate a failed/rejected call by falling
   *  back to a synthetic `status: "thin"` shape rather than blocking the
   *  rest of the page — see MoneyShapeHero's own thin-state render and
   *  lib/moneyShape.ts's shared loader (SpendPage.tsx's closing
   *  SpendShapeCard and app/spend/shape/ShapePage.tsx both read through
   *  it). */
  getMoneyShape: () => get<MoneyShape>("/money-shape"),
  newInsightCount: () => get<{ count: number }>("/savings-insights/new-count"),
  markInsightsViewed: () => post<{ ok: boolean }>("/savings-insights/mark-viewed", {}),
  atRiskCount: () => get<{ count: number }>("/cashflow/at-risk-count"),
  getSpotlightInsight: () => get<SavingsInsight | null>("/savings-insights/spotlight"),
  dismissSpotlightInsight: (id: string) =>
    post<{ status: string }>(`/savings-insights/${encodeURIComponent(id)}/dismiss`, {}),
  /** Engagement signal for the copy-tier logic (Insights honesty review,
   *  Package A #1) — call once per card, the first time its evidence
   *  footer/workflow expands or its CTA is tapped. Idempotent server-side
   *  (first-write-wins), so a duplicate call from the same card is harmless. */
  markInsightOpened: (id: string) =>
    post<{ ok: boolean }>(`/savings-insights/${encodeURIComponent(id)}/opened`, {}),
  // researchInsight (the live "Find me alternatives" pull,
  // POST /savings-insights/{id}/research) is retired — owner decision
  // 2026-09-01: every category is researched weekly by the app now, with a
  // displayed TTL per entry (see SavingsInsight.content_valid_until /
  // expiry_line in shared/src/types.ts). There is no client-initiated
  // research action any more.
  pinSavingsInsight: (id: string) =>
    fetch(`${API_BASE}/savings-insights/${encodeURIComponent(id)}/pin`, {
      method: "PATCH",
      headers: authHeaders(),
    }).then((r) => toJson<{ pinned: boolean }>(r)),
  refreshSavingsInsights: () => post<{ message: string }>("/savings-insights/refresh", {}),
  getUnknownBills: () => get<{
    unknown_bills: { merchant_key: string; display_name: string; monthly_amount: number; occurrences: number }[];
    label_options: Record<string, { icon: string; label: string }>;
  }>("/savings-insights/unknown-bills"),
  labelBill: (merchant_key: string, category: string) =>
    post<{ message: string; category: string }>("/savings-insights/label", { merchant_key, category }),
  getWorkflows: () => get<Record<string, WorkflowDef>>("/savings-insights/workflows"),
  saveInsightContext: (insightId: string, context: Record<string, string>) =>
    fetch(`${API_BASE}/savings-insights/${encodeURIComponent(insightId)}/context`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ context }),
    }).then((r) => toJson<{ message: string }>(r)),
  getBillLabels: () => get<{ merchant_key: string; display_name: string; category: string; icon: string; label: string; is_skip: boolean }[]>("/savings-insights/labels"),
  deleteBillLabel: (merchant_key: string) =>
    fetch(`${API_BASE}/savings-insights/labels/${encodeURIComponent(merchant_key)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ deleted: string }>(r)),
  getAccountRate: (accountId: string) => get<{ apr: number | null }>(`/accounts/${encodeURIComponent(accountId)}/rate`),
  setAccountRate: (accountId: string, apr: number | null) =>
    fetch(`${API_BASE}/accounts/${encodeURIComponent(accountId)}/rate`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ apr }),
    }).then((r) => toJson<{ apr: number | null }>(r)),

  getVapidPublicKey: () => get<{ public_key: string }>("/push/vapid-public-key"),

  subscribePush: (subscription: PushSubscriptionJSON) =>
    fetch(`${API_BASE}/push/subscribe`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify(subscription),
    }).then((r) => toJson<{ ok: boolean }>(r)),

  unsubscribePush: (endpoint: string) =>
    fetch(`${API_BASE}/push/subscribe`, {
      method: "DELETE",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ endpoint }),
    }).then((r) => toJson<{ ok: boolean }>(r)),

  // Native (Capacitor) push — APNs on iOS, FCM on Android. Mirrors
  // subscribePush/unsubscribePush above but keyed by raw device token
  // instead of a Web Push subscription. `platform` should be
  // Capacitor.getPlatform() from the caller; defaults to "ios" if omitted.
  registerApnsToken: (token: string, platform: string = "ios") =>
    fetch(`${API_BASE}/push/apns/register`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ token, platform, install_id: getInstallId() ?? undefined }),
    }).then((r) => toJson<{ ok: boolean }>(r)),

  unregisterApnsToken: (token: string) =>
    fetch(`${API_BASE}/push/apns/register`, {
      method: "DELETE",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ token }),
    }).then((r) => toJson<{ ok: boolean }>(r)),

  // Native (Capacitor) push — FCM on Android. Mirrors
  // registerApnsToken/unregisterApnsToken above but for the Android
  // registration token emitted by @capacitor/push-notifications.
  registerFcmToken: (token: string, platform: string = "android") =>
    fetch(`${API_BASE}/push/fcm/register`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ token, platform, install_id: getInstallId() ?? undefined }),
    }).then((r) => toJson<{ ok: boolean }>(r)),

  unregisterFcmToken: (token: string) =>
    fetch(`${API_BASE}/push/fcm/register`, {
      method: "DELETE",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ token }),
    }).then((r) => toJson<{ ok: boolean }>(r)),

  // Truthful read of native push registration state, keyed by the device's
  // own token, so the Settings toggle reflects "the backend actually has
  // this device" rather than just "the OS granted permission" (see
  // isCapacitorPushRegistered in lib/capacitorPush.ts).
  getNativePushStatus: (token: string) =>
    fetch(`${API_BASE}/push/native/status?token=${encodeURIComponent(token)}`, {
      headers: authHeaders(),
    }).then((r) => toJson<NativePushStatus>(r)),

  // Reports a native push registration failure the app cannot otherwise
  // surface, a release TestFlight build has no Safari Web Inspector, so a
  // `registrationError` or a timed-out `register()` call is invisible
  // without this. See reportPushDiagnostic in lib/capacitorPush.ts, which
  // wraps this call and swallows its own errors so a broken diagnostic
  // report can never itself become a second failure to chase.
  reportPushDiagnostic: (stage: string, detail: string, platform?: string) =>
    fetch(`${API_BASE}/push/client-diagnostic`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ stage, detail, platform }),
    }).then((r) => toJson<{ ok: boolean }>(r)),

  // Fires a one-off push at every device registered for this user (APNs,
  // FCM, web push). Rate limited server-side to 5/60s; the pre-check below
  // surfaces that as a distinguishable error before falling through to the
  // shared toJson(...) parsing so the Settings test flow can show a specific
  // "wait a minute" message instead of a generic failure.
  sendTestPush: async (): Promise<TestPushResult> => {
    const res = await fetch(`${API_BASE}/push/test`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
    });
    if (res.status === 429) throw new Error("429 Too Many Requests");
    return toJson<TestPushResult>(res);
  },

  // Linked sign-in identities (Settings → "Sign-in methods", Phase 1: Apple
  // only). See lib/nativeAuth.ts's linkAppleIdentity for the native-plugin
  // side of the link flow.
  getIdentities: () => get<IdentitiesResponse>("/auth/identities"),

  // 409 means that Apple ID is already linked to a different account —
  // pre-checked and thrown as a distinguishable Error before falling
  // through to the shared toJson(...) parsing, same pattern as the 429
  // pre-check in sendTestPush above, so the caller (nativeAuth.ts) can tell
  // "already linked elsewhere" apart from every other failure.
  linkAppleIdentity: async (
    identityToken: string
  ): Promise<{ ok: true; provider: "apple"; relay: boolean; email_masked: string }> => {
    const res = await fetch(`${API_BASE}/auth/identities/apple`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ identityToken }),
    });
    if (res.status === 409) throw new Error("409 Conflict");
    return toJson<{ ok: true; provider: "apple"; relay: boolean; email_masked: string }>(res);
  },

  unlinkAppleIdentity: () =>
    fetch(`${API_BASE}/auth/identities/apple`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ ok: boolean; removed: number }>(r)),

  getSubscription: () => get<SubscriptionInfo>("/subscription"),

  // B69: store responses describe a handoff, never a confirmed plan change.
  chooseTrialPlan: (tier: import("@wealth/shared").SubscriptionTier, billing_period?: import("@wealth/shared").SubscriptionBillingPeriod | null) =>
    post<import("@wealth/shared").SubscriptionPlanChoiceResult>("/subscription/trial-choice", { tier, billing_period }),

  // B5: Stripe checkout/portal, only reachable once GET /subscription's
  // billing_live is true (POST /billing/checkout and /billing/portal both
  // 503 BILLING_NOT_LIVE otherwise, backend/app/routers/billing.py). `kind`
  // "subscription" moves the user to a paid tier (`target` a tier name:
  // lite/standard/connect/max), "pack" buys a top-up pack (`target` a pack
  // id: the Penny packs' own ids, or "mcp_1000"). The backend never trusts
  // `target` beyond "does a Stripe price exist for it" — what the user
  // actually gets is granted only once Stripe's webhook fires, never from
  // this request. Callers redirect the browser to the returned `url`
  // (window.location.assign), same convention as any other hosted-checkout
  // redirect.
  startCheckout: (
    kind: "subscription" | "pack",
    target: string,
    options: { billing_period?: import("@wealth/shared").SubscriptionBillingPeriod; trial?: boolean; flow?: "settings" | "onboarding" } = {},
  ) => post<{ url: string }>("/billing/checkout", { kind, target, ...options }, platformHeaders()),

  selectFreePlan: () => post<{ ok: true; tier: "statements" }>("/subscription/select-free", {}),

  // C21: StoreKit in-app purchase (iOS). The account token, the store product
  // ids and whether a purchase may start; then the server-side verification
  // of a signed transaction (purchase and restore). Deliberately no
  // platformHeaders(): these are the iOS path, not the Stripe routes the B31
  // backstop guards.
  getAppleIapConfig: () => get<import("./storekit").AppleIapConfig>("/billing/apple/account-token"),
  verifyAppleTransaction: (signedTransaction: string) =>
    post<{ ok: boolean; handled: boolean; reason: string | null; tier: string | null; status: string | null }>(
      "/billing/apple/verify", { signed_transaction: signedTransaction },
    ),

  // B5: opens Stripe's customer portal (manage/cancel a subscription,
  // update the card on file) for the signed-in user. 404s if they have no
  // Stripe customer yet (never started a checkout).
  openBillingPortal: () => post<{ url: string }>("/billing/portal", {}, platformHeaders()),

  // C24: Google Play Billing (Android). The product ids, the obfuscatedAccountId
  // and whether a purchase may start; then the server-side verification of a
  // purchase token (purchase and restore). The token is only a lookup key: the
  // server asks the Developer API and decides. Deliberately no
  // platformHeaders(): these are the Android path, not the Stripe routes the
  // B31 backstop guards.
  getPlayBillingConfig: () => get<import("./playBilling").PlayBillingConfig>("/billing/play/config"),
  verifyPlayPurchase: (purchaseToken: string, productId: string) =>
    post<{ handled?: boolean; action?: string; tier?: string; status?: string; reason?: string }>(
      "/billing/play/purchase", { purchase_token: purchaseToken, product_id: productId },
    ),

  getIncomeStreams: () => get<IncomeStream[]>("/income/streams"),
  confirmIncomeStream: (key: string) =>
    post<IncomeStream>("/income/streams/confirm", { key }),
  rejectIncomeStream: (key: string) =>
    post<{ ok: boolean }>("/income/streams/reject", { key }),
  setManualIncome: (schedule: IncomeSchedule, amount?: number) =>
    post<IncomeStream>("/income/streams/manual", { schedule, amount }),
  deleteIncomeStream: (key: string) =>
    fetch(`${API_BASE}/income/streams/${encodeURIComponent(key)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ ok: boolean }>(r)),
  confirmPayday: () => post<ConfirmPaydayResponse>("/income/confirm-payday", {}),

  getToday: (paydayPreview?: boolean) =>
    get<TodayResponse>(paydayPreview ? "/today?payday_preview=1" : "/today"),
  getCoverPlan: () => get<CoverPlanResponse>("/today/cover-plan"),
  // G169: no frontend caller left after ThisMonthStrip (Home's "Last month"
  // strip) was removed as a duplicate of the month-closed card. Kept because
  // Penny (backend/app/services/companion.py, penny_tools.py) and the MCP
  // connector still read GET /needle/summary directly on the backend.
  getNeedleSummary: () => get<NeedleSummary>("/needle/summary"),
  getCardsStory: (which: "current" | "last" = "current") => get<CardsStory>(`/cards/story?which=${which}`),

  // Card terms — asked from the user; lookups only prefill a representative rate
  getCardTerms: () => get<CardTermsList>("/card-terms"),
  /** Reads a document into a proposal only. It deliberately does not invalidate money caches. */
  extractCardOffers: async (file: File, password?: string, signal?: AbortSignal): Promise<CardOffersExtraction> => {
    const form = new FormData();
    form.append("file", file);
    if (password) form.append("password", password);
    if (signal?.aborted) throw new Error("The request was cancelled.");
    const controller = new AbortController();
    const abort = () => controller.abort();
    signal?.addEventListener("abort", abort, { once: true });
    if (signal?.aborted) {
      signal.removeEventListener("abort", abort);
      throw new Error("The request was cancelled.");
    }
    const timer = setTimeout(() => controller.abort(), 150_000);
    let response: Response;
    try {
      try {
        response = await fetch(`${API_BASE}/card-terms/extract`, {
          method: "POST",
          headers: authHeaders(),
          body: form,
          signal: controller.signal,
        });
      } catch (error: unknown) {
        if (error instanceof DOMException && error.name === "AbortError") {
          throw new Error("The request timed out or was cancelled. Try a smaller or clearer copy.");
        }
        const message = error instanceof Error ? error.message : String(error);
        throw new Error(`Network error: ${message}`);
      }
      return await toJson<CardOffersExtraction>(response);
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort", abort);
    }
  },
  /** Confirmation is a normal scoped save, so the shared fetch invalidates money caches on success. */
  confirmCardOffers: (accountId: string, body: CardOffersConfirmBody) =>
    post<{ status: string; terms: CardTerms; warnings: string[] }>(
      `/card-terms/${encodeURIComponent(accountId)}/offers/confirm`, body,
    ),
  lookupCardTerms: (accountId: string) =>
    post<CardTermsLookup>(`/card-terms/${encodeURIComponent(accountId)}/lookup`),
  getCardPayerPayments: (accountId: string, payerId: string) =>
    get<{ status: string; payments: CardPayerPayment[] }>(
      `/card-terms/${encodeURIComponent(accountId)}/recent-payments?payer_id=${encodeURIComponent(payerId)}`,
    ),
  getCardPaymentAccounts: (accountId: string) =>
    get<{ status: string; accounts: CardPaymentAccount[] }>(`/card-terms/${encodeURIComponent(accountId)}/payment-accounts`),
  getCardPaymentHistory: (accountId: string, body: { payer_id: string; query?: string; offset?: number }) =>
    post<CardPaymentHistory>(`/card-terms/${encodeURIComponent(accountId)}/payment-history`, body),
  previewCardPaymentMatch: (accountId: string, body: { payer_id: string; rule: CardPaymentMatch | null }) =>
    post<CardPaymentMatchPreview>(`/card-terms/${encodeURIComponent(accountId)}/payment-match-preview`, body),
  saveCardPayment: (accountId: string, body: CardPaymentSaveBody) =>
    post<{ status: string; terms: CardTerms } & ForecastMutationReceipt>(`/card-terms/${encodeURIComponent(accountId)}/payment`, body),
  saveCardStatementAmount: (accountId: string, amount: number, statementClose?: string) =>
    post<{ status: string; terms: CardTerms } & ForecastMutationReceipt>(`/card-terms/${encodeURIComponent(accountId)}/statement-amount`, { amount, ...(statementClose ? { statement_close: statementClose } : {}) }),
  clearCardStatementAmount: (accountId: string, statementClose?: string) =>
    del<{ status: string; terms: CardTerms | null } & ForecastMutationReceipt>(`/card-terms/${encodeURIComponent(accountId)}/statement-amount${statementClose ? `?statement_close=${encodeURIComponent(statementClose)}` : ""}`),
  saveCardRates: (accountId: string, body: CardRatesSaveBody) =>
    post<{ status: string; terms: CardTerms } & ForecastMutationReceipt>(`/card-terms/${encodeURIComponent(accountId)}/rates`, body),
  saveCardTerms: (accountId: string, body: CardTermsSaveBody) =>
    post<{ status: string; terms: CardTerms } & ForecastMutationReceipt>(`/card-terms/${encodeURIComponent(accountId)}`, body),
  getCycleStory: (which: "current" | "last", preview?: boolean, persona?: string) =>
    get<CycleStory>(
      persona
        ? `/cycle/story?which=${which}&persona=${encodeURIComponent(persona)}`
        : `/cycle/story?which=${which}${preview ? "&preview_close=1" : ""}`
    ),

  dismissTodayItem: (item_id: string) =>
    post<{ ok: boolean }>("/today/dismiss", { item_id }),

  // Planned one-off expenses
  addPlanned: (params: { name: string; amount: number; date: string; account_id?: string }) =>
    post<{ planned: PlannedExpense; impact: PlannedImpact }>("/planned", params),
  getPlanned: () => get<PlannedExpense[]>("/planned"),
  deletePlanned: (id: string) =>
    fetch(`${API_BASE}/planned/${encodeURIComponent(id)}`, { method: "DELETE", headers: authHeaders() }).then((r) => toJson<{ ok: boolean }>(r)),
  updatePlanned: (id: string, patch: { name?: string; amount?: number; date?: string; account_id?: string | null }) =>
    fetch(`${API_BASE}/planned/${encodeURIComponent(id)}`, { method: "PATCH", headers: { ...authHeaders(), "Content-Type": "application/json" }, body: JSON.stringify(patch) }).then(r => { reportIfUnauthorized(r); if (!r.ok) throw new Error("patch failed"); return r.json(); }) as Promise<PlannedExpense>,

  createCheckpoint: (ref: string, aim_amount?: number) =>
    post<Checkpoint>("/checkpoints", aim_amount == null ? { ref } : { ref, aim_amount }),
  listCheckpoints: () => get<{ checkpoints: ActiveAim[] }>("/checkpoints"),
  completedCheckpoints: () => get<{ checkpoints: CompletedAim[] }>("/checkpoints/history?limit=12"),
  checkpointEvidence: (id: string) => get<AimEvidence>(`/checkpoints/${encodeURIComponent(id)}/evidence`),
  mirrorPaymentRecords: () => get<MirrorPaymentRecords>("/mirror/payment-records"),
  cancelCheckpoint: (id: string) =>
    fetch(`${API_BASE}/checkpoints/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ ok: boolean }>(r)),
  // G242: edit an active aim's amount; remove is cancelCheckpoint.
  updateCheckpoint: (id: string, aim_amount: number) =>
    fetch(`${API_BASE}/checkpoints/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { ...authHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify({ aim_amount }),
    }).then((r) => toJson<Checkpoint>(r)),
  aimNudge: () => get<{ nudge: AimNudge | null }>("/checkpoints/nudge"),
  dismissAimNudge: (id: string) =>
    post<{ ok: boolean }>(`/checkpoints/${encodeURIComponent(id)}/nudge-dismiss`, {}),
  recordTrendIntent: (category: string, answer: "one_off" | "new_normal") =>
    post<{ ok: boolean }>("/trends/intent", { category, answer }),
  // ── Spend card lifecycle — the consent sheet's pre-file preview, and the
  // undo path for a filed "new normal" intent. Both additive/new; a backend
  // that hasn't shipped them yet 404s, which the callers handle gracefully
  // (IntentConsentSheet falls back to a generic line; SpendPage's undo
  // restores local state and shows an inline error). ─────────────────────
  intentPreview: (category: string) =>
    post<{ title: string; lines: string[] }>("/spend/intent-preview", { category }),
  deleteIntent: (category: string) =>
    fetch(`${API_BASE}/spend/intent/${encodeURIComponent(category)}`, {
      method: "DELETE",
      headers: authHeaders(),
    }).then((r) => toJson<{ ok: boolean }>(r)),

  // Private go-live readiness board (/ops/go-live) — owner-only, reads and
  // writes TODO.md and the compliance doc straight from the repo through
  // backend/app/services/backlog.py; see backend/app/routers/ops.py. Every
  // write returns the full refreshed GET payload plus `committed` so the
  // page re-renders from truth instead of guessing at the new state.
  getGoLive: () => get<GoLiveResponse>("/ops/go-live"),
  getOpsHealth: () => get<OpsHealth>("/ops/health"),
  getOpsRecentWebhooks: () => get<OpsRecentWebhooks>("/ops/webhooks/recent"),
  getOpsCollector: (name: string) => get<OpsCollector>(`/ops/health/collectors/${encodeURIComponent(name)}`),
  getOpsTrends: () => get<OpsTrends>("/ops/health/trends"),
  getOpsAlerts: () => get<OpsAlerts>("/ops/health/alerts"),
  getOpsSettings: () => get<{ settings: OpsSetting[] }>("/ops/settings"),
  putOpsSetting: async (key: string, value: boolean | number | string, confirm = false): Promise<OpsSetting> => {
    const res = await fetch(`${API_BASE}/ops/settings/${encodeURIComponent(key)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...authHeaders() },
      body: JSON.stringify({ value, confirm }),
    });
    if (!res.ok) {
      reportIfUnauthorized(res);
      throw await apiErrorFromResponse(res);
    }
    return res.json();
  },
  clearOpsSetting: (key: string) => del<OpsSetting>(`/ops/settings/${encodeURIComponent(key)}`),
  sendOpsTestAlert: () => post<OpsAlertTest>("/ops/health/alerts/test"),
  reconcileFinexerEvents: () => post<OpsFinexerEventsRun>("/ops/health/finexer-events/reconcile"),
  getOpsLlmUsage: () => get<OpsLlmUsage>("/admin/llm-usage"),
  getOpsSyncStats: () => get<OpsSyncStats>("/admin/sync-stats"),
  goLiveItemAction: (itemId: string, body: GoLiveItemAction) =>
    post<GoLiveActionResponse>(`/ops/go-live/items/${encodeURIComponent(itemId)}`, body),
  goLiveQuestionStatus: (q: string, status: GoLiveQuestion["status"]) =>
    post<GoLiveActionResponse>(`/ops/go-live/questions/${encodeURIComponent(q)}`, { status }),

  // E12: People page, owner session only (bot credentials and scoped tokens 403).
  getOpsPeople: (cursor?: string) =>
    get<OpsPeopleResponse>(`/ops/people${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""}`),
  inviteOpsPerson: (email: string) => post<{ ok: boolean }>("/ops/people/invite", { email }),
  allowOpsPerson: (id: string) => post<{ ok: boolean }>(`/ops/people/${encodeURIComponent(id)}/allow`),
  getOpsBackfillPreview: () => get<{ count: number }>("/ops/people/backfill"),
  applyOpsBackfill: (confirm: string) => post<{ ok: boolean; added: number }>("/ops/people/backfill", { confirm }),
  revokeOpsPerson: (id: string) => post<{ ok: boolean }>(`/ops/people/${encodeURIComponent(id)}/revoke`),
  restoreOpsPerson: (id: string) => post<{ ok: boolean }>(`/ops/people/${encodeURIComponent(id)}/restore`),
  getOpsPersonSubscription: (id: string) =>
    get<OpsSubscription>(`/ops/people/${encodeURIComponent(id)}/subscription`),
  setOpsPersonTier: (id: string, body: { tier: string; confirm: string; reason: string; expires_at?: string }) =>
    post<{ ok: boolean }>(`/ops/people/${encodeURIComponent(id)}/subscription/set-tier`, body),
  grantOpsPersonPack: (id: string, body: { pack_id: string; confirm: string; reason: string }) =>
    post<{ ok: boolean }>(`/ops/people/${encodeURIComponent(id)}/subscription/topup`, body),
  resetOpsPersonTrial: (id: string, body: { confirm: string; reason: string }) =>
    post<{ ok: boolean }>(`/ops/people/${encodeURIComponent(id)}/subscription/reset-trial`, body),
  cancelOpsPersonGrant: (id: string, body: { reason: string }) =>
    post<{ ok: boolean }>(`/ops/people/${encodeURIComponent(id)}/subscription/cancel-grant`, body),
  eraseOpsPerson: (id: string, confirmEmail: string) =>
    post<{ ok: boolean; removed: Record<string, number> }>(`/ops/people/${encodeURIComponent(id)}/erase`, {
      confirm_email: confirmEmail,
    }),

  // B20: admin broadcasts — bot-or-owner only on the backend; from this
  // browser client that always means the owner's own session. Preview
  // resolves the audience and freezes it (never sends); send is the
  // separate, explicit confirm step. See backend/app/services/broadcast.py.
  previewBroadcast: (body: { title: string; body: string; url?: string; audience: BroadcastAudience }) =>
    post<BroadcastRecord>("/admin/broadcast/preview", body),
  sendBroadcast: (broadcastId: string, dryRun: boolean) =>
    post<BroadcastRecord>(`/admin/broadcast/${encodeURIComponent(broadcastId)}/send`, { dry_run: dryRun }),
  listBroadcasts: () => get<{ broadcasts: BroadcastRecord[] }>("/admin/broadcast"),

  // The in-app-card half of a sent broadcast — any signed-in user, scoped
  // to their own unread offers.
  listOffers: () => get<{ offers: OfferCardData[] }>("/offers"),
  dismissOffer: (id: string) => post<{ ok: boolean }>(`/offers/${encodeURIComponent(id)}/dismiss`),
};

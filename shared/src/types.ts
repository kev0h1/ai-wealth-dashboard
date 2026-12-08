// Canonical types shared between the web and mobile apps.
// The API clients in each app import from here.

export interface Account {
  id: string;
  name: string;
  type: string;
  subtype?: string;
  balance: number;
  currency: string;
  provider: string;
  provider_id?: string;
  status: string;
  account_number?: string;
  sort_code?: string;
  /** Joins this account to a `Connection` from GET /connections (A113). Empty
   *  string or absent for statement uploads, manual accounts and other
   *  sources that carry no live bank consent. */
  connection_id?: string;
  manual?: boolean;
  /** Whether the settled cover-plan source finder can consider this account. */
  cover_source_eligible?: boolean;
  logo_url?: string;
  bg_colors?: string[];
  apr?: number | null;
  source?: "truelayer" | "finexer" | string;
  /** B45: bank-synced account on a plan without open banking. Readable
   *  history, no longer syncing; resubscribing resumes it. */
  paused?: boolean;
  /** G231: false when the user chose not to count this account towards Safe
   *  to Spend. Absent or true means counted. Balances still show either way. */
  include_in_safe_to_spend?: boolean;
  /** A192: false when the account does not count towards Left to spend for any
   *  reason, the user's own choice above or an ended bank connection (status
   *  expired). Derived by the API. Filter on this, never on the raw flag. */
  counted_in_left_to_spend?: boolean;
  /** A175: when the last successful transaction sync for this account
   *  finished (ISO, UTC) and how many rows the bank returned in it. Absent or
   *  null on older rows, offline accounts and statements. */
  transactions_synced_at?: string | null;
  transactions_last_count?: number | null;
  /** A176: the bank's own as-of time for this account's data (Finexer's sync
   *  object synced_to, ISO UTC). Absent or null where not reported. */
  bank_synced_to?: string | null;
  /** A179: when the bank's once-an-hour rule next allows a refresh of this
   *  account (ISO UTC). Absent or null when one is allowed now. */
  bank_next_refresh_at?: string | null;
  /** A186: the bank is not expected to share transactions for this account
   *  (a pot, or a kind the provider does not cover); the balance still updates. */
  balance_only?: boolean | null;
  balance_only_reason?: string | null;
  /** A181: Finexer's raw account class (current, savings, credit_card,
   *  charge_card, emoney, loan, mortgage, ...) and holder type (personal,
   *  business, unknown), as returned. `class_unknown` is true when the class
   *  was not recognised and the account fell back to a current account. */
  finexer_class?: string | null;
  finexer_type?: string | null;
  class_unknown?: boolean | null;
  /** A181: a card's credit limit as the bank reports it (Finexer
   *  overdraft.limit with type credit). Absent or null when not reported. */
  credit_limit?: number | null;
  /** A181: the bank's own available figure and, on a current account, its
   *  overdraft limit and type. For display only, never counted as cash. */
  available?: number | null;
  overdraft_limit?: number | null;
  overdraft_type?: string | null;
}

/** One live bank connection/consent, from GET /connections
 * (backend/app/routers/accounts.py:list_connections). `provider` here is the
 * data source ("truelayer" | "finexer"), not the bank's display name — join
 * to `Account.connection_id` to find which accounts and which bank a
 * connection belongs to. `expires_at` is the bank consent's own expiry
 * (nullable: some connections never recorded one), used by A113 to make the
 * Terms/Privacy v1.1 promise "the Service shows when your current consent
 * ends" actually true. */
export interface Connection {
  connection_id: string;
  provider: "truelayer" | "finexer" | string;
  status: string;
  expires_at: string | null;
  accounts: number;
  /** Finexer only: the bank id the consent was made for (A182). */
  provider_id?: string | null;
  /** A182: the 90-day reconfirmation. Absent for TrueLayer connections. */
  renewed_at?: string | null;
  next_reconfirm_by?: string | null;
  /** True inside the prompt window before the due day, and after it until reconfirmed. */
  reconfirm_prompt?: boolean;
  /** YYYY-MM-DD: the history start we asked the bank for. Its own maximum applies. */
  history_requested_from?: string | null;
  /** A182: one plain sentence for the reconnect banner when the bank failed or ended the consent. */
  failure_reason?: string | null;
}

export type ManualAccountType = "savings" | "current" | "credit_card";

export interface ManualAccount {
  id: string;
  name: string;
  balance: number;
  account_type: ManualAccountType;
  updated_at: string | null;
}

export type RuleMatchType = "description_contains" | "description_equals" | "category";
export type RuleMatchField = "description" | "merchant";
export type RuleSign = "same" | "opposite";

export interface ManualAccountRule {
  id: string;
  name: string;
  target_account_id: string;
  target_account_name: string | null;
  match_type: RuleMatchType;
  match_value: string;
  sign: RuleSign;
  active: boolean;
  /** Optional account scope — null/absent means "any account". */
  source_account_id?: string | null;
  source_account_name?: string | null;
  /** Which single field an equals rule compares. Null for contains/category rules. */
  match_field?: RuleMatchField | null;
  /** Null/absent = matches all history (every rule created before roll-forward existed). */
  applies_from?: string | null;
}

export interface Transaction {
  id: string;
  account_id: string;
  date: string;
  /** Bank posting date remains in date. Activity date is for list display only. */
  activity_date?: string | null;
  /** Provisional bank activity, kept separate from booked totals and editing. */
  is_pending?: boolean | null;
  amount: number;
  currency: string;
  description: string;
  merchant_name?: string;
  category?: string;
  custom_category?: string | null;
  transaction_type: "debit" | "credit";
  planned?: boolean;
  /** A194: the bank's rail code from Finexer (DD, CR, BP, FP, STO, FT, and whatever else a bank sends). Absent when the bank sent none. */
  bank_code?: string | null;
  /** A194: "booked" or "pending" as the bank reported it. Absent on rows synced before A194. */
  status?: string | null;
  /** G268: this row's signed contribution to spending under the one
   *  definition (backend app/services/spending.py): +payment, -refund, 0 for
   *  income, movement, own-account moves and foreign-currency rows. Only the
   *  all-transactions route stamps it. */
  spend_amount?: number | null;
}

export interface KPIs {
  net_worth: number;
  cash: number;
  runway: number;
  investments: number;
  pensions: number;
  last_updated: string | null;
}

export interface Insight {
  id: string;
  title: string;
  impact: number;
  confidence: number;
  rationale: string;
  action: string;
  category: string;
}

export interface SavingsInsight {
  id: string;
  category: string;
  /** Visible transaction category this insight can safely annotate in the
   * Spend breakdown. null when there is no reliable one-to-one category
   * (for example, a mortgage identified by merchant rather than category). */
  app_category?: string | null;
  icon: string;
  label: string;
  title: string;
  body: string;
  pinned: boolean;
  is_new: boolean;
  refreshed_at: string | null;
  triggered_by: {
    merchant_key: string;
    display_name: string;
    monthly_amount: number;
    occurrences: number;
    /** True when `monthly_amount` is the recurring engine's own per-series
     *  figure (exact, matches the card's title/body), false when it's a
     *  plain window average over ad-hoc spend (honest but approximate —
     *  render with a "~" hedge). Optional so a client running against an
     *  older backend degrades to treating it as approximate. */
    is_recurring?: boolean;
    /** G315: the user's own latest payment, for the regulated-category fact. */
    last_date?: string;
    last_amount?: number;
    /** G315: true when the name is a plain noun ("your mortgage lender") because
     *  the lender is not a known brand. */
    generic?: boolean;
  }[];
  /** G315 (c): the user's own figure as one plain sentence ("You pay about £61 a
   *  month for mobile"), the same sentence as `title`. Server-composed, rendered
   *  verbatim. Optional so a client running against an older backend falls back. */
  lead_line?: string | null;
  user_context: Record<string, string> | null;
  has_workflow: boolean;
  /** In-app route showing the user's own spend for this category (primary action) */
  app_route?: string | null;
  /** Why a dismissed insight came back to the spotlight (null = normal show) */
  return_reason?: string | null;
  /** Parsed contract/deal end date from user context */
  deadline_at?: string | null;
  /** Server-composed fact line for the "verified" state, e.g. "Payments to
   *  Nandos stopped." G283: no pounds figure and no claim of money saved ever
   *  reaches a client; the stored amount stays server-side. Render verbatim.
   *  null unless `state` is "verified". */
  stopped_line?: string | null;
  /** True when the triggering merchant went silent but the insight's whole
   *  spend category never net'd down — the money most likely moved to a
   *  different merchant in the same category. Render neutrally, no
   *  celebration styling, no green. */
  substituted?: boolean;
  substituted_merchant?: string | null;
  /** Server-composed neutral sentence for the `substituted` state, e.g.
   *  "Payments to Nandos stopped, and Eating Out overall hasn't moved."
   *  Render verbatim. null unless
   *  `substituted` is true. */
  substituted_line?: string | null;
  /** A dated-promotion claim's own stated expiry, when the generated body
   *  named a specific time-bound offer. When it's SOONER than the default
   *  weekly TTL it governs `content_valid_until` below (see
   *  `_compute_content_valid_until` in savings_insights.py), otherwise the
   *  default TTL governs and this is informational only. null when no
   *  dated claim was made. Nulled alongside title/body
   *  whenever `state` is not "fresh". */
  claim_valid_until?: string | null;
  /** OWNER DECISION (2026-09-01, reversing the live "Find me alternatives"
   *  pull model on cost grounds): every category is researched weekly by
   *  the app now (POST /savings-insights/{id}/research is retired), and
   *  every researched entry carries this displayed expiry,
   *  min(claim_valid_until, researched_at + 7 days). Nulled alongside
   *  title/body whenever `state` is not "fresh" (content
   *  has aged past it, or was never researched at all). */
  content_valid_until?: string | null;
  /** Server-composed Zone 2 expiry sentence, house-style-consistent (same
   *  pattern as `stopped_line`/`substituted_line`): "Valid until
   *  Mon 8 Sep" when a real, sooner claim_valid_until governs, else
   *  "Refreshes weekly, researched 2d ago" for generic content on the
   *  default TTL. Render verbatim. null unless `state` is "fresh". */
  expiry_line?: string | null;
  /** B44: "Tips may be out of date". Set only while `state` is "stale"
   *  (research is failing and the previous tip is being kept). Render
   *  verbatim, quietly. */
  stale_note?: string | null;
  /** When the title/body above were last actually
   *  researched (web search + LLM), for the always-visible research-age
   *  stamp. null once content has aged past `content_valid_until` or was
   *  never researched (state is not "fresh" in both cases). */
  researched_at?: string | null;
  /** STRUCTURAL FIX (Insights honesty review, owner phone report
   *  2026-09-01: "some have data some do not and it ruins the credibility
   *  of this page") — the single, exhaustive, mutually-exclusive state this
   *  insight is in, derived server-side (see `_derive_insight_state` in
   *  backend/app/routers/savings_insights.py). Every render decision on
   *  this card (banner vs. no banner, compact row vs. full card, content
   *  vs. "checking back soon") should switch on THIS field.
   *    verified    - a genuine, bank-confirmed saving
   *    substituted - the triggering spend stopped, but the whole category
   *                  didn't net down, honestly NOT a saving
   *    fresh       - researched content (title/body) is
   *                  current (now < content_valid_until) and safe to
   *                  render, every category alike (owner decision
   *                  2026-09-01 retired the push/pull cadence split)
   *    stale       - B44: the research provider is failing, so the last
   *                  good title/body is kept visible past its TTL with
   *                  `stale_note` instead of blanking (never for a dated
   *                  deal whose own deadline has passed)
   *    quiet       - no current research, compact row, no tap affordance.
   *                  The normal between-weekly-refresh state now, not a
   *                  first-run-only or pull-only case (folds the old
   *                  `push_stale` state into this one)
   *  Optional so a client running against an older backend that doesn't
   *  send this field degrades gracefully. */
  state?: "verified" | "substituted" | "fresh" | "stale" | "quiet";
  /** Which "money shape" job (see MoneyShape below) this insight's category
   *  lives under, for the Insights tab's job-grouped tip list. "moved" and
   *  "left" are never assigned to an insight (nothing to save on money
   *  already moved to savings or already left over), so this is narrower
   *  than MoneyShapeJob["id"]. Optional/nullable so a client running
   *  against an older backend, or an insight whose category doesn't map
   *  cleanly to a job, degrades to the "Other" group. */
  job?: "fixed" | "free" | null;
}

// ── Money shape (GET /money-shape) ──────────────────────────────────────
// Owner brief 2026-09-02: money has a few jobs, and the proportion between
// them matters more than any line item — describe the user's own shape,
// never grade it (BEHAVIOURS.md's "The Mirror Is Not A Score" named rule,
// same discipline applied here). Backs the Insights tab's redesigned hero
// (MoneyShapeHero), "What works for you" evidence card (WhatWorksCard) and
// the per-job grouping of the existing savings-insight tip cards below
// them — see app/insights/InsightsPage.tsx's SavingsInsightsSection.

export interface MoneyShapeJob {
  id: "fixed" | "moved" | "free" | "left";
  label: string;
  amount: number;
  /** Shares of outgoings when overspent, otherwise take-home. Not the
   * income-based percentage used by a reference comparison. */
  share: number;
  /** Signed category totals from this exact period (or mean per period
   * for an average). A null category is an explicit unlabelled movement
   * or rounding remainder, never an invented merchant. */
  drivers?: { category: string | null; amount: number }[];
  /** Effective spend categories behind this job this period — drives the
   *  Insights hero's "tap a job to see the transactions behind it" link
   *  (MoneyShapeHero: /transactions?categories=...&from=...&to=...&label=...).
   *  Present on every job the backend sends (including "moved", listing
   *  its movement-kind categories only, e.g. Savings/Investment — no
   *  longer Penny-only), but MAY BE EMPTY when nothing genuinely applies
   *  that period; an empty array is not "no filter", so MoneyShapeHero
   *  falls back to a generic per-job destination rather than link with an
   *  empty filter (see its JOB_HREF fallback). Optional/absent only on an
   *  older backend that predates this field entirely, which falls back
   *  the same way. The overspent "left"/"Beyond take-home" row is a
   *  separate case that ignores this field regardless — see MoneyShapeHero's
   *  `jobHref`. */
  categories?: string[];
  /** "credit" on the "left" job (it's what came IN, not a spend category)
   *  and "debit" on fixed/free/moved. MoneyShapeHero appends it to the
   *  transactions link verbatim whenever present, never hardcodes it.
   *  Optional so an older backend without this field still degrades
   *  gracefully (link just omits `txn_type`, unfiltered by direction).
   *  The overspent "left"/"Beyond take-home" row is a separate case that
   *  hardcodes "debit" itself regardless of this field — see
   *  MoneyShapeHero's `jobHref`. */
  txn_type?: "credit" | "debit";
}

export interface MoneyShapePeriod {
  start: string;
  end: string;
  /** Human-readable range, e.g. "28 Jul to 27 Aug" — render verbatim. */
  label: string;
}

export interface MoneyShapeTrend {
  /** Oldest to newest, one label per pay period. */
  periods: string[];
  fixed: number[];
  moved: number[];
  free: number[];
  left: number[];
}

export interface MoneyShapeEvidenceRow {
  period: string;
  flag: "hit" | "miss";
  /** Signed — negative means the period ended short, render with the −£
   *  currency minus (see formatCash-style helpers), never a plain hyphen. */
  left_over: number;
}

export interface MoneyShapeTrait {
  id: string;
  title: string;
  /** null when the user hasn't made a keep/change call on this trait in
   *  their Mirror yet — see WhatWorksCard's "choose keep or change to
   *  unlock a proposal" line for that state. */
  choice: "keep" | "change" | null;
}

export interface MoneyShapeProposal {
  headline: string;
  body: string;
  /** Question to hand Penny verbatim when the user taps "Propose in
   *  Planning" — never move money without this round-tripping through a
   *  consent-gated Penny turn first. */
  penny_ask: string;
}

export interface MoneyShapeWhatWorks {
  state: "ok" | "thin" | "no_pattern";
  periods_available: number;
  periods_needed: number;
  pattern_id: "early_saving" | "calm_start" | null;
  headline: string;
  /** Chip copy for the evidence rows below — null whenever there are no
   *  rows to label (thin/no_pattern). */
  flag_labels: { hit: string; miss: string } | null;
  evidence: MoneyShapeEvidenceRow[];
  trait: MoneyShapeTrait | null;
  /** Consent-gated Penny proposal — non-null only when the evidence
   *  supports one AND the user hasn't already made a keep/change call.
   *  Render as a "Propose in Planning" block, never auto-apply. */
  proposal: MoneyShapeProposal | null;
}

export interface MoneyShapePeriodEntry {
  start: string;
  end: string;
  /** Human-readable range, e.g. "31 Jul to 27 Aug" — render verbatim
   *  (matches MoneyShapePeriod.label's own convention). */
  label: string;
  take_home: number;
  overspent: number;
  /** G269: everything that went out this period (fixed + moved + free).
   *  Optional: absent on a payload from before the field existed. */
  total_out?: number;
  /** Actual cash that was deliberately left out of spending totals. Signed
   * net, and still included in total_out so Left never inflates. */
  not_counted?: number;
  not_counted_share?: number;
  /** G269: max(0, total_out - take_home), what went out past what came in. */
  beyond?: number;
  /** G269: where the overshoot plausibly came from, only when the period's
   *  own flows cover it; null when unknown (never guessed). */
  beyond_source?: "cards" | "savings" | "cards_and_savings" | null;
  /** G269: net growth of credit-card balances / net outflow of savings in the
   *  period, from transactions (0 when none). */
  card_growth?: number;
  savings_drawdown?: number;
  jobs: MoneyShapeJob[];
  /** This period's own server-composed verdict sentence — NOT the same
   *  string as the top-level MoneyShape.verdict except when this is
   *  periods[0] (see money_shape.py's verdict_for, applied per-period
   *  here). Render verbatim via MoneyText. */
  verdict: string | null;
}

export interface MoneyShapeAverageEntry {
  months: 3 | 6 | 12 | 24;
  /** How many real pay periods went into this average — can be less than
   *  `months` worth of periods for a newer account; the honest count to
   *  cite alongside the average, never assumed from `months` alone. */
  period_count: number;
  start: string;
  end: string;
  take_home: number;
  overspent: number;
  /** G269: everything that went out this period (fixed + moved + free).
   *  Optional: absent on a payload from before the field existed. */
  total_out?: number;
  not_counted?: number;
  not_counted_share?: number;
  /** G269: max(0, total_out - take_home), what went out past what came in. */
  beyond?: number;
  /** G269: where the overshoot plausibly came from, only when the period's
   *  own flows cover it; null when unknown (never guessed). */
  beyond_source?: "cards" | "savings" | "cards_and_savings" | null;
  /** G269: net growth of credit-card balances / net outflow of savings in the
   *  period, from transactions (0 when none). */
  card_growth?: number;
  savings_drawdown?: number;
  /** Mean-per-pay-period amounts/shares over the window — already an
   *  average server-side, render with MoneyText exactly like a single
   *  period's jobs, no client-side averaging. */
  jobs: MoneyShapeJob[];
  /** G279: mean flows with net Left and shares on the same net-beyond
   * basis as the bar/reference. Legacy jobs retain mean clamped Left;
   * legacy overspent remains the mean of individual period gaps. */
  net_jobs?: MoneyShapeJob[];
  net_verdict?: string | null;
  /** Server-composed verdict for the averaged window, backend's own
   *  "Over the last {k} pay periods, ..." phrasing — distinct template
   *  from the single-period verdict_for, see money_shape.py. */
  verdict: string | null;
}

export interface MoneyShape {
  /** "thin" = not enough pay-period history yet — render the honest
   *  one-line placeholder, not a zero/empty version of the full shape. */
  status: "ok" | "thin";
  computed_at: string;
  /** null when status is "thin" (no full pay period to report on yet). */
  period: MoneyShapePeriod | null;
  take_home: number;
  /** > 0 when spend exceeded take-home this period — the hero's "Left
   *  over" row becomes "Beyond take-home" for this amount instead (ink
   *  colour, never red — see MoneyShapeHero). 0 in the normal case. */
  overspent: number;
  /** G269: everything that went out this period (fixed + moved + free).
   *  Optional: absent on a payload from before the field existed. */
  total_out?: number;
  not_counted?: number;
  not_counted_share?: number;
  /** G269: max(0, total_out - take_home), what went out past what came in. */
  beyond?: number;
  /** G269: where the overshoot plausibly came from, only when the period's
   *  own flows cover it; null when unknown (never guessed). */
  beyond_source?: "cards" | "savings" | "cards_and_savings" | null;
  /** G269: net growth of credit-card balances / net outflow of savings in the
   *  period, from transactions (0 when none). */
  card_growth?: number;
  savings_drawdown?: number;
  /** null when status is "thin". Four entries (fixed/moved/free/left) when
   *  present; shares sum to 100. */
  jobs: MoneyShapeJob[] | null;
  /** Server-composed verdict sentence, render verbatim via MoneyText. null
   *  when status is "thin". */
  verdict: string | null;
  trend: MoneyShapeTrend;
  /** Server-composed trend sentence, render verbatim, italic. null when
   *  there isn't yet a meaningful multi-period trend to state. */
  trend_line: string | null;
  what_works: MoneyShapeWhatWorks;
  /** Newest-first recent pay periods, one entry per completed period, each
   *  carrying its OWN take_home/overspent/jobs/verdict — the Insights
   *  hero's period picker selects an index into this array and renders
   *  that entry's own figures (see MoneyShapeHero's `currentEntry`), not a
   *  derived slice of `trend`. `trend`/`trend_line` stay independent of
   *  this — the hero only shows `trend_line` at index 0 (see
   *  MoneyShapeHero's `showTrendLine`). Optional/absent on an older
   *  backend predating this field, or a genuinely thin account with
   *  nothing to list yet — the hero then renders exactly as it did before
   *  this field existed (no picker, `period`/`take_home`/`overspent`/
   *  `jobs`/`verdict` above drive everything, as they always have). */
  periods?: MoneyShapePeriodEntry[];
  /** Mean-per-pay-period figures over a fixed set of horizons (whichever
   *  the backend has enough history for — an entry's absence for a given
   *  `months` means not enough periods yet, not a zero average). Selected
   *  via the same picker as `periods`, in its own sheet section. Optional/
   *  absent the same way `periods` is. */
  averages?: MoneyShapeAverageEntry[];
}

export interface WorkflowStep {
  id: string;
  label: string;
  type: "text" | "number" | "currency" | "select";
  options?: string[];
  placeholder?: string;
  unit?: string;
}

export interface WorkflowDef {
  cta: string;
  steps: WorkflowStep[];
}

export interface ChallengeProgress {
  actual_so_far: number;
  target: number;
  pct_used: number;
  on_track: boolean;
  time_left: string;
}

export interface Challenge {
  id: string;
  tier: "easy" | "medium" | "stretch" | "budget";
  cadence: "daily" | "weekly";
  title: string;
  category: string;
  baseline: number;
  target: number;
  reduction_pct: number;
  currency: string;
  xp_reward: number;
  period_start: string;
  period_end: string;
  status: "active" | "completed" | "failed";
  actual: number | null;
  progress?: ChallengeProgress;
}

export interface ChallengesData {
  stats: {
    total_xp: number;
    level: number;
    xp_in_level: number;
    xp_per_level: number;
    streak: number;
    completed: number;
    failed: number;
  };
  challenges: Challenge[];
  budget_challenges: Challenge[];
  history: Challenge[];
}

export interface InvestmentAccount {
  id: string;
  provider: string;
  account_type: string;
  account_reference: string;
  currency: string;
  total_value: number;
  statement_date: string | null;
  last_refreshed: string | null;
  updated_at: string;
  added_since: number;
  notes_since: number;
  /** G278: money paid in since the statement (contract notes, a fee-driven sale excluded). */
  paid_in_since?: number;
  /** G278: the latest statement was read by the period parser, so fees can be recognised. */
  has_statement_periods?: boolean;
  display_value: number;
  /** G333: the newest price date behind the value (ISO date), the oldest, and whether any price is an estimate. */
  prices_as_of?: string | null;
  prices_oldest?: string | null;
  price_confidence?: "low" | "normal";
}

export interface InvestmentNote {
  id: string;
  trade_date: string;
  kind: "purchase" | "sale" | "fee";
  /** G278: a fee-driven sale; shown as a fee, not a purchase or a sale. */
  is_fee?: boolean;
  amount: number;  // signed: + purchase, - sale
  fund_name: string;
  units: number | null;
  price_per_unit: number | null;
  reference: string | null;
  superseded: boolean;
}

export interface InvestmentHolding {
  id: string;
  name: string;
  isin: string | null;
  type: string;
  units: number | null;
  price_per_unit: number | null;
  statement_value: number;
  current_price: number | null;
  current_value: number | null;
  last_refreshed: string | null;
  /** G270: the day the shared instrument price is for (YYYY-MM-DD). */
  price_date: string | null;
  /** G270: where the price came from, e.g. "web_search". */
  price_source: string | null;
  /** G270: "high" | "medium" | "low". */
  price_confidence: string | null;
  /** G278: a fund that exists only through contract notes (no statement row). */
  from_contract_notes?: boolean;
}

export interface BudgetItem {
  category: string;
  monthly_limit: number;
}

export interface DebtAccount {
  account_id: string;
  name: string;
  provider: string;
  balance: number;
  apr: number | null;
  monthly_interest: number;
}

export interface DebtRecommendation {
  category: string;
  monthly_spend: number;
  cut_25pct_saves: number;
  cut_50pct_saves: number;
}

export interface DebtInsights {
  total_debt: number;
  accounts: DebtAccount[];
  monthly_income: number;
  monthly_spending: number;
  monthly_surplus: number;
  monthly_debt_payment: number;
  payment_needed_12mo: number;
  gap_to_12mo: number;
  months_at_current_rate: number;
  weighted_apr: number;
  category_spending: Record<string, number>;
  recommendations: DebtRecommendation[];
  recent_discretionary: {
    id: string;
    description: string;
    amount: number;
    date: string;
    category: string;
  }[];
}

export interface BurndownPoint {
  month: string;
  actual: number | null;
  target: number | null;
  projected: number | null;
}

export interface DebtBurndown {
  burndown: BurndownPoint[];
  current_debt: number;
  target_months: number;
  target_date: string;
  monthly_payment_needed: number;
  currency: string;
  total_interest_target: number;
  total_interest_projected: number;
  weighted_apr: number;
  strategy: string;
  has_rates: boolean;
  start_date: string;
}

export interface UserPreferences {
  hide_net_worth: boolean;
  pay_split_reference?: "50-30-20" | "conscious" | "first";
  open_last_chat?: boolean;
  show_tips?: boolean;
  dark_mode?: boolean;
  pay_period_config?: unknown;
}

export interface CategoryRule {
  id: string;
  description: string;
  pattern: string;
  category: string;
  created_at: string;
}

export interface BillLabel {
  merchant_key: string;
  display_name: string;
  category: string;
  icon: string;
  label: string;
  is_skip: boolean;
}

export type SubscriptionTier = "statements" | "lite" | "standard" | "plus";

export interface SubscriptionLimits {
  open_banking: boolean;
  max_banks: number | null;
  max_accounts: number | null;
  refresh: string;
  penny_messages_per_month: number | null;
  mcp_tool_calls_per_month: number | null;
  history_days: number | null;
  statement_uploads_per_month: number | null;
}

/** @deprecated single-pack shape, kept for one release alongside `topups`
 *  below (backend PENNY_TOPUP alias, see core/subscription.py). Read
 *  `topups` instead. */
export interface SubscriptionTopup {
  messages: number;
  price_gbp: number;
}

/** One of the three Penny top-up packs (B11,
 *  docs/pricing/tiering-unit-economics-mcp-2026-09.md section 9): good,
 *  better, best. `badge` is the small label on the medium/large rows
 *  ("Most popular" / "Best value"), null on the small pack. Packs last 90
 *  days from purchase and draw down only after the tier's own monthly
 *  allowance is used up — there is no purchase flow yet (billing is B5),
 *  so every row in the sheet still renders "Available soon". */
export interface SubscriptionTopupPack {
  id: string;
  messages: number;
  price_gbp: number;
  badge: string | null;
}

export interface SubscriptionUsage {
  year_month: string;
  penny_messages: number;
  cost_usd: number;
  /** Penny usage ring / resting-composer fields (2026-09-06). Optional so a
   *  client running against an older backend that doesn't send these yet
   *  degrades gracefully (no ring, composer never rests). `penny_limit:
   *  null` means an uncapped tier — render no ring at all, never an empty
   *  or full one. */
  penny_limit?: number | null;
  penny_remaining?: number | null;
  /** ISO date (YYYY-MM-DD) the monthly allowance next resets. */
  penny_resets_on?: string;
  /** Total remaining balance across every currently active (unexpired)
   *  top-up pack, already folded into `penny_limit`. */
  penny_topup_messages?: number;
  /** ISO date (YYYY-MM-DD) the soonest-expiring active pack runs out, or
   *  null with no active packs. */
  penny_topup_expires_soonest?: string | null;
  /** How many packs this user bought THIS calendar month, any source —
   *  MoreMessagesSheet.tsx leads with "Move to Plus" instead of the packs
   *  once this reaches 2. */
  penny_packs_bought_this_month?: number;
}

/** F9's MCP connector call pack — same idea as SubscriptionTopupPack above
 *  but for `/mcp` tool calls rather than Penny messages (`calls`, not
 *  `messages`). Only one exists today (1,000 calls / £2.99), but the
 *  shape stays a list, same as `topups`, in case more are added later.
 *  There is no purchase flow yet (billing is B5), so this row also always
 *  renders "Available soon". */
export interface SubscriptionMcpPack {
  id: string;
  calls: number;
  price_gbp: number;
  badge: string | null;
}

/** F9: this calendar month's MCP connector call allowance, the `mcp_*`
 *  counterpart of `penny_limit`/`penny_remaining` etc. on SubscriptionUsage
 *  above, kept as its own block since ConnectedAssistantsCard.tsx (not the
 *  Penny sheet) is what reads it. `limit`/`remaining` are null for a tier
 *  that would be unlimited (none is today) and 0 for a tier without the
 *  connector at all (Statements/Lite/Standard) — packs never fold into a
 *  0 limit. `pack_calls` is the active-pack balance already folded into
 *  `limit` (do not add it again), reported even at a 0 limit so the UI can
 *  still explain an unused pack. */
export interface SubscriptionMcpAllowance {
  limit: number | null;
  used: number;
  remaining: number | null;
  resets_on: string | null;
  packs: SubscriptionMcpPack[];
  pack_calls: number;
}

/** B22: one billing period's figures for a given tier — the id
 *  (SubscriptionBillingPeriod), display label, months it covers, total
 *  price, the saving in pounds versus paying monthly for that many months
 *  (never negative), and the per-month equivalent. Built server-side by
 *  app.core.subscription.billing_period_detail so this can never drift
 *  from the price table. */
export interface SubscriptionBillingPeriodDetail {
  id: SubscriptionBillingPeriod;
  label: string;
  months: number;
  total: number;
  saving_gbp: number;
  per_month_gbp: number;
}

/** B65/B69: trial entitlement and confirmed renewal are independent. */
export interface SubscriptionRenewalPlan {
  tier: SubscriptionTier;
  billing_period: SubscriptionBillingPeriod | null;
  price_gbp: number;
  source: "purchase" | "store" | "checkout" | "choice" | "default";
}

export interface SubscriptionTrialChoice {
  tier: SubscriptionTier;
  billing_period: SubscriptionBillingPeriod | null;
  price_gbp: number;
  default: boolean;
  effective_at: "now" | "renewal" | "period_end";
  ends_trial?: boolean;
  action?: "cancel_at_period_end";
  max_accounts?: number | null;
  penny_messages_per_month?: number;
  connector?: boolean;
}

export interface SubscriptionTrial {
  active: boolean;
  eligible: boolean;
  tier: SubscriptionTier;
  days_left: number | null;
  ends_at: string | null;
  provider?: "stripe" | "apple" | "google" | null;
  usage: { penny_used: number; penny_limit: number | null; accounts: number } | null;
  renewal_plan?: SubscriptionRenewalPlan;
  choices: SubscriptionTrialChoice[];
  choice: { tier: SubscriptionTier; billing_period: SubscriptionBillingPeriod | null; source?: string } | null;
  reminder_due: boolean;
  reminder_sent_at: string | null;
  /** Request marker only. It never replaces renewal_plan. */
  pending_store_confirmation?: { tier: SubscriptionTier; billing_period: SubscriptionBillingPeriod | null; requested_at: string | null } | null;
}

export interface SubscriptionPlanChoiceResult {
  tier: SubscriptionTier;
  billing_period: SubscriptionBillingPeriod | null;
  effective_at: string | null;
  provider: "stripe" | "apple" | "google";
  pending_store_confirmation?: boolean;
  store_action?: {
    provider: "apple" | "google";
    action: "none" | "crossgrade" | "upgrade" | "manage_subscription" | "cancel_in_store";
    product_id?: string;
    effective_at?: "now" | "renewal";
    ends_trial?: boolean;
  };
}

export interface SubscriptionInfo {
  tier: SubscriptionTier;
  billed_tier?: SubscriptionTier;
  trial?: SubscriptionTrial;
  status: string;
  prices_gbp: Record<string, number>;
  billing_prices_gbp?: Record<string, Record<SubscriptionBillingPeriod, number>>;
  /** B22: per tier, an ordered list of the currently-enabled billing
   *  periods with their full detail (see SubscriptionBillingPeriodDetail).
   *  PlanPicker.tsx drives its period buttons off
   *  `billing_periods[selectedTier]` rather than a local constant, with a
   *  fallback to `billing_prices_gbp` for an older API payload that
   *  doesn't send this field. */
  billing_periods?: Record<string, SubscriptionBillingPeriodDetail[]>;
  /** B22: which of the above periods currently carry the 14-day
   *  introductory trial (Kevin-flippable server-side, see
   *  app.core.subscription.SUBSCRIPTION_TRIAL_PERIODS). */
  trial_periods?: SubscriptionBillingPeriod[];
  trial_days?: number;
  trial_charge_on?: string;
  billing_period?: SubscriptionBillingPeriod | null;
  trial_ends_at?: string | null;
  renews_at?: string | null;
  cancel_at_period_end?: boolean;
  has_paid_subscription?: boolean;
  /** C21: which payment provider's subscription is in force, so the client
   *  can say where to manage it (the Stripe portal, or iOS Settings).
   *  null/absent: no store or Stripe subscription. */
  billing_provider?: "stripe" | "apple" | "google" | null;
  /** C24: a second live Google Play subscription was granted and flagged;
   *  the plan card points at Google Play to cancel one. */
  double_play_subscription?: boolean;
  /** B45: whether Checkout would grant a trial right now (one per person).
   *  null/absent: unknown, fall back to `!has_paid_subscription`. */
  trial_eligible?: boolean | null;
  /** B45: failed payment, access kept until `grace_until`. */
  past_due?: boolean;
  grace_until?: string | null;
  /** B45: length of the failed-payment grace window in days. */
  grace_days?: number;
  /** B45: this plan has no open banking (Statements), so bank sync is paused. */
  open_banking_paused?: boolean;
  /** @deprecated see SubscriptionTopup's own note — use `topups`. */
  topup: SubscriptionTopup;
  topups: SubscriptionTopupPack[];
  limits: SubscriptionLimits;
  usage: SubscriptionUsage;
  /** True once real billing (item B5) is live. False today — DEFAULT_TIER
   *  is "plus", so everyone gets the Plus tier's allowances (including 5000
   *  free MCP calls/month) with no card on file; the frontend uses this
   *  flag rather than hardcoding that as permanent copy. Optional so a
   *  client running against an older backend degrades to not showing the
   *  temporary-state note at all. */
  billing_live?: boolean;
  /** C37: which payment channels are live. `billing_live` above is Stripe web
   *  ONLY; use this (or `billing_live_any`) to decide what a given client can
   *  buy: `stripe_web` on the web, `apple` in the iOS app, `google` in the
   *  Android app. */
  billing_channels?: { stripe_web: boolean; apple: boolean; google: boolean };
  /** C37: any channel in `billing_channels` is live. */
  billing_live_any?: boolean;
  /** C37: where the plan came from. "default" is the server fallback with no
   *  subscription at all, which must never be labelled "Current plan". Null
   *  when the server could not tell. */
  tier_source?: "default" | "free_selected" | "manual" | "stripe" | "apple" | "google" | "unknown" | null;
  /** C37: true when `tier_source` is "default". */
  is_default_tier?: boolean;
  /** E14: when `tier_source` is "manual", the date the hand-made grant ends
   *  (ISO), or null when it has no end. */
  tier_expires_at?: string | null;
  /** F9: this month's MCP connector call allowance. Optional for the same
   *  older-backend reason as `billing_live`. */
  mcp?: SubscriptionMcpAllowance;
  /** F9: same list as `mcp.packs`, duplicated at the top level to mirror
   *  `topups`' own placement. */
  mcp_packs?: SubscriptionMcpPack[];
}

export type SubscriptionBillingPeriod = "monthly" | "three_months" | "six_months" | "annual";

export interface GrowVerdict {
  /** Factual headline, e.g. "You've got ~£240/month spare" */
  headline: string;
  /** e.g. "Your buffer covers ~4 days" */
  sub: string;
}

export interface GrowBuffer {
  current: number;
  target: number;
  pct: number;
  days_covered: number;
  target_months: number;
}

export interface GrowDebt {
  has_debt: boolean;
  total: number;
  all_promo: boolean;
  expensive_total: number;
  /** ISO date of earliest 0% end, or null */
  promo_cliff: string | null;
}

export interface GrowInvest {
  portfolio_value: number;
  has_investments: boolean;
}

/** Owner decision, 2026-08-30: Grow must never lead with "spare to stash"
 *  when the CURRENT pay period is short — the same fact Home's Safe-to-Spend
 *  hero already gives its "Short this pay period, £X to cover" reading
 *  (backend/app/routers/analytics.py's compute_safe_to_spend, state ===
 *  "short"). Additive alongside the unchanged typical-month figures below;
 *  does not touch surplus_monthly or the median engine. */
export interface GrowPeriodGate {
  short: boolean;
  /** £ still needed to cover the current pay period. 0 when not short. */
  to_cover: number;
  /** ISO date of the next payday this gate resolves at, or null when
   *  status wasn't "ok" (e.g. insufficient data). */
  period_end: string | null;
}

export interface GrowLadderStep {
  key: string;
  title: string;
  /** "attention" is a client-only synthetic state: the period-gate rung
   *  prepended above Essentials when period_gate.short (see GrowVariant1.tsx).
   *  It never comes from the API and never enters the done/active/locked
   *  priority chain the backend computes. */
  state: "done" | "active" | "locked" | "attention";
  /** Facts only */
  detail: string;
  /** Generic trade-off phrasing */
  options: string[];
  /** Optional quiet in-app link rendered under the detail ("›" suffix already in label) */
  link?: { label: string; route: string };
}

export interface GrowSurplusLedger {
  income: number;
  spending: number;
  debt_deduction: number;
  debt_deducted: boolean;
  surplus: number;
  n_months: number;
  month_labels: string[];
}

export interface GrowView {
  verdict: GrowVerdict;
  surplus_monthly: number;
  surplus_ledger: GrowSurplusLedger;
  buffer: GrowBuffer;
  debt: GrowDebt;
  invest: GrowInvest;
  ladder: GrowLadderStep[];
  notes: string[];
  period_gate: GrowPeriodGate;
}

// ── Month in Review (cycle story) ──────────────────────────────────────────

export interface CycleStoryPeriod {
  start: string;
  end: string;
  closed: boolean;
  days_elapsed: number;
  days_to_payday: number;
}

/** One row of the cards chapter's per-card breakdown. Amounts are absolute;
 *  direction is carried by the sign of `delta` (positive = balance grew). */
export interface CycleStoryCardBreakdown {
  account_id: string;
  name: string;
  /** Provider/institution key as stored on the account record, e.g. "Barclaycard".
   *  Resolve to a brand key via the app's bankKey()-equivalent before display. */
  provider: string;
  new_spend: number;
  delta: number;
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
    /** Optional: older cached stories computed before this field existed
     *  omit it entirely. Absent means "no per-card rows available", not "no cards". */
    breakdown?: CycleStoryCardBreakdown[];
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

/** G326: one income row the server counted into a Spend period's In figure.
 *  Dated as the bank dated it; `attributed_early` is true when it landed
 *  before the period start but is counted for this period. */
export interface SpendIncomeRow {
  id: string;
  /** YYYY-MM-DD */
  date: string;
  /** Signed like the total: a credit adds, a reversal subtracts. */
  amount: number;
  description: string;
  merchant_name: string;
  category: string;
  account_id: string;
  attributed_early: boolean;
}

/** G326: the ONE period definition behind GET /spend/verdict. The header
 *  label, "Day N of M", In and the income list all read this object. The
 *  newer fields are optional only so a payload cached before they shipped
 *  still parses; the client falls back to its own period math for those. */
export interface SpendPeriod {
  start: string;
  end: string;
  days_elapsed: number;
  days_left: number | null;
  period_days?: number;
  offset: number;
  closed: boolean;
  /** Inclusive day count, end minus start plus one. */
  length_days?: number;
  /** 1-based day of the period that today is (the full length once closed). */
  day_number?: number;
  /** First day of the next period (YYYY-MM-DD). */
  payday?: string;
  /** Server-composed label, for example "25 Sep to 29 Oct". */
  label?: string;
  /** Exactly the rows summed into pills.income. */
  income_rows?: SpendIncomeRow[];
}

"""KPI, insights, and budget pace-profile endpoints."""
from app.services.counted_accounts import connection_ended, is_excluded
from app.services.income_provenance import build_income_evidence, income_history as _income_history
import asyncio
import contextvars
import hashlib
import json
import logging
import re
from calendar import monthrange
from collections import defaultdict, Counter
from datetime import datetime, timedelta, timezone
from datetime import date as _date
from typing import List

logger = logging.getLogger(__name__)

# Persisted response-cache entries outlive deployments. Bump this whenever
# Safe-to-Spend arithmetic or response semantics change so an older payload
# cannot briefly contradict the current Home card after a release.
SAFE_TO_SPEND_CALCULATION_VERSION = 6

import httpx
from fastapi import APIRouter, Depends, HTTPException

from app.core.auth import current_user
from app.core.build import engine_build
from pymongo.errors import DuplicateKeyError
from app.core.config import OPENROUTER_API_KEY, mask_email
from app.core.llm import openrouter_chat
from app.core.models import KPIResponse, Insight
from app.core import timeutil
from app.db.collections import (
    accounts_col, transactions_col, yapily_accounts_col, yapily_transactions_col,
    yapily_consents_col,
    statement_accounts_col, investment_accounts_col,
    statement_transactions_col,
    preferences_col, savings_insights_col, cashflow_cache_col, upcoming_overrides_col,
    upcoming_rules_col, planned_expenses_col, investment_notes_col,
    confirmed_transfer_pairs_col, pending_transactions_col, card_terms_col,
)
from app.services.account_names import display_account_name
from app.services.pay_period import current_period_facts, get_pay_period_for_date, prev_pay_period
from app.services import affected_accounts, response_cache
from app.services import derived_caches as _derived_caches  # E20: bound at import, never first imported while a test patches db_collections (H143)
from app.services.sync_freshness import first_sync_state, last_bank_sync
from app.services.occurrence_overrides import resolve_series_occurrences, resolve_clear_dates, edit_collision_reason, _parse as _ov_parse
from app.services.own_account_transfers import (  # G413: IssuerFallback*: saved decisions under the old merged issuer key still apply
    IssuerFallbackDict, IssuerFallbackSet, saved_key_applies, series_key, repayment_display_name,
    pair_timing_ok, ai_verdict_for,
)  # G403: per-card key for a linked repayment
from app.services.categorisation import series_key as _base_series_key
from app.services.categorisation import (
    has_date_fragment, own_transfer_evidence, user_identity,
    canonical_merchant_key, refine_transfer_target, _byte_desc_key,
    _CHANNEL_CODES,
)
from app.services.account_kinds import is_credit_card_account, is_debt_account
from app.services.spending import try_build_spending_context
from app.services.categories import NOT_INCOME_CREDIT_CATEGORIES, get_category_kinds, is_non_spend, is_spend, kind_of, CategoryKinds, BUILTIN_CATEGORY_KINDS, MOVEMENT, INCOME, COMMITMENT, is_card_repayment
from app.services import recurring_judge as _recurring_judge
from app.services.recurring_judge import gate_failure_reason, judge_suspect_series, apply_verdicts, anomalous_amounts_by_key
from app.services.bnpl import is_bnpl_txn, build_bnpl_projections
from app.services.pending_transactions import PENDING_TXN_MAX_AGE_DAYS
from app.services.income_payer import (
    payer_key as _payer_key,
    resolve_confirmed_alias as _resolve_confirmed_alias,
    payer_tokens as _payer_tokens,
    deterministic_match as _income_deterministic_match,
    stable_stream_id as _stable_stream_id,
    is_lapsed as _income_is_lapsed,
    missed_cycles as _income_missed_cycles,
)

# Cache AI recurring predictions per user (in-process, cleared on restart)
# Keyed by user id; the value carries a signature of the candidate keys it was
# made for, so a different candidate set never reuses it.
_ai_recurring_cache: dict[str, tuple[datetime, list, str]] = {}


def _ai_candidate_sig(candidates: list[dict]) -> str:
    return hashlib.sha256("\n".join(sorted(str(c.get("key")) for c in candidates)).encode()).hexdigest()

# England & Wales bank holidays (static set; extend when new years published)
UK_BANK_HOLIDAYS_EW: frozenset = frozenset({
    "2026-01-01", "2026-04-03", "2026-04-06", "2026-05-04", "2026-05-25",
    "2026-08-31", "2026-12-25", "2026-12-28",
    "2027-01-01", "2027-03-26", "2027-03-29", "2027-05-03", "2027-05-31",
    "2027-08-30", "2027-12-27", "2027-12-28",
})
PENDING_GIVE_UP_DAYS = 10       # unmatched bills stay visible past-due long enough for the day-5 ask to be seen and acted on before auto-drop
ASK_PAST_DUE_DAYS = 5           # past-due bills escalate from quiet notice to an explicit ask at this age
OBSERVATION_LOOKBACK_DAYS = 6   # real bills land up to 5 days before their anchor; 3 days caused paid bills to sit "pending" then be silently skipped

# Bump whenever the shape/semantics of cashflow_cache_col docs change in a way
# that makes older cached docs unsafe to serve as-is. v2 added "is_credit_card"
# to every bill entry (see is_credit_card_account) — pre-v2 docs predate the
# field entirely, so `.get("is_credit_card", False)` on them silently resolves
# to a concrete False (indistinguishable from a real "not a credit card"
# answer) instead of "unknown". Readers must treat missing/low version as
# stale and force a recompute rather than trust that default. v4 changed the
# monthly recurring-bill projection anchor in `_detect_recurring` from the day
# the last payment happened to post to a derived nominal due day — pre-v4 docs
# carry `expected_date`/`days_away` on every monthly bill that are wrong by
# however far that last posting drifted from its true due day (weekends,
# month-end shifts), so they must not be served as-is either. v5 (a) taught
# `_monthly_anchor` to recognise weekday-anchored monthly cadences ("last
# Friday", "first Monday") instead of misreading their scattered
# day-of-month as a fixed-day bill, carrying the anchor descriptor through
# on every pattern as `monthly_anchor` so `_occurrences` can re-derive later
# occurrences correctly too; (b) stopped excluding Transfer-category debits
# from recurring-outflow detection, so a standing order into your own
# savings (which still consumes current-account balance) can appear in
# `upcoming_bills` for the first time; and (c) added a `kind` field
# (discretionary/commitment/movement) to every `upcoming_bills` entry. All
# three change which entries appear, what dates they carry, or what fields
# they have — pre-v5 docs have none of this and must not be served as-is.
# v6 widened the evidence window that debit-side recurring detection and
# own-transfer destination learning read from 90 to 180 days, so a monthly
# series keeps 5-6 occurrences in view instead of teetering on 3-4 and
# flipping between detected/undetected or between payday-anchored and
# naive-interval prediction as the calendar rolls forward one day at a time.
# Bill series now carry a staleness cutoff (last real occurrence must be
# recent relative to the series' own cadence) so a genuinely-stopped series
# stops projecting a fresh next_date forever, and a bill's projected amount
# now tracks its most recent occurrences instead of averaging across the
# whole window, so a mid-window price change no longer drags the projection
# away from the current price. Pre-v6 docs may show a wrong next_date, a
# wrong avg_amount, or be missing a bill entirely — they must not be served
# as-is either.
# v7 added the recurring-judge LLM scrutiny pass (app/services/
# recurring_judge.py): a trusted-category series that was only accepted
# because its category is trusted, and would have FAILED the generic
# interval/amount-stability gate on its own evidence, is now sent to an LLM
# for a second opinion before it's allowed to project (real case: HSBC
# "COMP BAL XFR" balance transfers, wildly irregular amounts and gaps,
# waved through on Transfer being trusted). A vetoed series no longer
# appears in `recurring_spend`/`upcoming_bills` at all, and the doc now
# also carries `engine_vetoed_recurring`. Pre-v7 docs were computed without
# this pass and may still contain a phantom bill it would have caught.
# v8 taught destination-learning to link a recurring Debt/card-repayment
# series to the credit-card account its payments land on
# (`_learn_card_repayment_destinations` — every one of the six card
# repayments on real data carried `dest_account_id: null` before this,
# because the general `_learn_transfer_destinations` channel deliberately
# EXCLUDES credit-card destinations, see its docstring), and uses that link
# to cap a projected repayment at the card's own outstanding debt, suppress
# it entirely once the card is in credit, and — for a card whose payment
# history classifies as a confident full-statement payer, see
# `_card_repayment_projection` — replace the trailing-mean projection with
# an estimate of spend since the last observed payment. Pre-v8 docs carry
# neither the card link nor the adjusted amount/`amount_basis` fields.
# v9 (2026-08-29) added `bnpl_commitments`: BNPL (Klarna/Clearpay/PayPal
# Pay-in-3/...) plans reconstructed from debits that `_detect_recurring` now
# unconditionally excludes from its generic bucket-build (see
# app/services/bnpl.py — a BNPL instalment's embedded purchase date used to
# read as a statement date fragment, collapsing every plan into one bucket
# and letting the 30%-tolerance amount clustering braid instalments from
# different purchases into a phantom series). Pre-v9 docs carry no
# `bnpl_commitments` key at all; `_build_cashflow_response` treats that as
# "nothing to project" rather than misreading absence as an empty list of a
# newer shape.
# v10 (G174): recurring_income entries can now carry `confirmed_alias` (set
# by `_confirmed_income_fallback`'s dedupe guard) -- a cache doc computed
# before this exists has no such field on any entry, so `income_credit_ok`
# can't recognise a detected series as standing in for a confirmed one under
# a changed payroll reference until the doc is recomputed under this version.
# v11 (G157): income is now grouped by payer identity (`key` on a
# recurring_income entry is a payer_key, not a raw series_key), and
# `confirmed_alias` is now stamped by payer-identity token match rather
# than date/amount proximity, replacing G174's dedupe heuristic. Entries
# also carry `lapsed`/`missed_cycles`. A cache doc computed before this
# version still has the OLD raw-key-shaped `key`s and no `lapsed` field, so
# it must be recomputed rather than read as-is.
# v12 (G157 review fix, blocker 2): recurring_income entries also carry
# `account_changed_from_usual` (True when a deterministically-attached
# credit landed in a different account than the confirmed stream's usual
# one). A cache doc computed before this version has no such field.
# v13 (G157 review fix, account-moved ask): recurring_income entries also
# carry `usual_account_id` (only set alongside `account_changed_from_usual:
# True`) so the companion ask pipeline can name both accounts by display
# name without re-deriving the hint itself. A cache doc computed before
# this version has no such field, so a moved salary shows no "usual"
# account until recomputed. v14 adds `display_name` to recurring-income
# patterns. Unlike `key`, that field is presentation-only and is derived
# from an original transaction descriptor before payer-key normalisation;
# older cache docs have no safe way to recover it from a collapsed payer key.
# v15 (G377): paired own-account credits cannot seed expected income,
# including the interval between a provider refresh and its reclassification.
# v16 (G377 follow-up): credit corrections apply before the Income filter,
# including confirmed fallback, so old occurrences cannot revive a transfer.
# v17 (G446): retain the exact source credits and last receipt for income evidence.
PATTERNS_VERSION = 17

def _next_working_day(d):  # d: datetime.date -> datetime.date
    while d.weekday() >= 5 or d.isoformat() in UK_BANK_HOLIDAYS_EW:
        d += timedelta(days=1)
    return d

from app.services.recurring_category import series_category  # G190
from app.services.income import (
    next_occurrence as _next_occ_svc,
    schedule_label as _schedule_label_svc,
    income_merchant_label,
)


def _income_display_name(items: list[dict], fallback: str | None = None) -> str | None:
    """Return a display label from original bank text, never a payer key.

    Income `key` values are opaque payer identities and must remain that way
    for overrides, dismissals and confirmed-stream aliases. Pick the newest
    original merchant/description instead. A confirmed fallback can have no
    matching in-window transaction; its stored raw stream key is the only
    original descriptor available in that case, so callers may supply it as
    `fallback`. Returning None is intentional when neither exists: do not
    pretend a collapsed payer key can be humanised back into a merchant.
    """
    def _source_date(txn: dict) -> datetime:
        value = txn.get("date")
        if isinstance(value, datetime):
            return value
        if isinstance(value, _date):
            return datetime.combine(value, datetime.min.time())
        return datetime.min

    for txn in reversed(sorted(items, key=_source_date)):
        raw = str(txn.get("merchant_name") or txn.get("description") or "").strip()
        if raw:
            return income_merchant_label(raw)
    return income_merchant_label(fallback) if fallback else None

# Friendly display labels for upstream bank provider codes (uppercase keys).
# Any code not in the map is title-cased by default (e.g. "MONZO" → "Monzo").
_BANK_LABELS: dict[str, str] = {
    "HSBC": "HSBC",
    "TSB": "TSB",
    "RBS": "RBS",
    "AIB": "AIB",
    "NATWEST": "NatWest",
    "M&S": "M&S",
}


def _bank_label(provider: str | None) -> str | None:
    """Return a display-friendly bank name from a raw provider code."""
    if not provider:
        return None
    return _BANK_LABELS.get(provider.upper(), provider.title())

router = APIRouter(tags=["analytics"])

# Only transfers are excluded from the burn — money moved between own accounts
# isn't real outflow. Everything else (incl. savings/debt) counts toward runway.
#
# DELIBERATELY NOT `app.services.categories.is_non_spend`. That helper also
# excludes Savings, Investment and Debt (kind `movement`), and this is the one
# place where that would be wrong: runway asks "how long does the cash last?",
# and a savings transfer or a debt repayment genuinely leaves the account, so
# it has to count. Swapping this for the shared helper would silently lengthen
# every runway figure. If you are here to "fix the drift" — this is not drift.
SKIP_BURN_CATS = {"Transfer"}


def _avg_monthly_burn(debits: list, fallback: float = 1000.0, own_move_ids=frozenset()) -> float:
    """Average monthly spend from debit transactions.

    Excludes only transfers (not real cost of living), and divides by the actual
    months of data present (clamped to 1–3) rather than a hard-coded 3, so a
    partial history isn't divided down and runway over-stated.
    """
    spend = [
        d for d in debits
        if (d.get("custom_category") or d.get("category") or "Other") not in SKIP_BURN_CATS
        # G268: a payment to the user's own account does not leave them, so it
        # is not burn either (savings and debt still are, as above).
        and str(d.get("_id") or "") not in own_move_ids
    ]
    if not spend:
        return fallback
    total = sum(d["amount"] for d in spend)
    earliest = min(d["date"] for d in spend)
    days = max((datetime.now() - earliest).days, 1)
    months = min(max(days / 30.0, 1.0), 3.0)
    return total / months


@router.get("/kpis", response_model=KPIResponse)
async def get_kpis(user: dict = Depends(current_user)):
    uid    = user["email"]
    cutoff = datetime.now() - timedelta(days=90)
    _last_sync = await last_bank_sync(uid)

    accounts      = await accounts_col.find({"user_id": uid}).to_list(None)
    yapily_accs   = await yapily_accounts_col.find({"user_id": uid}).to_list(None)
    stmt_accs_all = await statement_accounts_col.find({"user_id": uid}).to_list(None)
    # GBP net worth only — a non-GBP statement account must not be summed as £
    stmt_accs     = [a for a in stmt_accs_all if str(a.get("currency", "GBP")).upper() == "GBP"]
    inv_accs      = await investment_accounts_col.find({"user_id": uid}).to_list(None)
    # G333: the one canonical account value (post-statement contract notes at units x price)
    from app.services.investment_growth import account_value
    investment_total = 0.0
    for _a in inv_accs:
        _v, _ = await account_value(_a)
        investment_total += _v

    if not accounts and not yapily_accs and not stmt_accs and not inv_accs:
        return KPIResponse(net_worth=0, cash=0, runway=0, investments=0, pensions=0, last_updated=_last_sync)

    net_worth = (
        sum(a["balance"] for a in accounts)
        + sum(a.get("balance", 0) for a in yapily_accs)
        + sum(a.get("balance", 0) for a in stmt_accs)
        + investment_total
    )
    cash = (
        sum(a["balance"] for a in accounts if a["type"] == "bank")
        + sum(a.get("balance", 0) for a in yapily_accs if a.get("type") == "bank")
        + sum(a.get("balance", 0) for a in stmt_accs if a.get("type") == "bank")
    )
    yapily_txn_debits = await yapily_transactions_col.find(
        {"user_id": uid, "transaction_type": "debit", "date": {"$gte": cutoff}}
    ).to_list(None)
    debits    = await transactions_col.find(
        {"user_id": uid, "transaction_type": "debit", "date": {"$gte": cutoff}}
    ).to_list(None)
    all_debits = debits + yapily_txn_debits
    _spend_ctx = await try_build_spending_context(uid, cutoff, None)
    avg_spend  = _avg_monthly_burn(
        all_debits, own_move_ids=_spend_ctx.own_move_ids if _spend_ctx else frozenset(),
    )
    runway     = cash / avg_spend if avg_spend else 0

    return KPIResponse(
        net_worth=net_worth, cash=cash, runway=round(runway, 1),
        investments=investment_total, pensions=0, last_updated=_last_sync,
    )


@router.get("/insights", response_model=List[Insight])
async def get_insights(user: dict = Depends(current_user)):
    return await compute_insights(user["email"])


async def compute_insights(uid: str) -> List[Insight]:
    insights = []
    accounts = await accounts_col.find({"user_id": uid}).to_list(None)

    for acc in accounts:
        if acc["balance"] > 5000:
            insights.append(Insight(
                id=f"idle-{acc['_id']}", title=f"Sweep idle cash from {acc['name']}",
                impact=int(acc["balance"] * 0.045), confidence=100,
                rationale=f"£{acc['balance']:,.0f} sitting idle. Move to 5% AER savings → +£{int(acc['balance']*0.045)}/yr.",
                action="Transfer to savings", category="savings",
            ))

    cutoff    = datetime.now() - timedelta(days=90)
    txns      = await transactions_col.find({"user_id": uid, "transaction_type": "debit", "date": {"$gte": cutoff}}).to_list(None)
    by_merchant: dict[str, list] = defaultdict(list)
    for t in txns:
        if t.get("merchant_name"):
            by_merchant[t["merchant_name"]].append(t)

    for merchant, ts in by_merchant.items():
        if len(ts) >= 2:
            sorted_ts  = sorted(ts, key=lambda x: x["date"])
            avg_amount = sum(t["amount"] for t in sorted_ts) / len(sorted_ts)
            # Calendar-day count (Europe/London "today" vs the stored txn's
            # date component), not an instant-based delta, so this label is
            # independent of host clock/timezone (G161).
            last_days  = (timeutil.user_today() - sorted_ts[-1]["date"].date()).days
            if last_days > 60:
                insights.append(Insight(
                    id=f"sub-{merchant.lower().replace(' ', '-')}",
                    title=f"Review {merchant} subscription",
                    impact=int(avg_amount * 12), confidence=85,
                    rationale=f"£{avg_amount:.2f}/mo to {merchant}. Last charge {last_days}d ago, possibly unused.",
                    action="Review subscription", category="spending",
                ))

    insights.sort(key=lambda x: x.impact, reverse=True)
    return insights[:10]


# "/budget/pace-profile" removed 2026-08-30 (owner decision, option C) — its
# only caller was frontend/app/budget/BudgetPage.tsx's spend-pacing curve,
# deleted along with the rest of the zombie /budget page. It never read
# budgets_col itself (pure transaction-derived pace curves), so nothing was
# wiped here; it was removed only because its one consumer is gone and an
# authenticated endpoint with zero callers is a dead API surface.


async def _ai_recurring_predict(candidates: list[dict], user_id: str) -> list[dict]:
    """Ask Claude to identify which single-occurrence debits are likely monthly recurring bills.

    Returns list of {key, avg_amount, next_date} for any it recognises as periodic.
    Results are cached 24h per user to avoid repeated API calls.
    """
    _sig = _ai_candidate_sig(candidates)
    cached = _ai_recurring_cache.get(user_id)
    if cached and cached[2] == _sig and (datetime.now() - cached[0]).total_seconds() < 86400:  # naive-ok: in-process 24 h cache stamp
        return cached[1]

    if not OPENROUTER_API_KEY or not candidates:
        return []
    if not _recurring_judge.model_calls_allowed():
        # E18: request-path process, never call the model. The worker's
        # recompute (enqueued after the write) makes this call.
        _recurring_judge.note_model_work_pending(user_id)
        return []

    # Build a compact payload: just description + amount + last seen date
    items = [
        {"key": c["key"], "amount": round(c["avg_amount"], 2), "last_seen": c["last_date"].strftime("%Y-%m-%d")}
        for c in candidates[:30]  # cap at 30 to keep prompt small
    ]

    prompt = (
        "You are a UK personal finance assistant. The following are debit transactions from a user's bank account "
        "that have only appeared once in the last 90 days. Identify which are likely to be recurring monthly bills "
        "and estimate when the next payment is due based on the last_seen date (assume monthly = 28–31 days later).\n"
        "Only classic fixed billers qualify: utilities, telecoms, insurance, subscriptions, rent/mortgage, "
        "loan payments, gym memberships. NEVER travel, transport, parking, restaurants, retail, entertainment "
        "or anything that looks like a one-off purchase — when unsure, leave it out.\n\n"
        f"Transactions:\n{json.dumps(items, indent=2)}\n\n"
        "Reply ONLY with a JSON array of objects for those you're confident are recurring monthly. "
        'Each object: {"key": "...", "next_expected_date": "YYYY-MM-DD"}. '
        "Omit one-off purchases, ATM withdrawals, and anything ambiguous. Return [] if none qualify."
    )

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await openrouter_chat(
                {"model": "anthropic/claude-haiku-4-5", "max_tokens": 400,
                 "messages": [{"role": "user", "content": prompt}]},
                user_id=user_id, pipeline="money_shape", client=client,
            )
        if r.status_code != 200:
            return []
        content = r.json()["choices"][0]["message"]["content"].strip()
        # Extract JSON array from response
        m = re.search(r"\[.*\]", content, re.DOTALL)
        if not m:
            return []
        predictions = json.loads(m.group(0))
    except Exception:
        return []

    # Build result list merging AI predictions with candidate data
    cand_map = {c["key"]: c for c in candidates}
    result = []
    for pred in predictions:
        key = pred.get("key", "")
        if key not in cand_map:
            continue
        try:
            next_date = datetime.fromisoformat(pred["next_expected_date"])
        except Exception:
            continue
        c = cand_map[key]
        result.append({
            "key":          key,
            "avg_interval": 30.0,
            "avg_amount":   c["avg_amount"],
            "last_date":    c["last_date"],
            "next_date":    next_date,
            "occurrences":  1,
            "ai_predicted": True,
            "category":     c.get("category"),
            "account_id":   c.get("account_id"),
        })

    _ai_recurring_cache[user_id] = (datetime.now(), result, _sig)  # naive-ok: in-process 24 h cache stamp
    return result


def _amount_clusters(items: list, tolerance: float = 0.3) -> list[list]:
    """Split a bucket into amount clusters (median +/- tolerance), ascending.

    Applied only to buckets whose key came from date-fragment stripping:
    date-stamped statement lines to the same account may be DIFFERENT
    payments, so only instances within the detector's existing amount
    tolerance may form one series.
    """
    srt = sorted(items, key=lambda t: abs(float(t.get("amount", 0))))
    clusters: list[list] = [[srt[0]]] if srt else []
    for t in srt[1:]:
        cur = clusters[-1]
        amts = sorted(abs(float(x.get("amount", 0))) for x in cur)
        med = amts[len(amts) // 2]
        a = abs(float(t.get("amount", 0)))
        if med > 0 and abs(a - med) <= med * tolerance:
            cur.append(t)
        else:
            clusters.append([t])
    return clusters


# G509: amount clustering for EVERY merchant key (not only date-merged ones).
# A key's charges are clustered within CLUSTER_TOL of the cluster median; a
# cluster of at least DOMINANT_MIN_COUNT charges whose own cadence is 6-35 days
# is a real series. Charges that fit no such cluster and sit off the cadence
# grid (a one-off game beside a monthly subscription) are dropped, so amount
# and cadence come from the dominant cluster. Clusters that run concurrently
# are separate subscriptions blended under one key (one series each); clusters
# in sequence are one subscription that changed price (merged).
CLUSTER_TOL = 0.05
DOMINANT_MIN_COUNT = 2
STALE_MIN_DAYS = 45


def _series_is_stale(last_date, cadence_days: float, today) -> bool:
    """True when the latest charge is older than two cycles (45 day floor):
    the series has stopped and must not project a fresh next date."""
    last = last_date.date() if isinstance(last_date, datetime) else last_date
    return (today - last).days > max(2 * float(cadence_days or 30), STALE_MIN_DAYS)


def _ai_prediction_is_stale(pred: dict, today) -> bool:
    """G509: a single-charge AI prediction whose charge is older than two cycles has stopped."""
    return _series_is_stale(pred["last_date"], pred.get("avg_interval") or 30, today)


def _split_by_dominant_amount(items: list) -> list[list]:
    """Return the real series inside one key's charges (see CLUSTER_TOL)."""
    def _dd(t):
        d = t["date"]
        return d.date() if isinstance(d, datetime) else d

    def _cadence(grp):
        ds = sorted(_dd(t) for t in grp)
        iv = sorted((ds[i + 1] - ds[i]).days for i in range(len(ds) - 1))
        return iv[len(iv) // 2] if iv else 0

    def _median_amt(grp):
        a = sorted(abs(float(t.get("amount", 0))) for t in grp)
        return a[len(a) // 2]

    clusters = _amount_clusters(items, CLUSTER_TOL)
    if len(clusters) <= 1:
        return [items]
    qualifying = [c for c in clusters if len(c) >= DOMINANT_MIN_COUNT and 6 <= _cadence(c) <= 35]
    if not qualifying:
        return [items]  # nothing regular to prefer: the evidence gate decides as before
    qualifying.sort(key=lambda c: min(_dd(t) for t in c))
    chains: list[list[list]] = []
    for c in qualifying:
        lo, hi = min(_dd(t) for t in c), max(_dd(t) for t in c)
        placed = False
        for ch in chains:
            seq = all(hi < min(_dd(t) for t in o) or lo > max(_dd(t) for t in o) for o in ch)
            m = _median_amt(ch[0])
            if seq and m > 0 and abs(_median_amt(c) - m) <= m * 0.3:
                ch.append(c)
                placed = True
                break
        if not placed:
            chains.append([c])
    members = [[t for c in ch for t in c] for ch in chains]
    claimed = {id(t) for grp in members for t in grp}
    for t in items:
        if id(t) in claimed:
            continue
        for grp in members:
            cad = _cadence(grp)
            ds = [_dd(y) for y in grp]
            d = min(abs((_dd(t) - y).days) for y in ds)
            k = round(d / cad) if cad else 0
            if k >= 1 and abs(d - k * cad) <= max(3, 0.2 * cad):
                grp.append(t)
                break
    return members


# "Transfer" belongs here alongside the other bill-like categories, not as a
# late add-on: `debits` above is deliberately built WITHOUT a category filter
# (see the comment there) specifically so a standing order to the user's own
# savings/another own account counts as a bill that consumes balance. But
# leaving "Transfer" out of the TRUSTED set meant that inclusion was hollow —
# a genuinely monthly own-transfer still needed 3 occurrences in the 90-day
# window to be believed, same bar as an unproven merchant. That bit Kevin for
# real on 2026-08-27: five monthly standing orders (HSBC/Monzo/NatWest
# Main/Revolut/Chase, £1,758/£1,106/£910/£20/£50) had exactly 3 occurrences
# on 2026-08-26 (Apr 24 aged out already, May 29/Jun 26/Jul 31 in view) and
# vanished from the projection on 2026-08-27 the instant the May 29 midnight
# occurrence aged past the 90-day cutoff overnight, dropping them to 2 —
# ONE DAY before their real Aug 28 payday occurrence. Two same-account,
# same-day-window sibling series (Rainy Day Saver, Foris/Freetrade) survived
# the exact same overnight cliff untouched only because "Savings" and
# "Investment" were already trusted at 2 occurrences; "Transfer" was the one
# category that fell through. Verified empirically (see the reversal-netting
# check first — it was NOT the cause; all 5 series had zero same-account
# candidate credits within 5 days at any point).
# Mortgage / Car finance (G39, 2026-09-11) added alongside Bills: both split
# out of Bills/Other once they got their own category, and a mortgage or
# car-finance payment that was previously detected as a recurring bill via
# "Bills" must keep being detected once it's recategorised — otherwise it
# silently drops out of the Upcoming bills list / bills-at-risk dot / cashflow
# projection the moment G39's recategorisation lands, the exact regression
# this list's own history above (the Transfer/Savings/Investment story) warns
# about for a category that isn't trusted.
# Rent (G280, 2026-10-17) joins for the same reason: a rent standing order that
# used to sit in Bills/Transfer must stay a detected recurring bill.
DEFAULT_RECURRING_CATEGORIES = ["Bills", "Mortgage", "Rent", "Car finance", "Savings", "Investment", "Subscriptions", "Health", "Software", "Debt", "Transfer"]


def _net_reversals(items: list, credits: list) -> list:
    """Drop a debit occurrence that was bounced and reversed by a matching
    credit — e.g. a returned/unpaid direct debit ("...UNP") on the same day
    as the original debit, followed by a successful retry ~a week later
    (real case: AMEX DDR £1,138.99 bounced 2026-07-10, reversed same day,
    retried 2026-07-17 — without netting this reads as a weekly series).
    Matches are same account_id, |amount diff| < 0.02, |date diff| <= 5
    days; each credit cancels at most one debit, consumed nearest-date-first.
    """
    if not credits:
        return items
    remaining = list(credits)
    kept = []
    for t in items:
        acct = str(t.get("account_id", "") or "")
        amt = abs(float(t.get("amount", 0)))
        d = t["date"]
        d = d.date() if hasattr(d, "date") else d
        best_idx, best_diff = None, None
        for i, c in enumerate(remaining):
            if not acct or str(c.get("account_id", "") or "") != acct:
                continue
            if abs(abs(float(c.get("amount", 0))) - amt) >= 0.02:
                continue
            cd = c["date"]
            cd = cd.date() if hasattr(cd, "date") else cd
            diff = abs((cd - d).days)
            if diff > 5:
                continue
            if best_diff is None or diff < best_diff:
                best_idx, best_diff = i, diff
        if best_idx is not None:
            remaining.pop(best_idx)
            continue  # bounced + reversed — not a real occurrence
        kept.append(t)
    return kept


# A weekend/bank-holiday-shifted direct debit posts LATE, never early, and UK
# bank holidays cluster tightly enough (e.g. Christmas Day + substitute
# Boxing Day) to push a posting up to ~4 calendar days past its due date.
# Genuine provider-initiated date changes (e.g. "moved from the 1st to the
# 15th") jump much further than that, so this tolerance is what separates
# "same bill, noisy posting" from "the bill's due date actually changed".
_MONTHLY_DRIFT_TOLERANCE_DAYS = 4

# Sentinel meaning "anchored to the last calendar day of the month" rather
# than a fixed day-of-month. Kept distinct from an int day because a bill
# genuinely due on "month end" must track 28/29/30/31 as the month's length
# changes, which no single day-of-month number can express.
_MONTHLY_ANCHOR_EOM = None

# Sentinel meaning "this cached pattern predates weekday-anchor support and
# carries no `monthly_anchor` descriptor at all" — distinct from a *present*
# key whose value is `None` (which legitimately means EOM). Used only by the
# `_occurrences` legacy fallback below; PATTERNS_VERSION invalidation means
# a live doc should never actually hit it, but stepping must not silently
# misread "key absent" as "key present and EOM" if it ever does.
_NO_MONTHLY_ANCHOR = object()


def _nth_weekday_of_month(year: int, month: int, weekday: int, nth: int):
    """The date of the `nth` (1-4, counted from the start) or last (`nth ==
    -1`) occurrence of `weekday` (Monday=0..Sunday=6) in `year`/`month`.

    If a stored `nth` (1-4) doesn't exist in this particular month (e.g. a
    "5th Friday" reading from a month that happened to have five, applied to
    a shorter following month), falls back to the LAST occurrence rather
    than raise or silently roll into the wrong week — the last occurrence is
    always the closest honest reading of "the same relative week" available.
    """
    month_len = monthrange(year, month)[1]
    if nth == -1:
        d = _date(year, month, month_len)
        offset = (d.weekday() - weekday) % 7
        return d - timedelta(days=offset)
    first = _date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    day = 1 + offset + (nth - 1) * 7
    if day > month_len:
        return _nth_weekday_of_month(year, month, weekday, -1)
    return _date(year, month, day)


def _monthly_anchor(dates: list):
    """Derive the NOMINAL due anchor for a monthly-cadence series, as
    distinct from the day any individual payment happened to POST on.

    `_detect_recurring` used to anchor the next projection on
    `last_date.day` — the day the most recent payment posted — which is
    wrong on two counts: a weekend/bank-holiday delay pushes that posting
    day later and the offset then ratchets forward forever, and a bill due
    on the 29th/30th/31st gets clamped down whenever it lands in a shorter
    month (e.g. February) and never climbs back once longer months return.
    Both bugs share one cause: the code had no notion of "the day this bill
    is actually due" independent of any single observed posting.

    Returns one of three shapes:
      - `int` (1-31)                    — a fixed nominal day-of-month.
      - `None`                          — anchored to the month's LAST
        CALENDAR DAY (EOM), tracking 28/29/30/31 as month length changes.
      - `{"weekday": int, "nth": int}`  — anchored to the nth (1-4, from the
        start) or last (`nth == -1`) occurrence of `weekday` in the month —
        e.g. `{"weekday": 4, "nth": -1}` is "the last Friday of the month".
        Some genuinely monthly bills (standing orders set to "last Friday",
        "first Monday", etc.) have NO stable day-of-month at all — their day
        genuinely scatters (24/26/29/31 for a last-Friday bill) — so a
        day-of-month reading of them is not a degraded version of the truth,
        it is a different and wrong claim.

    Derivation, in priority order:

    1. WEEKDAY check (tried first — see the over-correction note below for
       why). If every occurrence in the series (>= 3 of them, and at least
       one NOT on its own month's exact last day — see step 2 for why that
       exclusion matters) falls on the same weekday, and either ALL are the
       LAST occurrence of that weekday in their month, or ALL are the SAME
       nth occurrence from the start, that shared (weekday, nth) is the
       anchor. Real calendar months differ in length by 0-3 days, so a
       fixed-day-of-month bill sharing the same weekday across 3 real
       months in a row by coincidence is roughly a 1-in-49 fluke — this is
       strong, not weak, evidence once it holds for 3+ points.

       Over-correction guard: this is checked BEFORE day-of-month
       clustering specifically because the old clustering heuristic reads
       weekday noise as false day-of-month precision (it read 26/29/31 —
       genuinely three different last-Fridays — as a day-26 bill, because
       26 and 29 happen to fall inside its drift tolerance). Checking
       weekday first lets a real weekday-anchored series be read on its own
       terms instead of being forced into a day-of-month cluster that only
       coincidentally fits 2 of its 3-4 points.

       The `informative` (non-EOM) requirement guards the reverse
       over-correction: a bill that happens to land on its own month's
       exact last day every single time it's been observed (e.g. Jan 31,
       Feb 28) is trivially "the last occurrence of its weekday" in EVERY
       case, for ANY weekday — that's not evidence of weekday-anchoring,
       it's just what "last day of the month" always looks like. Requiring
       at least one occurrence that ISN'T its month's exact last day rules
       that degenerate case out and leaves it to the EOM path below, which
       already reads it correctly.

    2. An occurrence that posted on its OWN month's last day is ambiguous —
       it could be a genuinely EOM-anchored bill, or a fixed-day bill (say,
       due the 31st) that would have clamped there anyway. Those two read
       identically no matter which month they land in (clamping "day 31"
       into a short month always produces that month's last day too), so
       there's nothing to resolve for that occurrence in isolation; it's
       simply set aside as uninformative. If every occurrence is
       uninformative, the series is treated as EOM-anchored.
    3. Otherwise (no weekday match, and not all-EOM), walk the informative
       occurrences newest-first, chaining each one onto a running cluster
       while it stays within `_MONTHLY_DRIFT_TOLERANCE_DAYS` of the
       cluster's minimum day so far. The chain breaks the moment a gap is
       too large to be posting drift — which is exactly a genuine permanent
       date change — so the trailing cluster naturally captures "the new
       day, once it's stuck for a few cycles" while older, disconnected
       history stops contributing. Within the trailing cluster the MINIMUM
       day is the anchor: drift only ever pushes a posting later than its
       due date, never earlier, so the smallest observed day in a cluster
       is the least-distorted reading of the true due day. This same
       fallback also serves as the honest degrade when a series has no
       stable anchor of EITHER kind: rather than invent a new "unknown"
       output the projection layer can't render as a date anyway, it keeps
       reading the best day-of-month evidence available — exactly as
       before weekday-anchor support existed — since that's still a more
       grounded guess than either extreme (this month's raw posting day, or
       a confident weekday claim the data doesn't actually support).
    """
    dates = sorted(dates)
    informative = [
        d for d in dates if d.day != monthrange(d.year, d.month)[1]
    ]

    if informative and len(dates) >= 3 and len({d.weekday() for d in dates}) == 1:
        wd = dates[0].weekday()
        if all((d.day + 7) > monthrange(d.year, d.month)[1] for d in dates):
            return {"weekday": wd, "nth": -1}
        nths = {(d.day - 1) // 7 + 1 for d in dates}
        if len(nths) == 1:
            return {"weekday": wd, "nth": next(iter(nths))}

    if not informative:
        return _MONTHLY_ANCHOR_EOM

    informative = sorted(informative)
    cluster_min = informative[-1].day
    for d in reversed(informative[:-1]):
        if abs(d.day - cluster_min) > _MONTHLY_DRIFT_TOLERANCE_DAYS:
            break
        cluster_min = min(cluster_min, d.day)
    return cluster_min


def _payday_anchor(dates: list, config: dict | None):
    """G421: the anchor of a monthly series that has only ever posted ON the
    user's own payday (standing orders paid out of the salary on the day it
    lands). `_monthly_anchor` needs three points to see a weekday rhythm; with
    two (a freshly reconnected account, or the day before payday) it falls back
    to day-of-month evidence and projects the series two days BEFORE payday
    (last-Friday paydays 28 Aug and 25 Sep read as "the 25th"), which puts the
    whole payday outflow ahead of the salary that funds it. When every observed
    posting is itself a payday under the configured rhythm, the series is
    payday-anchored. Returns the anchor shape `_monthly_anchor` uses, or None
    when the evidence is not that strong or the config has no monthly payday."""
    if not config or len(dates) < 2:
        return None
    from app.services.pay_period import get_pay_period_for_date, _js_to_py_weekday
    kind = config.get("type")
    if kind == "last_friday":
        anchor: object = {"weekday": 4, "nth": -1}
    elif kind == "last_weekday_of_month":
        anchor = {"weekday": _js_to_py_weekday(config.get("weekday", 4)), "nth": -1}
    elif kind == "monthly_pay_date" and isinstance(config.get("day"), int) and 1 <= config["day"] <= 31:
        anchor = config["day"]
    else:
        return None
    for d in dates:
        day = d.date() if isinstance(d, datetime) else d
        if get_pay_period_for_date(day, config)[0] != day:
            return None
    return anchor


def _advance_month_to_anchor(d, anchor):
    """Move to the following calendar month, landing on `anchor`:

      - `int`                          — that day-of-month, clamped to the
        target month's own length.
      - `None`                         — that month's last calendar day.
      - `{"weekday": int, "nth": int}` — the nth/last occurrence of that
        weekday in the target month (see `_nth_weekday_of_month`).

    Only `d`'s year/month are used; `d.day` is deliberately ignored so a
    clamped or drift-shifted day never gets carried forward as the new
    basis for the month after — each step re-derives the day fresh from the
    fixed anchor, which is what stops the month-end clamp from being sticky.
    """
    year = d.year + (1 if d.month == 12 else 0)
    month = 1 if d.month == 12 else d.month + 1
    if isinstance(anchor, dict):
        return _nth_weekday_of_month(year, month, anchor["weekday"], anchor["nth"])
    month_len = monthrange(year, month)[1]
    day = month_len if anchor is _MONTHLY_ANCHOR_EOM else min(anchor, month_len)
    return d.replace(year=year, month=month, day=day)


def _retreat_month_to_anchor(d, anchor):
    """Mirror of `_advance_month_to_anchor`: move to the PRECEDING calendar
    month, landing on `anchor` (same three shapes — see that function's
    docstring). Only `d`'s year/month are used, same reason.

    Used by `_late_reliable_income` (G167) to step a monthly-anchored
    `recurring_income` entry's `next_date` back exactly one cycle. This is
    provably the entry's own previous DUE occurrence, not an approximation
    of it: `_detect_recurring` builds `next_date` by repeatedly calling
    `_advance_month_to_anchor` forward from `last_date` until it lands
    strictly after today (see that function's monthly branch), so the
    sequence of values it steps through is exactly the anchor date in each
    successive month — stepping one month BACKWARD from `next_date` with
    the identical anchor lands on exactly the value that sequence held one
    step earlier, whether or not a real payment was ever observed there.
    """
    year = d.year - (1 if d.month == 1 else 0)
    month = 12 if d.month == 1 else d.month - 1
    if isinstance(anchor, dict):
        return _nth_weekday_of_month(year, month, anchor["weekday"], anchor["nth"])
    month_len = monthrange(year, month)[1]
    day = month_len if anchor is _MONTHLY_ANCHOR_EOM else min(anchor, month_len)
    return d.replace(year=year, month=month, day=day)


def _majority_landing_account(items: list) -> str | None:
    """The account a set of transactions actually landed in: majority
    account across occurrences, tie-broken by recency. Bills reliably come
    from one account, so majority == most-recent for them; income can
    wander between accounts, majority is the truth a per-account
    simulation may rely on. Returns None for an empty list or one with no
    account_id at all.

    Shared by `_detect_recurring` (a detected series' own attribution
    below) and `_confirmed_income_fallback` (G160: a synthesised
    confirmed-income entry must attribute to the same landing account a
    detected series would, otherwise `income_credit_ok`'s per-account check
    rejects it before it ever reaches the confirmed-stream clause) so the
    two never drift apart.
    """
    if not items:
        return None
    most_recent = max(items, key=lambda t: t["date"])
    _acct_counts: dict[str, int] = {}
    for _t in items:
        _a = str(_t.get("account_id", "") or "")
        if _a:
            _acct_counts[_a] = _acct_counts.get(_a, 0) + 1
    _recent_acct = str(most_recent.get("account_id", "") or "")
    return (
        max(_acct_counts, key=lambda a: (_acct_counts[a], 1 if a == _recent_acct else 0))
        if _acct_counts else None
    )


def _same_payment_copy(a: dict, b: dict) -> bool:
    """A209 narrow signature: same account, same calendar day, same amount and
    same normalised description, and NOT provably genuine, i.e. the two do not
    both carry distinct bank_txn_ids or distinct running balances."""
    def day(t):
        d = t.get("date")
        return d.date() if hasattr(d, "date") else d

    def amount(t):
        return round(abs(float(t.get("amount", 0) or 0)), 2)

    def desc(t):
        return " ".join(str(t.get("description") or "").casefold().split())

    if str(a.get("account_id") or "") != str(b.get("account_id") or "") or day(a) != day(b) or amount(a) != amount(b):
        return False
    if desc(a) != desc(b):
        return False
    ia, ib = a.get("bank_txn_id"), b.get("bank_txn_id")
    if ia and ib and ia != ib:
        return False
    ra, rb = a.get("running_balance"), b.get("running_balance")
    if ra is not None and rb is not None and round(float(ra), 2) != round(float(rb), 2):
        return False
    return True


def _detect_recurring(txns: list, min_occurrences: int = 2, trusted_categories: set | None = None, today: _date | None = None, is_income: bool = False, pay_period_config: dict | None = None, confirmed_income: dict | None = None, reversal_credits: list | None = None) -> list[dict]:
    """Group transactions by merchant key and detect those with a regular interval (7–35 days)."""
    # BNPL guard (unconditional): a Klarna/Clearpay/PayPal-Pay-in-3/etc.
    # instalment descriptor defeats `series_key` exactly the way a
    # date-stamped statement line is SUPPOSED to collapse (see
    # app/services/bnpl.py's module docstring) — its embedded purchase date
    # reads as a date fragment, so every plan from every purchase collapses
    # into one bucket, and `_amount_clusters`'s 30% tolerance then braids
    # instalments from DIFFERENT purchases into fake series. BNPL debits are
    # excluded from the generic bucket-build entirely, unconditionally, on
    # every caller of this function, so that braiding can never fire here —
    # BNPL plans are contractual schedules with a known instalment count,
    # not a cadence to detect, and get their own reconstruction in
    # `_compute_cashflow_patterns` (see `build_bnpl_projections`). This is
    # also what keeps BNPL series out of `recurring_judge` entirely: the
    # judge only ever sees this function's output.
    if not is_income:
        txns = [t for t in txns if not is_bnpl_txn(t)]
    else:
        txns = [t for t in txns
                if (t.get("custom_category") or t.get("category")) not in NOT_INCOME_CREDIT_CATEGORIES]
    buckets: dict[str, list] = defaultdict(list)
    date_merged_keys: set[str] = set()
    for t in txns:
        # G157: income groups by PAYER identity, not the raw statement key
        # -- a payroll reference change must never fork one salary into two
        # series (see app/services/income_payer.py's module docstring).
        # `series_key` is untouched and still used for every non-income
        # bucket (bills/spend), unaffected by this branch.
        key = _payer_key(t) if is_income else series_key(t)
        if not key:
            continue
        buckets[key].append(t)
        if not (t.get("merchant_name") or "").strip() and has_date_fragment(t.get("description") or ""):
            date_merged_keys.add(key)

    # Date-stripped keys may blend distinct payments that share statement
    # text; split those buckets by amount before cadence detection.
    series: list[tuple[str, list]] = []
    for key, bucket in buckets.items():
        # A209: only a NARROW signature fallback remains (see `_same_payment_copy`).
        # Proven provider duplicates are hidden by `duplicate_of` on every read of
        # transactions_col (txn_dedupe rules), so they never get here. What the
        # fallback collapses is what those rules leave behind: undecided (rule 4)
        # copies and dormant Yapily rows, so they never count twice. A genuine twin
        # (distinct bank_txn_id or running_balance, or a different description) is
        # kept as its own occurrence with its own amount.
        deduped: list = []
        for t in bucket:
            if not any(_same_payment_copy(t, kept) for kept in deduped):
                deduped.append(t)
        # A bounced direct debit + its reversal credit + a successful retry
        # otherwise looks like two clean debit occurrences ~7 days apart
        # (real case: AMEX "...DDR" £1,138.99 bounced 2026-07-10, reversed
        # same day by an "...UNP" credit, retried 2026-07-17) — net those out
        # before cadence/clustering ever sees them.
        deduped = _net_reversals(deduped, reversal_credits or [])
        if key in date_merged_keys:
            series.extend((key, grp) for grp in _amount_clusters(deduped))
        elif is_income:
            series.append((key, deduped))
        else:
            # G509: every bill key is clustered by amount, not only date-merged ones.
            series.extend((key, grp) for grp in _split_by_dominant_amount(deduped))

    results = []
    for key, all_items in series:
        if len(all_items) < min_occurrences:
            continue

        # Try the full occurrence set first; if it fails an acceptance gate
        # below, retry on the trailing subset with the OLDEST occurrence
        # dropped, repeating down to min_occurrences. WHY (2026-08-27): with
        # the debit-detection window now 180 days wide (see
        # `_compute_cashflow_patterns`), an old transaction that merely
        # shares a merchant key with a genuinely-recurring series -- a
        # one-off purchase, a different card product under the same
        # statement text -- can drag the whole-window mean interval, or the
        # tolerance check below, outside the acceptance gate even though the
        # RECENT occurrences are cleanly regular. Real case: Kevin's
        # "PLAYSTATION LONDON" reads as an 80-day gap from an unrelated
        # March purchase into its actual clean monthly run from June
        # onward -- on the full 4-point set that drags avg_interval to 47
        # (over the 35-day ceiling) and silently delists a subscription
        # that is still charging monthly today. Retrying on the trailing
        # subset recovers exactly what the OLD 90-day window already saw
        # for a series like this (the stale outlier was never inside a
        # 90-day load in the first place), so this only ever rescues a
        # series the previous window's narrower load already trusted; it
        # is a no-op for the overwhelming majority, whose full point set
        # already passes on the first try.
        items = sorted(all_items, key=lambda t: t["date"])
        gate = None
        while len(items) >= min_occurrences:
            # A209: cadence and interval are computed on DISTINCT days, so a same-day
            # twin (its own occurrence, its own amount) never shortens the interval.
            _by_day: dict = {}
            for _it in items:
                _by_day.setdefault(_it["date"].date() if hasattr(_it["date"], "date") else _it["date"], _it)
            day_items = sorted(_by_day.values(), key=lambda t: t["date"])
            if len(day_items) < min_occurrences:
                items = items[1:]
                continue
            dates = [t["date"] for t in day_items]
            intervals = [(dates[i + 1] - dates[i]).days for i in range(len(dates) - 1)]
            avg_interval = sum(intervals) / len(intervals)
            if avg_interval < 6 or avg_interval > 35:
                items = items[1:]
                continue

            # A two-occurrence series with sub-monthly spacing is exactly the
            # signature of a bounced direct debit + its retry (or an ingestion
            # duplicate) — reject before either acceptance tier (trusted-category
            # or generic) can wave it through as a weekly/biweekly pattern.
            # Genuine weekly/biweekly cadences must prove themselves with >= 3
            # occurrences; a genuine monthly 2-occurrence trusted series (interval
            # >= 21) is unaffected.
            if len(day_items) == 2 and avg_interval < 21:
                items = items[1:]
                continue

            # Majority category for the bucket — carried through so the UI can
            # show the real category icon instead of a generic dot.
            # G190: a user's explicit correction on any row of the series wins
            # over the vote (see services/recurring_category.py).
            bucket_cat = series_category(items, corrected_pool=all_items)

            # Two-tier evidence: bill-like categories are trusted at 2 occurrences;
            # everything else must prove a cadence — 3+ hits, regular intervals,
            # stable amounts. (trusted_categories=None disables tiers, e.g. income.)
            # `gate_failure_reason` is the ONE copy of these thresholds — shared
            # with app/services/recurring_judge.py's suspect-selection so the two
            # can never drift into different bars (see that module's docstring).
            is_trusted_tier = trusted_categories is not None and bucket_cat in trusted_categories
            if trusted_categories is not None and not is_trusted_tier:
                if gate_failure_reason(day_items, intervals, avg_interval):
                    items = items[1:]
                    continue
                trusted_bypass_reason = None
            elif is_trusted_tier:
                # Accepted on category trust alone — record whether it would
                # ALSO have cleared the generic gate on its own evidence. A
                # non-None reason here is exactly what makes a series SUSPECT
                # (see recurring_judge.is_suspect): trusted enough to detect,
                # not proven enough to skip a second, LLM opinion.
                trusted_bypass_reason = gate_failure_reason(day_items, intervals, avg_interval)
            else:
                trusted_bypass_reason = None  # trusted_categories=None (income): tiers disabled

            gate = (items, dates, intervals, avg_interval, bucket_cat, trusted_bypass_reason)
            break
        if gate is None:
            continue
        items, dates, intervals, avg_interval, bucket_cat, trusted_bypass_reason = gate

        # Normalise to date objects — MongoDB stores dates as datetime, which
        # breaks comparisons against _today (a date) and .replace() calls below.
        _d2date = lambda d: d.date() if isinstance(d, datetime) else d
        last_date  = _d2date(dates[-1])
        _today = today or timeutil.user_today()

        # A genuinely-stopped series (e.g. a cancelled gym membership last
        # paid four months ago) would otherwise keep getting a fresh
        # next_date projected forward forever now that the debit window is
        # 180 days wide, because the occurrences that prove it once existed
        # are still inside the load even though the real-world activity
        # ended months ago. This is a different mechanism from
        # PENDING_GIVE_UP_DAYS: that machinery only retires a single late
        # OCCURRENCE inside the forward-looking window once nothing gets
        # observed for it (see `_occurrences`'s include_past_due check and
        # the give-up line in `_build_cashflow_response`); it never stops
        # THIS function from generating a brand-new future next_date for a
        # series whose most recent real occurrence is long gone. The guard
        # below only lets a series keep projecting when its most recent
        # occurrence is recent relative to its own cadence: two cycles, or
        # 45 days, whichever is larger. The 45-day floor gives a monthly
        # bill enough grace that one late or skipped cycle isn't misread as
        # "stopped". Income is exempt because its window stays 90 days, so a
        # dead income stream simply has no occurrences left in view to ever
        # reach this function.
        if not is_income and _series_is_stale(last_date, avg_interval, _today):
            continue

        # Amounts of the most recent (up to) 3 occurrences. Used below to
        # keep a bill's projected amount tracking what it costs now rather
        # than a full-window average (cadence and anchor still benefit from
        # every point the wider 180-day window provides, but a price change
        # partway through that window shouldn't drag the projected amount
        # away from the current price), and also by income_credit_ok to
        # judge whether a prediction is stable enough for per-account
        # planning arithmetic.
        amounts_recent = [
            round(abs(float(_t.get("amount", 0))), 2)
            for _t in sorted(items, key=lambda t: t["date"])[-3:]
        ]
        # Income keeps the full-window mean (its window stays 90 days, at
        # most 3-4 points, deliberately unperturbed by this change). Bills
        # use the recent-occurrence mean instead; this is a no-op for any
        # series with 3 or fewer occurrences (amounts_recent is just all of
        # them) and only changes behaviour for series with 4+ occurrences.
        avg_amount = (
            sum(abs(float(t.get("amount", 0))) for t in items) / len(items)
            if is_income
            else sum(amounts_recent) / len(amounts_recent)
        )
        _grace = timedelta(days=0 if is_income else PENDING_GIVE_UP_DAYS)
        _config = pay_period_config or {"type": "calendar_month"}

        # Monthly-cadence anchor descriptor (int day / None=EOM / weekday
        # dict — see `_monthly_anchor`), carried through to the serialised
        # pattern so `_occurrences` can re-derive later occurrences inside
        # the same window without falling back to naive day-carry-forward
        # stepping. Stays None for every non-monthly cadence — harmless,
        # since only the monthly branch of `_occurrences` ever reads it.
        monthly_anchor_desc = None

        # Confirmed income stream: use stored schedule directly (wins over
        # all interval logic). `confirmed_income` is still keyed on the OLD
        # raw `series_key`-shaped text stored in preferences (this module
        # never rewrites it -- see income_payer.py's module docstring), so
        # a payer_key-bucketed `key` needs `resolve_confirmed_alias` to find
        # it by token identity rather than a literal dict hit.
        _confirmed_sched = None
        if is_income and confirmed_income:
            _resolved_conf = _resolve_confirmed_alias(confirmed_income, key)
            if _resolved_conf:
                _confirmed_sched = _resolved_conf[1].get("schedule")
        if _confirmed_sched:
            from app.services.income import next_occurrence as _next_occ
            next_date = _next_occ(_confirmed_sched, _today)
        else:
            if 6 <= avg_interval <= 10:
                # Weekly — anchor to the modal weekday of the occurrence dates
                weekdays = [d.weekday() for d in dates]
                modal_wd = max(set(weekdays), key=weekdays.count)
                delta = (modal_wd - _today.weekday()) % 7
                delta = delta or 7  # never 0: always strictly after today
                next_date = _today + timedelta(days=delta)
                if not is_income:
                    prev_occ = _today - timedelta(days=(_today.weekday() - modal_wd) % 7)
                    if prev_occ > last_date:
                        next_date = prev_occ
            elif 11 <= avg_interval <= 18:
                # Biweekly — anchor to the modal weekday but keep 14-day cadence
                weekdays = [d.weekday() for d in dates]
                modal_wd = max(set(weekdays), key=weekdays.count)
                # Find next occurrence of modal_wd strictly after today
                delta = (modal_wd - _today.weekday()) % 7
                delta = delta or 7
                candidate = _today + timedelta(days=delta)
                # Align to 14-day cadence from last known date
                since_last = (candidate - last_date).days
                # Round to nearest 14-day multiple from last_date
                periods = round(since_last / 14)
                next_date = last_date + timedelta(days=max(14, periods * 14))
                # Ensure it's strictly after today (minus grace for bills)
                while next_date <= _today - _grace:
                    next_date += timedelta(days=14)
            elif 26 <= avg_interval <= 35:
                # Monthly — anchor to day-of-month (existing logic).
                #
                # Upper bound raised from 33 to 35 on 2026-08-27. A weekday-
                # anchored monthly bill (e.g. "last Friday of the month",
                # see `_monthly_anchor`) genuinely spans up to 35 calendar
                # days between consecutive occurrences, not just the
                # ~28-31 days a fixed-day-of-month bill sees. With 3+
                # occurrences in view that variance averages out comfortably
                # inside the old 26-33 band (Kevin's own last-Friday STOs
                # averaged 31.5 over Jun/Jul), but the day BEFORE a payday,
                # the 90-day window can hold only the newest 2 occurrences,
                # and 2 points give a single raw interval with nothing to
                # average against — for these series that single interval is
                # exactly 35, one day outside the old band. Missing this
                # branch didn't just blur the projected date, it pushed the
                # mirrored internal-inflow credit (see `internal_inflows`)
                # a further week out than the naive `else` branch below
                # would predict, past the at-risk walk's payday-window
                # cutoff, so HSBC/NatWest/Monzo read as short again even
                # after the trusted-category fix restored detection. 35 is
                # not an arbitrary widening: it already IS this function's
                # own outer acceptance ceiling (see the `avg_interval > 35`
                # rejection above), so nothing that reaches this branch was
                # ever excluded from being "monthly" in the first place,
                # it was just being routed to the dumber fallback below.
                if is_income and _config.get("type", "calendar_month") != "calendar_month":
                    # Income with a determinate payday: use pay period config
                    from app.services.pay_period import _next_payday
                    next_date = _next_payday(_today, _config)
                else:
                    # Anchor on the bill's NOMINAL due day (derived from the
                    # whole series), not `last_date.day` — the day the most
                    # recent payment happened to POST. See `_monthly_anchor`
                    # for why that distinction matters: a weekend/holiday
                    # posting delay used to ratchet forward permanently, and
                    # a 29th/30th/31st bill clamped by a short month never
                    # climbed back once longer months returned. Re-deriving
                    # the target day from the fixed anchor on every step
                    # (rather than from the previous, possibly-clamped
                    # `next_date`) fixes both.
                    anchor = None if is_income else _payday_anchor(dates, _config)
                    if anchor is None:
                        anchor = _monthly_anchor(dates)
                    monthly_anchor_desc = anchor
                    next_date = _advance_month_to_anchor(last_date, anchor)
                    # If still in the past or today (minus grace for bills), advance one more month
                    while next_date <= _today - _grace:
                        next_date = _advance_month_to_anchor(next_date, anchor)
            else:
                next_date = last_date + timedelta(days=round(avg_interval))
                while next_date <= _today - _grace:
                    next_date += timedelta(days=round(avg_interval))
        # Attribute the pattern to the account its transactions actually
        # landed in (see `_majority_landing_account`'s docstring).
        attributed_acct = _majority_landing_account(items)
        results.append({
            "key":          key,
            # `key` is the opaque payer identity. Preserve it for every
            # action contract, but retain a label from the original bank
            # descriptor for UI consumers before the identity is serialised.
            "display_name": _income_display_name(items) if is_income else None,
            "avg_interval": round(avg_interval, 1),
            "avg_amount":   round(avg_amount, 2),
            "last_date":    last_date,
            "next_date":    next_date,
            "monthly_anchor": monthly_anchor_desc,
            "occurrences":  len(items),
            # G446: provenance only, captured from the detector's own rows.
            **({"income_history": _income_history(items)} if is_income else {}),
            "account_id":   attributed_acct,
            "amounts_recent": amounts_recent,
            "category":     bucket_cat,
            # Non-serialised extras consumed only by app.services.recurring_judge
            # — `_serialise_pattern` never copies these into the cached doc, so
            # they add no persisted shape. `trusted_bypass_reason` is what makes
            # a series SUSPECT (see recurring_judge.is_suspect); occurrences_detail
            # is the raw per-occurrence evidence a judge (or a human) would want.
            "trusted_bypass_reason": trusted_bypass_reason,
            "occurrences_detail": [
                {"date": _d2date(_t["date"]).isoformat(), "amount": round(abs(float(_t.get("amount", 0))), 2)}
                for _t in sorted(items, key=lambda t: t["date"])
            ],
        })
    return results


def _raw_income_stream_map(income_streams: list | None) -> dict[str, dict]:
    """Key -> stream map over the FULL `income_streams` list, no status
    filter (unlike `_build_confirmed_income_map`) -- used where a caller
    needs to look up a stream's status/amount regardless of whether it is
    confirmed, suggested or rejected (e.g. `compute_safe_to_spend`'s
    income_suggestion step, which explicitly excludes confirmed/rejected
    streams from its own candidate list). Same malformed-entry guard: a
    non-dict entry or one missing "key" is skipped, not raised on
    (G158 2026-09-24 review).
    """
    return {
        _s["key"]: _s for _s in (income_streams or [])
        if isinstance(_s, dict) and _s.get("key")
    }


def _build_confirmed_income_map(income_streams: list | None) -> dict[str, dict]:
    """Build the key -> confirmed-stream map both `_detect_recurring`'s
    `confirmed_income` param and `_confirmed_income_fallback` key off, from
    the user's raw `preferences.income_streams` list.

    Defensive against a malformed entry -- not a dict (a stray string/None
    from a partial migration write), or a dict missing "key" -- either of
    which would otherwise raise on the bracket access this replaced
    (`_s["key"]`) and crash Safe to Spend for that user. The entry is
    skipped instead (G158 follow-up, 2026-09-24 review).
    """
    out: dict[str, dict] = {}
    for _s in (income_streams or []):
        if not isinstance(_s, dict):
            continue
        _key = _s.get("key")
        if _key and _s.get("status") == "confirmed" and _s.get("schedule"):
            out[_key] = _s
    return out


def _within_pct_tolerance(a: float, b: float, pct: float = 0.15) -> bool:
    """Same tolerance rule `_compute_cashflow_patterns`'s locally-scoped
    `_within_15pct` uses for its own recurring-spend dedupe (that one is a
    closure over `recurring_spend`/`single_debits`, not importable from a
    module-level function) -- kept as one module-level helper so
    `_confirmed_income_fallback`'s dedupe guard (G158 2026-09-24 review) can
    reuse the identical maths rather than drift from it.
    """
    ref = max(abs(a), abs(b))
    return ref == 0 or abs(a - b) / ref <= pct


def _confirmed_income_fallback(
    recurring_income: list[dict],
    confirmed_income_map: dict[str, dict],
    dismissed: set | frozenset,
    today: _date,
    credits_by_key: dict[str, list] | None = None,
    latest_credit_by_key: dict[str, dict] | None = None,
    unattributed_credits: list[dict] | None = None,
    attachments_log: list[dict] | None = None,
) -> list[dict]:
    """G158: a stream the user explicitly confirmed must keep forecasting even
    when `_detect_recurring`'s own window/floor loses it -- e.g. the flat
    90-day income window sliding past an older occurrence the day before
    payday, or a payroll reference change so different from the confirmed
    stream's own raw key that even `resolve_confirmed_alias`'s token-set
    match can't bridge it. Pure and Mongo-free so it is unit-testable on its
    own: takes the ALREADY dismissed-filtered `recurring_income` list, the
    confirmed-stream map keyed the same way `_detect_recurring`'s
    `confirmed_income` param is (see the `_confirmed_income_map` build
    above), the dismissed-key set, and `today`. `credits_by_key` (series_key
    -> matching credit txns, same grouping `_detect_recurring` itself
    buckets by) is optional and only feeds the synthesised `occurrences`/
    `amounts_recent` fields; omit it (as the unit tests below do) and those
    come back empty/zero.

    `latest_credit_by_key` (series_key -> the single newest credit txn under
    that key, from whatever wider window the caller already has loaded, e.g.
    the 180-day `credits_180`) is a CANDIDATE for `account_id` attribution
    (below) when `credits_by_key` holds nothing for a key -- a confirmed
    stream can be real and current while still having no credit inside the
    narrower matching window. G157 review fix (blocker 2, independent
    review of a165200d): this candidate is no longer trusted on key
    equality alone (the original G160 shape) -- it is offered to the SAME
    evidence-gated `deterministic_match` step build step 2/3 uses, so
    attribution is always per matched credit, never inferred merely because
    the key matches. Its own account is kept as a hint so a genuine account
    CHANGE (the final attribution lands somewhere else) can be flagged via
    `account_changed_from_usual` rather than silently accepted. Optional;
    omit it and that candidate is simply unavailable, same as
    `credits_by_key`.

    G157 replaces the old G174 heuristic (a detected entry landing within 3
    days AND within 15% of amount was treated as the same payer and
    suppressed) with a PAYER-IDENTITY alias pass: any `recurring_income`
    entry `resolve_confirmed_alias` recognises as this stream by token
    identity gets `confirmed_alias` stamped on it (in place, so the caller's
    own `recurring_income` list carries the stamp too) and the stream is
    skipped here rather than double-synthesised. Date/amount proximity alone
    is no longer evidence of a shared payer -- see `deterministic_match`'s
    docstring for why (the G174 couple-on-similar-paydays failure).

    G157 build step 2/3: when a confirmed stream has NO evidence at all (no
    in-window match, no wider-window credit, no payer-identity alias),
    `unattributed_credits` (income-sized credits the caller has already
    established are not part of any OTHER detected/confirmed series) is
    scanned via `deterministic_match` for one that plausibly belongs to this
    stream's payer. A CONFIDENT match attaches the credit (recorded onto
    `attachments_log`, which the caller persists to
    `income_payer_attachments_col`); an AMBIGUOUS one is recorded on
    `attachments_log` too but never attached here -- the caller routes it to
    the judge model as a suggestion the user confirms, exactly like every
    other evidence-gated engine suggestion in this codebase (never an
    unexplained auto-decision). Both params are optional; omit them and this
    step is simply unavailable, same as `credits_by_key`.

    G157 build step 4: every synthesised entry carries `missed_cycles`
    (float) and `lapsed` (bool, `missed_cycles` at least 2 full expected
    cycles for a monthly stream, scaled for other cadences -- see
    `app/services.income_payer.is_lapsed`) instead of ever dropping to zero.
    A lapsed stream still forecasts at its confirmed cadence/amount; callers
    (the companion ask pipeline) use `lapsed` to raise the payday-
    confirmation ask, not to hide the forecast.

    Returns entries in the SAME dict shape `_detect_recurring` produces for
    an income series (see its `results.append` above), so a synthesised
    entry can be appended straight onto `recurring_income` and flow through
    `_serialise_pattern`/`upcoming_income`/`payday_income` exactly like a
    detected one. The one addition is `source: "confirmed"`, a marker so
    downstream code and tests can tell a synthesised entry from a detected
    one; nothing currently reads it, it is deliberately inert until
    something needs to.
    """
    credits_by_key = credits_by_key or {}
    latest_credit_by_key = latest_credit_by_key or {}
    unattributed_credits = list(unattributed_credits or [])

    # G157: payer-identity alias pass, replacing the old date/amount dedupe
    # heuristic. Mutates the `recurring_income` dicts in place (stamping
    # `confirmed_alias`) exactly as the old heuristic did, so every existing
    # caller/consumer of that field (`income_credit_ok`, `_late_reliable_income`)
    # is unaffected by this rewrite.
    #
    # Two sets: `aliased_raw_keys` is first-wins -- only the raw key that
    # actually won the `confirmed_alias` STAMP on a given detected entry
    # (one entry, one stamp). `covered_raw_keys` is broader: every raw key
    # that token-matches SOME detected entry, including a second confirmed
    # stream whose own raw text happens to tokenise identically to the
    # winner's (a pathological duplicate-confirm case, G174 finding 2) --
    # that second stream is still the SAME real-world payer, already
    # accounted for by the winner's synthesis-or-detection, so its own
    # synthesis must be suppressed too even though it holds no stamp.
    aliased_raw_keys: set[str] = set()
    covered_raw_keys: set[str] = set()
    for r in recurring_income:
        _existing_alias = r.get("confirmed_alias")
        if _existing_alias:
            aliased_raw_keys.add(_existing_alias)
            covered_raw_keys.add(_existing_alias)
            continue
        _resolved = _resolve_confirmed_alias(confirmed_income_map, r.get("key", ""))
        if _resolved is None:
            continue
        raw_key, _stream = _resolved
        covered_raw_keys.add(raw_key)
        # First-wins, same rule the old heuristic used (G174 finding 2):
        # once a raw key is claimed by one detected entry, a second entry
        # that also happens to alias-match logs a collision rather than
        # re-stamping (astronomically unlikely with exact token-set
        # matching, kept as a defensive guard, not a load-bearing path).
        if raw_key in aliased_raw_keys:
            logger.warning(
                "G157 confirmed-income alias collision: stream %s already "
                "claimed by another detected entry, leaving entry %s unaliased",
                _stable_stream_id(raw_key), _stable_stream_id(r.get("key", "")),
            )
            continue
        r["confirmed_alias"] = raw_key
        aliased_raw_keys.add(raw_key)
        logger.info(
            "G157 confirmed-income alias: detected entry (series %s) recognised "
            "as confirmed stream %s by payer identity, not date/amount proximity",
            _stable_stream_id(r.get("key", "")), _stable_stream_id(raw_key),
        )

    # Pathological duplicate-confirm case (G174 finding 2): a second raw key
    # not itself resolved above, but whose tokens match a COVERED key's
    # tokens, is the same payer already accounted for -- cover it too.
    for _key, _ in confirmed_income_map.items():
        if _key == "manual" or _key in covered_raw_keys:
            continue
        _key_tokens = _payer_tokens(_key)
        if _key_tokens and any(_payer_tokens(_ck) == _key_tokens for _ck in covered_raw_keys):
            covered_raw_keys.add(_key)

    used_candidate_ids: set = set()
    fallback: list[dict] = []
    for key, stream in confirmed_income_map.items():
        # `manual` has no transaction history to key off and today's
        # forecast plumbing does not honour it (grep confirms no reader) --
        # out of scope here, see G158's own note.
        if key == "manual" or stream.get("status") != "confirmed":
            continue
        if key in covered_raw_keys or key in dismissed:
            continue
        schedule = stream.get("schedule")
        if not schedule:
            continue
        try:
            next_date = _next_occ_svc(schedule, today)
        except (KeyError, ValueError, TypeError):
            # TypeError: a truthy but non-dict schedule (e.g. a stray
            # string) -- `schedule["type"]` raises TypeError, not KeyError,
            # for a non-mapping subscript (G158 follow-up).
            continue
        avg_amount = stream.get("avg_amount")
        if avg_amount is None:
            continue
        # Attribute the synthesised entry to a landing account with the
        # same precedence `income_credit_ok`'s per-account check needs to
        # actually see it -- otherwise it fails attribution on the very
        # first line, before it ever reaches the confirmed-stream clause,
        # and a confirmed salary is silently invisible to every per-account
        # simulation (cover plan, at-risk badge, source walks) even though
        # the pooled forecast already counts it.
        #   1. Majority landing account of the matched (in-window) credits,
        #      same rule `_majority_landing_account` gives a detected
        #      series -- the strongest evidence, real transactions inside
        #      the window this fallback is actually forecasting from.
        #   2. No in-window match: fall through to the G157 deterministic-
        #      attach step below (payer identity, evidence-gated) -- which
        #      now ALSO considers the wider-window "latest credit under this
        #      exact key" candidate (`latest_credit_by_key`) as just one
        #      more candidate to run through the SAME evidence gate, not a
        #      blindly-trusted attribution (G157 review fix, blocker 2: the
        #      original G160 shape set `attributed_acct` from this
        #      candidate's account with no amount/cadence/account check at
        #      all, which meant this branch was already non-None by the
        #      time the deterministic-attach step below ran, so that step
        #      never even fired for a stream with a stale credit under its
        #      old key).
        matching = sorted(credits_by_key.get(key, []), key=lambda t: t["date"])
        attributed_acct = _majority_landing_account(matching)

        # Real evidence of where this stream's payer has USUALLY landed --
        # kept only as a HINT for the account-change check below, never
        # used to set `attributed_acct` directly.
        _latest_under_key = latest_credit_by_key.get(key)
        _usual_account_hint = (
            str(_latest_under_key.get("account_id", "") or "") or None
            if _latest_under_key is not None else None
        )

        # G157 build step 2/3: still no in-window evidence -- scan the
        # wider-window candidate (if any) plus whatever unattributed
        # income-sized credits the caller found, for a deterministic payer
        # match. Only ever attaches on "confident"; an "ambiguous" verdict
        # is logged for the caller's judge step and left unattached.
        account_changed_from_usual = False
        if not matching and attributed_acct is None:
            _candidate_pool = list(unattributed_credits)
            if _latest_under_key is not None:
                _candidate_pool = [_latest_under_key] + _candidate_pool
            for cand in _candidate_pool:
                cand_id = str(cand.get("_id") or id(cand))
                if cand_id in used_candidate_ids:
                    continue
                verdict = _income_deterministic_match(key, stream, cand, today, stream_account_id=None)
                if verdict is None:
                    continue
                if attachments_log is not None:
                    attachments_log.append({
                        "stream_id": _stable_stream_id(key),
                        "credit_id": cand_id,
                        "decision": verdict["decision"],
                        "evidence": verdict["evidence"],
                    })
                if verdict["decision"] == "confident":
                    matching = [cand]
                    attributed_acct = str(cand.get("account_id") or "") or None
                    used_candidate_ids.add(cand_id)
                    logger.info(
                        "G157 deterministic payer attach: stream %s <- credit %s "
                        "(confident, evidence %r)",
                        _stable_stream_id(key), cand_id, verdict["evidence"],
                    )
                    break
            # G157 review fix (blocker 2): the credit that ends up attached
            # (via ANY candidate that cleared the evidence gate, including
            # `_latest_under_key` itself) may land in a DIFFERENT account
            # than this stream has usually been seen in -- that is exactly
            # "your pay seems to land somewhere new", never something to
            # silently infer. When the same credit IS the usual-account
            # hint (the ordinary case: the stale credit under the exact old
            # key clears the gate on its own evidence), the two trivially
            # agree and nothing is flagged.
            if (
                attributed_acct is not None
                and _usual_account_hint is not None
                and attributed_acct != _usual_account_hint
            ):
                account_changed_from_usual = True
        last_date = None
        last_seen = stream.get("last_seen")
        if last_seen:
            try:
                last_date = _date.fromisoformat(str(last_seen)[:10])
            except ValueError:
                last_date = None
        # G157 build step 4: missed-cycles lapse marker, replacing any fixed
        # day-count cutoff. `last_date` here is the best evidence of "when
        # did a credit last land" this function has -- the most recent
        # in-window/wider-window/deterministically-attached match's date if
        # any, else the stream's own stored `last_seen`.
        _last_credit_date = (matching[-1]["date"] if matching else None)
        if _last_credit_date is not None and hasattr(_last_credit_date, "date"):
            _last_credit_date = _last_credit_date.date()
        if _last_credit_date is None:
            _last_credit_date = last_date
        lapsed = _income_is_lapsed(schedule, _last_credit_date, today)
        cycles_missed = _income_missed_cycles(schedule, _last_credit_date, today)
        amounts_recent = [
            round(abs(float(_t.get("amount", 0))), 2) for _t in matching[-3:]
        ]
        fallback.append({
            "key":          key,
            # A legacy confirmed key is original bank text and can be a
            # last-resort label. A newly-confirmed payer key contains `::`;
            # never present that collapsed identity as if it were a merchant.
            "display_name": _income_display_name(
                matching, fallback=key if "::" not in key else None,
            ),
            "avg_interval": None,
            "avg_amount":   round(float(avg_amount), 2),
            "last_date":    last_date,
            "next_date":    next_date,
            "monthly_anchor": None,
            "occurrences":  len(matching),
            "income_history": _income_history(matching),
            "account_id":   attributed_acct,
            "amounts_recent": amounts_recent,
            "category":     "Income",
            "trusted_bypass_reason": None,
            "occurrences_detail": [
                {
                    "date": (_t["date"].date() if isinstance(_t["date"], datetime) else _t["date"]).isoformat(),
                    "amount": round(abs(float(_t.get("amount", 0))), 2),
                }
                for _t in matching
            ],
            "source": "confirmed",
            "lapsed": lapsed,
            "missed_cycles": round(cycles_missed, 2),
            # G157 review fix (blocker 2): True when the credit actually
            # attached (build step 2's deterministic match) landed in a
            # DIFFERENT account than this stream's own usual one -- the
            # companion ask pipeline raises "your pay seems to land
            # somewhere new" for this, rather than the old G160 shape's
            # silent account inference.
            "account_changed_from_usual": account_changed_from_usual,
            # The usual account itself, ONLY when `account_changed_from_
            # usual` is True (None otherwise -- nothing to compare) -- lets
            # the companion ask name both accounts by display name without
            # re-deriving this hint itself.
            "usual_account_id": _usual_account_hint if account_changed_from_usual else None,
        })
    return fallback


async def _process_income_payer_attachments(
    uid: str, attachments: list[dict], today: _date,
) -> None:
    """Persist every payer-match evidence record `_confirmed_income_fallback`'s
    deterministic-attach step produced (G157 build step 2), and route each
    "ambiguous" one to the judge model as a suggestion (build step 3) --
    never auto-attached, the SAME evidence-gated shape
    app/services/recurring_judge.py already uses for its own trusted-
    category scrutiny pass. Logs the STABLE stream id only (never the raw
    key/reference -- see `income_payer.stable_stream_id`'s docstring)."""
    from app.db.collections import income_payer_attachments_col
    for att in attachments:
        doc = {**att, "user_id": uid, "logged_at": datetime.now(timezone.utc)}  # naive-ok: audit instant, not a calendar day
        try:
            await income_payer_attachments_col.update_one(
                {"user_id": uid, "stream_id": att["stream_id"], "credit_id": att["credit_id"]},
                {"$set": doc},
                upsert=True,
            )
        except Exception:
            logger.warning(
                "income_payer_attachments write failed for %s (non-fatal)", uid, exc_info=True,
            )
        if att.get("decision") == "ambiguous":
            if not _recurring_judge.model_calls_allowed():
                _recurring_judge.note_model_work_pending(uid)  # E18: the worker judges it
                continue
            await _judge_income_payer_match(uid, att)


async def _judge_income_payer_match(uid: str, attachment: dict) -> None:
    """G157 build step 3: 'same payer or a new one', with the deterministic
    evidence in the prompt. Fails open (no verdict written) on any error,
    missing key, non-200, or unparsable reply -- the deterministic-match
    step already refused to auto-attach on this evidence, so failing open
    here simply leaves the suggestion unresolved, it never regresses to an
    unexplained auto-attach. Recorded under its own pipeline name in
    `llm_usage` via `openrouter_chat`'s own accounting -- see
    app/core/llm.py's `record_llm_usage`."""
    if not OPENROUTER_API_KEY:
        return
    try:
        prompt = (
            "You are a UK personal finance analyst. A detected bank credit MIGHT "
            "belong to the same payer as a user's confirmed income stream (e.g. a "
            "salary whose payment reference changed), but the deterministic "
            "evidence alone is not conclusive. Decide: same payer, or a new, "
            "different one?\n\n"
            f"Evidence:\n{json.dumps(attachment.get('evidence', {}), indent=2, default=str)}\n\n"
            "Reply with STRICT JSON only, no other text: "
            '{"same_payer": true or false, "confidence": 0 to 1, "reason": "<one plain '
            'sentence, no em-dashes, safe to show the user>"}'
        )
        async with httpx.AsyncClient(timeout=15) as client:
            r = await openrouter_chat(
                {"model": "anthropic/claude-haiku-4-5", "max_tokens": 200,
                 "messages": [{"role": "user", "content": prompt}]},
                user_id=uid, pipeline="income_payer_judge", client=client,
            )
        if r.status_code != 200:
            return
        content = r.json()["choices"][0]["message"]["content"].strip()
        m = re.search(r"\{.*\}", content, re.DOTALL)
        if not m:
            return
        verdict = json.loads(m.group(0))
        if "same_payer" not in verdict:
            return
        from app.db.collections import income_payer_attachments_col
        await income_payer_attachments_col.update_one(
            {"user_id": uid, "stream_id": attachment["stream_id"], "credit_id": attachment["credit_id"]},
            {"$set": {
                "judge_same_payer": bool(verdict["same_payer"]),
                "judge_confidence": float(verdict.get("confidence", 0.5)),
                "judge_reason": str(verdict.get("reason", "")).strip(),
                "judged_at": datetime.now(timezone.utc),  # naive-ok: audit instant, not a calendar day
            }},
        )
    except Exception:
        logger.info(
            "income_payer_judge call failed for %s, leaving suggestion unresolved "
            "(non-fatal, fails open)", uid, exc_info=True,
        )


def _prev_scheduled_occurrence(schedule: dict, today: _date, lookback_days: int = 45) -> _date | None:
    """The latest schedule occurrence strictly BEFORE `today` — walks
    `next_occurrence` (which returns the next date strictly AFTER the date
    it's given) forward from `today - lookback_days` until it reaches or
    passes `today`, keeping the last one that was still short of it.
    Returns None when the schedule can't be stepped at all (malformed) or
    has no such occurrence inside the lookback window (a brand-new
    schedule, or one whose cadence is wider than the window).
    """
    cursor = today - timedelta(days=lookback_days)
    prev: _date | None = None
    for _ in range(lookback_days + 5):  # safety bound: far more steps than any real cadence needs
        try:
            nxt = _next_occ_svc(schedule, cursor)
        except (KeyError, ValueError, TypeError):
            break
        if nxt >= today:
            break
        prev = nxt
        cursor = nxt
    return prev


def _credit_date(t: dict) -> _date:
    d = t.get("date")
    return d.date() if isinstance(d, datetime) else d


def _income_credit_landed(
    avg_amount: float,
    account_id: str | None,
    prev_expected: _date,
    today: _date,
    income_credits_180: list[dict],
) -> bool:
    """Shared by both branches of `_late_reliable_income`: did a credit
    matching `avg_amount` (AMOUNT BAND, `_within_pct_tolerance`, 15 percent)
    land in `account_id` inside `[prev_expected - OBSERVATION_LOOKBACK_DAYS,
    today]`? Deliberately NOT matched by series key — a payroll reference
    change forks the series key (the exact G157 bug the confirmed branch
    stands in for until that lands), so matching on key would report a
    stream lapsed the moment its payer's reference changes, even though the
    money landed under a different key. `account_id is None` means no
    per-account simulation ever credited this entry anyway, so match on
    amount and date alone.
    """
    lo = prev_expected - timedelta(days=OBSERVATION_LOOKBACK_DAYS)
    return any(
        _within_pct_tolerance(abs(float(c.get("amount") or 0)), float(avg_amount))
        and lo <= _credit_date(c) <= today
        and (account_id is None or str(c.get("account_id") or "") == str(account_id))
        for c in income_credits_180
    )


def _late_reliable_income(
    confirmed_income_map: dict[str, dict],
    recurring_income: list[dict],
    income_credits_180: list[dict],
    today: _date,
) -> list[dict]:
    """G163's interim lapse signal (until G157's own payer-matcher replaces
    it), widened by G167 to cover every income population `income_credit_ok`
    will actually credit into a per-account walk, not just confirmed
    streams — otherwise a merely-DETECTED but reliable pattern (3+
    occurrences, stable amounts — see `_income_pattern_reliable`) suppresses
    an at-risk warning on the day it's expected without ever being named
    when it fails to land. Kevin, 2026-09-24, on the original confirmed-only
    signal: "the AI should know money is coming in so perhaps I shouldn't
    flag this, it only becomes a problem the day after." Lapse = expected
    date + 1 day with no matching credit — pure and Mongo-free, unit-tested
    directly in tests/test_expected_income_cover.py.

    Decision (Fable, 2026-09-25, G167): the credit gate itself
    (`income_credit_ok`) stays exactly as it is — tightening it to
    confirmed-only would paint bills red on the very day a reliable
    unconfirmed payment lands, the complaint G163 fixed. Instead, every
    stream reliable enough to suppress a warning is accounted for in copy,
    confirmed or not.

    Two sources, same output shape plus a `"source"` field so callers/copy
    can tell them apart:

      - "confirmed": unchanged from the original signal. For each confirmed
        stream with a schedule and `avg_amount`:
          - `prev_expected` (`_prev_scheduled_occurrence`) is the most
            recent occurrence strictly before `today`; a stream with none
            (too new, or expected today or later) has nothing to have
            lapsed, so is skipped.
          - `days_late = today - prev_expected`. Once that exceeds
            PENDING_GIVE_UP_DAYS (10), this stops reporting the stream as
            late: by then G157's own missed-cycles rule and
            payday-confirmation ask take over, and
            `_confirmed_income_fallback`'s own `next_date` has already
            rolled on to the FOLLOWING cycle (see its docstring), which is
            what lets the per-account walks go negative on their own past
            that point without this signal's help. This branch's job is
            only the narrow window between "just missed" and "the
            forecasting machinery has already moved on".
          - `account_id` on each `confirmed_income_map` entry is expected to
            already carry the attribution the matching `recurring_income`
            entry landed in (the raw `preferences.income_streams` entry
            itself has no account_id — the caller merges this in; see the
            `_compute_cashflow_patterns` call site).

      - "detected": a `recurring_income` entry whose key is NOT in
        `confirmed_income_map` (skipped by key membership, not by the
        item's own presence/absence of a `source` field — a confirmed
        stream's `recurring_income` entry, real detected occurrences or the
        G158 synthesised fallback, carries no dependable marker of its own,
        so the confirmed map is the authoritative split) and which clears
        `_income_pattern_reliable`. `prev_expected`:
          - MONTHLY cadence (`26 <= avg_interval <= 35` — the same band
            `_detect_recurring` gates its own monthly branch on, so this
            reliably tells whether the entry's `monthly_anchor` field is a
            real anchor or just the unused default): EXACT, not an
            approximation. `_detect_recurring`'s `next_date` there is built
            by `_advance_month_to_anchor(last_date, anchor)`, then
            repeatedly re-advanced a month at a time until strictly after
            today. `_retreat_month_to_anchor(next_date, anchor)` — the
            mirror image, one month back, same anchor — lands on exactly
            the value that stepping sequence held one step earlier,
            whichever anchor shape `monthly_anchor` carries (int
            day-of-month, `None` for EOM, or the `{"weekday", "nth"}`
            dict). This is the case worth being exact about: an anchor
            near month-end (e.g. the 31st) clamped into a shorter month
            can otherwise be off by a few days, which is a meaningful
            fraction of PENDING_GIVE_UP_DAYS.
          - Every other cadence (weekly `6-10`, biweekly `11-18`, or the
            generic fallback outside every named band): kept as
            `next_date - round(avg_interval)` days, same as before this
            review round. This remains an approximation for weekly/
            biweekly specifically — `_detect_recurring` actually re-anchors
            those on a fixed 7-day/14-day step from the series' modal
            weekday, not literally `avg_interval` itself — bounded to
            within a day or two, same as it always was. (For the generic
            fallback band alone, `_detect_recurring` genuinely does step by
            `round(avg_interval)`, so this is already exact there too.)
            Exact weekday-anchored stepping for weekly/biweekly was scoped
            out of this round: the monthly case is where day-clamping
            produces the largest drift, and this signal is an interim
            stand-in pending G157 regardless.

    Returns `{"key", "label", "amount", "expected_date", "days_late",
    "account_id", "source"}` for every stream/pattern that has genuinely
    lapsed.
    """
    out: list[dict] = []

    for key, stream in confirmed_income_map.items():
        if key == "manual" or stream.get("status") != "confirmed":
            continue
        schedule = stream.get("schedule")
        if not schedule:
            continue
        avg_amount = stream.get("avg_amount")
        if avg_amount is None:
            continue
        prev_expected = _prev_scheduled_occurrence(schedule, today)
        if prev_expected is None:
            continue
        days_late = (today - prev_expected).days
        if days_late > PENDING_GIVE_UP_DAYS:
            continue
        account_id = stream.get("account_id")
        if _income_credit_landed(avg_amount, account_id, prev_expected, today, income_credits_180):
            continue
        out.append({
            "key": key,
            "label": income_merchant_label(key),
            "amount": round(float(avg_amount), 2),
            "expected_date": prev_expected.isoformat(),
            "days_late": days_late,
            "account_id": account_id,
            "source": "confirmed",
        })

    for item in recurring_income:
        key = item.get("key")
        if not key or key in confirmed_income_map:
            continue  # confirmed streams are reported by the branch above only
        # G174: a detected entry standing in for a confirmed stream under a
        # changed payroll reference (`confirmed_alias`, stamped by
        # `_confirmed_income_fallback`'s dedupe guard) is the SAME payer the
        # branch above already considers under the confirmed key -- reporting
        # it again here as a second, unrelated "detected" lapse would double-
        # report one missed payday as two.
        if item.get("confirmed_alias") in confirmed_income_map:
            continue
        if not _income_pattern_reliable(item):
            continue
        avg_amount = item.get("avg_amount")
        avg_interval = item.get("avg_interval")
        next_date = item.get("next_date")
        if avg_amount is None or avg_interval is None or next_date is None:
            continue
        if isinstance(next_date, datetime):
            next_date = next_date.date()
        elif isinstance(next_date, str):
            next_date = _date.fromisoformat(next_date)
        avg_interval_f = float(avg_interval)
        if 26 <= avg_interval_f <= 35:
            # Monthly-anchored: exact mirror of `_detect_recurring`'s own
            # forward stepping — see this function's docstring.
            prev_expected = _retreat_month_to_anchor(next_date, item.get("monthly_anchor"))
        else:
            prev_expected = next_date - timedelta(days=round(avg_interval_f))
        if prev_expected >= today:
            continue  # own cadence says nothing was due yet
        days_late = (today - prev_expected).days
        if days_late > PENDING_GIVE_UP_DAYS:
            continue
        account_id = item.get("account_id")
        if _income_credit_landed(avg_amount, account_id, prev_expected, today, income_credits_180):
            continue
        out.append({
            "key": key,
            "label": income_merchant_label(key),
            "amount": round(float(avg_amount), 2),
            "expected_date": prev_expected.isoformat(),
            "days_late": days_late,
            "account_id": account_id,
            "source": "detected",
        })

    return out


def _income_pattern_reliable(item: dict) -> bool:
    """The RELIABILITY half of `income_credit_ok`'s two-part gate, extracted
    so `_late_reliable_income` (G167) can find every DETECTED (unconfirmed)
    income pattern reliable enough to be credited into a per-account walk in
    the first place, without the two predicates being able to drift apart —
    a stream must never be reliable enough to silently suppress an at-risk
    warning while failing the bar that decides whether it explains itself
    when it lapses.

    3+ occurrences with stable recent amounts (max/min ≤ 1.5 over the last
    3). Two-occurrence self-transfer patterns ("From <own name>") fail this
    gate by construction. Deliberately says nothing about attribution
    (matching `account_id`) or user confirmation — those are
    `income_credit_ok`'s other two gates, callers of this predicate apply
    their own.
    """
    if (item.get("occurrences") or 0) < 3:
        return False
    amts = [float(a) for a in (item.get("amounts_recent") or []) if a and float(a) > 0]
    if len(amts) < 2:
        return False
    return max(amts) / min(amts) <= 1.5


# G359: a brand-new account (or one rebuilt after erasure) has no confirmed
# stream and, on a flat 90-day window, only two sightings of a monthly salary,
# so `_income_pattern_reliable` (3+) never clears. A STEADY salary is the
# conservative middle: two sightings, near-identical amounts, the user's own
# pay rhythm, the largest regular credit on its account, due this window.
# Interval ranges (days, inclusive) per `period_rhythm_label`, widened by the
# 3-day tolerance the rhythm allows (monthly 28-31, weekly 7, fortnightly 14).
_STEADY_INTERVAL_DAYS = {
    "monthly": (25, 35),
    "weekly": (4, 10),
    "every 2 weeks": (11, 17),
    "every 4 weeks": (25, 31),
}
_STEADY_AMOUNT_TOLERANCE = 0.10


def _steady_salary_candidate(
    item: dict,
    pay_cfg: dict | None,
    all_income_items: list[dict],
    today: _date | None = None,
) -> bool:
    """True when `item` is a STEADY salary candidate (G359): all of

      - occurrences >= 2 and the last two amounts within 10% of each other;
      - the series interval (`avg_interval`, which for a two-sighting series is
        exactly the gap between them) matches the user's pay rhythm within
        +/-3 days (`period_rhythm_label`: monthly 25-35, weekly 4-10,
        fortnightly 11-17, four-weekly 25-31; no clean rhythm means never steady);
      - it is the largest regular (2+ occurrences) credit on its account;
      - its next expected date is on or before the next payday (this window).

    Says nothing about attribution to a given account (`income_credit_ok`
    applies that) or confirmation. Missing fields (stale cache docs) read as
    not steady: conservative by construction.
    """
    from app.services.pay_period import _next_payday, period_rhythm_label

    if not pay_cfg or not item.get("account_id"):
        return False
    if str(item.get("category") or "") == "Transfer":
        return False
    if (item.get("occurrences") or 0) < 2:
        return False
    amts = [float(a) for a in (item.get("amounts_recent") or []) if a and float(a) > 0]
    if len(amts) < 2:
        return False
    last, prev = amts[-1], amts[-2]
    if abs(last - prev) / max(last, prev) > _STEADY_AMOUNT_TOLERANCE:
        return False
    interval = item.get("avg_interval")
    bounds = _STEADY_INTERVAL_DAYS.get(period_rhythm_label(pay_cfg) or "")
    if interval is None or bounds is None or not (bounds[0] <= float(interval) <= bounds[1]):
        return False
    try:
        expected = _date.fromisoformat(str(item.get("expected_date"))[:10])
    except (TypeError, ValueError):
        return False
    _today = today or timeutil.user_today()
    if expected < _today or expected > _next_payday(_today, pay_cfg):
        return False
    mine = float(item.get("amount") or amts[-1])
    for other in all_income_items:
        if other is item or other.get("name") == item.get("name"):
            continue
        if str(other.get("account_id") or "") != str(item.get("account_id")):
            continue
        if (other.get("occurrences") or 0) < 2:
            continue
        if float(other.get("amount") or 0) > mine:
            return False
    return True


def income_credit_basis(item: dict, account_id: str, confirmed_keys: set | frozenset = frozenset()) -> str | None:
    """Why `item` may be credited to `account_id`'s walk: "confirmed",
    "reliable", "steady" (G359, needs the `steady_salary` stamp from
    `stamp_credit_basis`), or None when it may not be credited."""
    if not account_id or str(item.get("account_id") or "") != str(account_id):
        return None
    if item.get("name") in confirmed_keys or item.get("confirmed_alias") in confirmed_keys:
        return "confirmed"
    if _income_pattern_reliable(item):
        return "reliable"
    if item.get("steady_salary") is True:
        return "steady"
    return None


def stamp_credit_basis(
    income_items: list[dict],
    pay_cfg: dict | None,
    confirmed_keys: set | frozenset = frozenset(),
    today: _date | None = None,
) -> None:
    """Stamp `steady_salary`, `credit_basis` and (for a steady credit)
    `estimated: True` on every item, in place. Idempotent."""
    for it in income_items:
        acct = str(it.get("account_id") or "")
        it["steady_salary"] = bool(acct) and _steady_salary_candidate(it, pay_cfg, income_items, today)
        it["credit_basis"] = income_credit_basis(it, acct, confirmed_keys)
        if it["credit_basis"] == "steady":
            it["estimated"] = True


def income_credit_ok(item: dict, account_id: str, confirmed_keys: set | frozenset = frozenset()) -> bool:
    """Whether a predicted income may be credited to `account_id` inside a
    PER-ACCOUNT balance simulation (cover plans, at-risk badge, source walks).

    Plans promise safety, so an income only counts when BOTH hold:
      1. Attribution — its matched history actually landed in this account
         (majority landing account, carried on the item as `account_id`).
         Broadcast-crediting predicted income to every account is how a
         self-transfer that historically landed in one bank silently
         underwrote another bank's cover plan.
      2. Reliability: a user-confirmed income stream (or one aliased to a
         confirmed stream, G174), a pattern that clears
         `_income_pattern_reliable` (3+ occurrences with stable recent
         amounts), or (G359) a STEADY salary candidate stamped by
         `stamp_credit_basis`; see `income_credit_basis`.

    Items from stale caches missing this metadata are excluded outright —
    deliberately conservative: per-account arithmetic never leans on money
    that might land elsewhere. POOLED views still count every income.
    """
    return income_credit_basis(item, account_id, confirmed_keys) is not None


def is_assessable_bill(b: dict) -> bool:
    """True when `b` (an `upcoming_bills` entry from `_build_cashflow_
    response`) carries enough real balance data to enter a running-balance
    shortfall walk.

    Excludes exactly two shapes, and no others:
      - no balance data at all (`account_balance is None` — the bill's
        account isn't in this user's own linked-account map, e.g. removed
        or currency-filtered).
      - a credit card (`is_credit_card`, computed fresh per request via
        `is_credit_card_account` inside `_build_cashflow_response`'s
        `account_map` — never a stale stored flag) — a credit limit is not
        an available balance to walk.

    Deliberately does NOT exclude a genuinely NEGATIVE `account_balance` on
    a real current/savings (debit) account. Bug fix, 2026-09-01 (owner,
    verbatim: "the Barclays account is short and it still has bills to
    cover, I thought that when the account is in a deficit penny would make
    a suggestion to cover the deficit and also the bills"): the previous
    filter also required `account_balance >= 0`, which silently dropped
    EVERY bill on an already-overdrawn current account from the shortfall
    walk. That starved step 1 of `compute_today_items` of the bill-backed
    route entirely, leaving only the narrow overdraft-only fallback
    (`_overdraft_deficits` / `_shortfall_for_destination`'s "clear to £0 +
    next bill in-window" branch, per the 2026-08-24 doctrine) — which sizes
    off the live deficit ALONE and has no way to see the bills days away.
    An overdrawn debit account's own bills must stay assessable so the walk
    can size a move that covers the deficit AND the bills together, the
    same needs arithmetic any short account gets (the negative starting
    balance simply enters `_walk_events` as the seed — no special-cased sum
    required, see that function's docstring).

    SIMS-LOCKSTEP: this predicate is the single source of truth for three
    independent `assessable_bills` filters that must agree byte-for-byte —
    `companion.compute_today_items`, this module's `at_risk_count`, and
    `spend_impact._cashflow_window` (mirrors `_walk_events` sharing the same
    discipline: one shared implementation, not three hand-copies that can
    drift). Edit assessability rules HERE, never at a call site.
    """
    return b.get("account_balance") is not None and not b.get("is_credit_card")


def _account_pool_kind(acc: dict) -> str | None:
    """Which pool `acc` structurally belongs to, by currency/type/subtype
    alone, independent of its current balance:
      - GBP-only (currency in {"GBP", ""}); anything else -> None (excluded)
      - type or subtype contains "credit" (case-insensitive) -> None
        (a credit card is a limit, not cash, and belongs to neither pool)
      - subtype contains "saving" (case-insensitive) -> "savings"
      - everything else -> "spendable" (accounts with no subtype and no
        credit marker fall back to spendable, so the figure is never
        silently zero -- covers e.g. statement-upload accounts, which
        don't populate subtype today)

    Pulled out of `_split_balances` so `_learn_transfer_destinations` can
    classify an inflow's DESTINATION account against the exact same rule
    without copy-pasting it into a second place where the two could drift.
    Balance sign is deliberately NOT part of this predicate -- whether an
    account counts as "spendable" right now (bal >= 0) is a balance-figure
    concern specific to `_split_balances`'s totals, not a question of which
    pool the account is structurally a member of.
    """
    if is_excluded(acc):
        # G231: the user chose not to count this account towards Safe to Spend.
        return None
    if str(acc.get("currency", "GBP")).upper() not in {"GBP", ""}:
        return None
    subtype = (acc.get("subtype") or "").lower()
    acc_type = (acc.get("type") or "").lower()
    if "credit" in acc_type or "credit" in subtype:
        return None
    if is_debt_account(acc):
        # A181: a loan or mortgage is owed money, never cash and never a source.
        return None
    if "saving" in subtype:
        return "savings"
    return "spendable"


def _split_balances(accs: list[dict], include_negative: bool = False) -> tuple[float, float]:
    """Split live account balances into (spendable_cash, savings_total).

    Mirrors compute_safe_to_spend's (the Home Safe-to-Spend hero) account
    classification rules exactly, so every surface that shows "spendable
    cash" agrees with every other and can never silently diverge. Pool
    membership itself (GBP-only, not a credit card, savings-subtype or not)
    is `_account_pool_kind`, above; this function adds the one rule that is
    specific to a balance TOTAL rather than pool membership: negative
    balances are excluded from both buckets (the hero tracks these
    separately as card/overdraft debt; see compute_safe_to_spend).
    """
    spendable = 0.0
    savings = 0.0
    for acc in accs:
        pool = _account_pool_kind(acc)
        if pool is None:
            continue
        bal = float(acc.get("balance") or 0)
        if bal < 0 and not include_negative:
            continue
        if pool == "savings":
            savings += bal
        else:
            spendable += bal
    return round(spendable, 2), round(savings, 2)


def _live_pool_balances(accs: list[dict]) -> dict:
    """The ONE live spendable/savings figure pair (G188).

    Home's Safe-to-Spend seeds its walk from it and `GET /cashflow` overlays
    it onto the cached response, so Home and Upcoming's runway start from the
    same live cash. `cashflow_cache_col` holds a balance SNAPSHOT from the
    last recompute; money that left an account after it would otherwise still
    count on Upcoming while the bill that took it has already dropped out of
    the upcoming list, so the runway double-counted.
    """
    spendable, savings = _split_balances(accs)
    return {"spendable_balance": spendable, "savings_balance": savings}


def _overlay_live_account_balances(resp: dict, accs: list[dict]) -> None:
    """Replace each item's snapshot `account_balance` with its account's live
    balance (G188), in one pass over the already-fetched account rows.

    Upcoming's per-account walk seeds from these. An item whose account is
    not in the live pool (e.g. a Yapily account whose consent was revoked, or
    an item with no account) keeps its snapshot value: there is no live
    figure to prefer, and dropping it would change the walk's inputs.
    """
    live = {str(a["_id"]): float(a.get("balance") or 0) for a in accs if a.get("_id") is not None}
    for key in ("upcoming_bills", "upcoming_income", "observed_pending_bills", "looks_paid_bills"):
        for item in resp.get(key) or []:
            aid = item.get("account_id")
            if aid is not None and str(aid) in live:
                item["account_balance"] = live[str(aid)]


def _safe_to_spend_lowest_projected_balance(
    spendable_cash: float, bills: list[dict], income: list[dict],
) -> float:
    """Return the lowest pooled cash balance in the Safe-to-Spend window.

    G367: a thin wrapper over `account_walk.pooled_walk` (the pooled walk and
    its policy, SD1 to SD6 in that module's docstring). Same-day debits are
    applied before income: forecast occurrences carry calendar dates, not a
    reliable settlement time, so an incoming payment must not be assumed to
    clear before a direct debit. Kept pure so the low-point fact can be tested
    without the endpoint's database fan-out. It never filtered card charges
    (the endpoint does that before the walk), so it passes `card_charges="keep"`.
    """
    from types import SimpleNamespace

    from app.services.account_walk import PooledPolicy, pooled_walk

    stand_in = SimpleNamespace(
        window_bills=bills, window_income=income, payday_day_bills=[], payday_day_income=[],
        confirmed_income_keys=frozenset(),
    )
    return pooled_walk(stand_in, float(spendable_cash), PooledPolicy(card_charges="keep")).min_running


def _is_pooled_spendable_transfer(item: dict) -> bool:
    """Return true when an item only moves money inside the cash pool.

    Safe-to-Spend starts from the sum of every spendable account. A traced
    movement into another account already represented in that sum is a no-op
    for the pool: one balance falls by exactly the amount another rises.
    Savings destinations and untraced movements remain real outflows.
    """
    return item.get("kind") == MOVEMENT and item.get("dest_account_spendable") is True


def _touches_pooled_cash(item: dict) -> bool:
    """Return true when `item` (an `upcoming_bills` entry) is a genuine
    change to the pooled spendable-cash total, i.e. it belongs in a
    running-balance cash walk (Safe-to-Spend's own window, Planning's
    runway).

    G109 (2026-09-16, owner-reported: a £180 Anthropic charge on the Amex
    dropped projected cash from £603 to £423 with no cash moving, then the
    separate Amex repayment from Barclays dropped it again): the cash-led
    rule from G16, extended to the bills walk. Three categories, split by
    the POOL BOUNDARY rather than by whether something is labelled a
    transfer:
      - a charge ON a credit card (`is_credit_card`) does NOT touch cash —
        no money has left any bank account yet, only a limit moved.
      - a payment TO a card is a plain debit on the paying (non-card)
        account and stays IN the walk — it is not caught by
        `_is_pooled_spendable_transfer` because its destination (the card)
        is never `dest_account_spendable`, so it needs no special case here.
      - a movement between two pooled spendable accounts is a no-op,
        `_is_pooled_spendable_transfer` above.

    Excluding every credit-card-related item wholesale would be worse than
    the bug it fixes: it would drop the repayment too, so cash would never
    fall for card spending at all, overstating what the user can spend. This
    predicate only ever excludes the CHARGE side; a repayment's own account
    is the paying current/savings account, never the card, so it is
    untouched by the `is_credit_card` check below.

    THIS IS THE SINGLE FILTER for what enters a pooled cash-balance walk.
    `compute_safe_to_spend`'s `window_bills` is its only caller; that same
    list is also what `card_growth_by_card` receives as `window_bills`, so
    excluding a card's own charges here also stops
    `net_position.card_growth_by_card`'s double-count guard from crediting
    a future CHARGE against that card's own unpaid growth (it can now only
    match a genuine forecast repayment via `card_dest_account_id`). Since
    G413 there is no card reserve: a card with no predicted repayment is
    simply not predicted, and nothing is held back for it.

    Deliberately separate from `is_assessable_bill`: that predicate asks
    "is there reliable balance data to run a PER-ACCOUNT shortfall walk",
    and also excludes bills with no `account_balance` at all — a different
    question a pooled cash walk must not inherit (a bill on an account
    missing from the live balance map is still a real future debit against
    the pool; the pool walk needs no per-account balance to know that).
    """
    return not item.get("is_credit_card")


async def _safe_to_spend_accounts(uid: str) -> list[dict]:
    """Live UK account pool source for Safe-to-Spend.

    Yapily account documents are retained after a consent is removed. An
    account belongs in a balance calculation only when its own consent is
    still AUTHORIZED; a different active consent must not revive stale cash.
    """
    projection = {"balance": 1, "type": 1, "subtype": 1, "currency": 1, "name": 1,
                  "include_in_safe_to_spend": 1, "status": 1,
                  "provider": 1, "manual": 1, "connection_id": 1}
    native_task = accounts_col.find({"user_id": uid}, projection).to_list(None)
    active_consents_task = yapily_consents_col.find(
        {"user_id": uid, "status": "AUTHORIZED"}, {"_id": 1}
    ).to_list(None)
    accounts, active_consents = await asyncio.gather(native_task, active_consents_task)
    active_consent_ids = [consent["_id"] for consent in active_consents if consent.get("_id")]
    if active_consent_ids:
        accounts += await yapily_accounts_col.find(
            {"user_id": uid, "consent": {"$in": active_consent_ids}}, projection
        ).to_list(None)
    return accounts


# Tokens generic enough to appear in almost any UK current or savings
# account label ("HSBC Current Account", "Barclays Everyday Saver", "Chase
# Personal Account") and so would confer false name-affinity with nearly
# every debit description if left in `_affinity_tokens`' token set. A named
# module-level constant, not inline literals, so the exclusion list is
# auditable in one place and easy to extend when a new generic word turns
# up. "savings"/"saving"/"saver" are excluded together because a debit
# description naming ANY savings pot would otherwise look like it has
# affinity with EVERY savings pot; "premier"/"classic"/"everyday" are
# marketing tiers that show up across unrelated providers; "banking"/
# "limited" show up in provider legal names generically.
_GENERIC_ACCOUNT_AFFINITY_TOKENS: frozenset = frozenset({
    "account", "accounts", "current", "savings", "saving", "saver",
    "personal", "premier", "classic", "everyday", "banking", "limited",
})


def _normalise_for_affinity(text: str) -> str:
    """Lowercase and blank out punctuation so e.g. "Chase UK" and "KEVIN
    MAINGI CHASEACCOUNT STO" tokenise and substring-match the same way
    regardless of how either side happens to be punctuated."""
    return re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())


def _affinity_tokens(acct: dict) -> set[str]:
    """Distinctive tokens (5+ chars, not in the generic exclusion list)
    drawn from a destination account's `provider` and `name`. The 5-char
    floor exists to keep short incidental fragments (e.g. "isa", "acc")
    from conferring affinity by coincidence; real bank/provider names clear
    it comfortably ("chase", "hsbc" is the one common exception this rule
    accepts missing -- see `_has_affinity`'s docstring).
    """
    blob = f"{acct.get('provider') or ''} {acct.get('name') or ''}"
    words = _normalise_for_affinity(blob).split()
    return {w for w in words if len(w) >= 5 and w not in _GENERIC_ACCOUNT_AFFINITY_TOKENS}


def _has_affinity(debit_description: str, dest_acct: dict) -> bool:
    """Whether `dest_acct` (the account a CONTENDED credit landed on) is
    plausibly the account a debit with this description was actually headed
    for: true when one of the account's distinctive provider/name tokens
    appears as a SUBSTRING of the normalised description (e.g. "chase"
    inside "kevin maingi chaseaccount sto"). Substring rather than an
    exact-token match on purpose: real bank feeds glue words together with
    no separator ("chaseaccount", "hsbcmain"), so an exact-token match would
    silently miss the exact descriptions this rule exists to catch.

    Only called when a credit is CONTENDED by more than one series (see
    `_learn_transfer_destinations`); uncontended matches never reach this
    function; a real destination like "KEVIN MAINGI HSBC STO" that happens
    to share no token with "HSBC" ever gets here at all unless something
    else is also trying to claim the same credit.
    """
    desc = _normalise_for_affinity(debit_description)
    return any(tok in desc for tok in _affinity_tokens(dest_acct))


def _tx_day(t: dict):
    d = t.get("date")
    return d.date() if hasattr(d, "date") else d


def _tx_amt(t: dict) -> float:
    return abs(float(t.get("amount") or 0))


def _tx_sort_key(t: dict):
    # Deterministic across runs: date, then largest amount first, then
    # account/_id as a final tiebreak, so two candidates tied on date+amount
    # always resolve to the same match rather than whatever order Mongo
    # happened to hand documents back in this time. Shared by both
    # `_learn_transfer_destinations` and `_learn_card_repayment_destinations`
    # so their candidate pools sort identically.
    return (_tx_day(t), -_tx_amt(t), str(t.get("account_id") or ""), str(t.get("_id") or ""))


def _match_transfer_votes(candidate_debits: list[dict], candidate_credits: list[dict], account_map: dict) -> dict[str, list]:
    """Three-pass, collision-aware matcher shared by `_learn_transfer_destinations`
    (own-account transfer legs) and `_learn_card_repayment_destinations` (card
    repayment debits -> the credit landing on the card being paid off). Both
    callers build their own DIRECTION-SPECIFIC candidate pools (which
    destinations are even eligible differs: one excludes credit-card
    destinations entirely, the other requires one), already sorted with
    `_tx_sort_key`, then hand them here so the actual pairing logic — byte-
    identical description, same-day same-amount, and the loosened +/-1 day /
    1% tolerance pass, plus the name-affinity collision resolution — exists
    in exactly one place rather than risking a second, subtly different,
    implementation. See `_learn_transfer_destinations`'s docstring for the
    full rationale (collision handling, why a single loose match is never
    trusted alone); this function only implements it. Callers, and the
    evidence gate below (`_gate_destination_votes`), decide who is even
    eligible and how many matches are enough.

    Returns `{series_key(debit): [dest_account_id, ...]}` — one vote per
    matched debit occurrence.
    """
    consumed_debits: set = set()
    consumed_credits: set = set()
    votes: dict[str, list] = defaultdict(list)

    def _contending_series(c: dict, predicate) -> dict:
        """Every series (by `series_key`, mapped to one representative
        unconsumed debit) that could legitimately claim credit `c` under
        THIS pass's predicate right now. Used to detect collisions before a
        credit is consumed -- see the collision-handling paragraph in
        `_learn_transfer_destinations`'s docstring. Recomputed fresh per
        credit per call (not cached across the pass) because consumption
        shrinks the unconsumed pool as the pass proceeds, so what counted
        as a collision earlier in the pass may no longer be one later.
        """
        reps: dict = {}
        for cd in candidate_debits:
            if id(cd) in consumed_debits:
                continue
            if str(cd.get("account_id")) == str(c.get("account_id")):
                continue
            if not predicate(cd, c):
                continue
            key = series_key(cd)
            if key not in reps:
                reps[key] = cd
        return reps

    def _run_pass(predicate) -> None:
        for d in candidate_debits:
            d_id = id(d)
            if d_id in consumed_debits:
                continue
            for c in candidate_credits:
                c_id = id(c)
                if c_id in consumed_credits:
                    continue
                if str(c.get("account_id")) == str(d.get("account_id")):
                    continue  # a transfer must land on a DIFFERENT own account
                if not predicate(d, c):
                    continue
                contenders = _contending_series(c, predicate)
                if len(contenders) > 1:
                    # More than one unrelated series could legitimately claim
                    # this credit. Resolve by name affinity to the credit's
                    # own destination account rather than by whichever debit
                    # happens to sort first (see docstring above for why an
                    # arbitrary tiebreak is not acceptable here).
                    dest_acct = account_map.get(str(c.get("account_id"))) or {}
                    affine = [k for k, rep in contenders.items()
                              if _has_affinity(rep.get("description") or "", dest_acct)]
                    if len(affine) != 1:
                        # Nobody has a legible claim, or more than one does:
                        # fail closed. No series consumes this credit this
                        # pass, so nothing is learned from it -- a missed
                        # match is the acceptable failure mode here, a wrong
                        # one is not.
                        continue
                    if series_key(d) != affine[0]:
                        # This credit belongs to a different contending
                        # series; leave it for that series' own occurrence
                        # to claim (later in this same pass), don't let `d`
                        # take it just because it got here first.
                        continue
                consumed_debits.add(d_id)
                consumed_credits.add(c_id)
                key = series_key(d)
                if key:
                    votes[key].append(str(c.get("account_id")))
                break  # this debit occurrence is spoken for, move to the next debit
    # Pass 0 (highest confidence): byte-identical description, mirroring
    # categorisation.py Pass 2's own sync-time rule. Anything that matcher
    # would already have caught is caught here too, so this channel is a
    # strict superset of it, never a regression.
    _run_pass(lambda d, c: _byte_desc_key(d) == _byte_desc_key(c)
              and abs(_tx_amt(d) - _tx_amt(c)) < 0.02
              and abs((_tx_day(c) - _tx_day(d)).days) <= 5)
    # Pass 1: same amount, same calendar date. The common real-world case
    # (e.g. "KEVIN MAINGI HSBC STO" vs "MAINGI K M HSBC") where the two legs
    # simply read differently but post on the same day for the same amount.
    _run_pass(lambda d, c: abs(_tx_amt(d) - _tx_amt(c)) <= 0.02 and _tx_day(c) == _tx_day(d))
    # Pass 2: loosen the date to +/-1 day and the amount tolerance to 1% of
    # the debit (a flat 2p tolerance is too strict against rounding on
    # larger transfers). This is the weakest pass, which is exactly why the
    # evidence gate below never trusts a single loose match alone.
    _run_pass(lambda d, c: abs(_tx_amt(d) - _tx_amt(c)) <= max(0.02, 0.01 * _tx_amt(d))
              and abs((_tx_day(c) - _tx_day(d)).days) <= 1)
    return votes


def _gate_destination_votes(votes: dict[str, list], account_map: dict) -> dict[str, dict]:
    """Evidence gate shared by both destination-learning channels: a single
    unrepeated match is exactly as likely to be a coincidence (two unrelated
    transfers of the same round amount landing the same day) as a real
    recurring destination, so require the series to have matched at least
    twice, AND for the destination it lands on to be consistent — the modal
    destination must cover at least two thirds of the series' matches.
    Mirrors the conservatism of this file's other evidence gate for
    cross-account pairing (`_has_pair_evidence`, used by
    `_transfer_pair_suggestions`).
    """
    dest_by_key: dict[str, dict] = {}
    for key, matched_accounts in votes.items():
        if len(matched_accounts) < 2:
            continue
        counts = Counter(matched_accounts)
        modal_acct, modal_count = counts.most_common(1)[0]
        if modal_count / len(matched_accounts) < (2 / 3):
            continue
        acct = account_map.get(modal_acct)
        if not acct:
            continue
        dest_by_key[key] = {
            "dest_account_id":   modal_acct,
            "dest_account_name": acct["name"],
            "dest_account_bank": acct.get("provider"),
            # Whether the destination is inside the SPENDABLE pool (see
            # `_account_pool_kind`). A savings-subtype destination is still
            # learned and still mirrored below -- the per-account walk
            # genuinely receives that money and needs to know it -- but a
            # POOLED consumer (spendable_balance) must not net the inflow
            # against a pool that structurally never contained that account.
            "dest_account_spendable": bool(acct.get("is_spendable")),
            # Live balance at compute time. Unused by `_learn_transfer_destinations`'s
            # own callers, but `_learn_card_repayment_destinations` needs it
            # for the projection cap (`_card_repayment_projection`) and
            # carrying it here means neither channel needs a second
            # account_map lookup later for it.
            "dest_account_balance": acct.get("balance"),
        }
    return dest_by_key


def _learn_transfer_destinations(raw: list[dict], account_map: dict, kind_map) -> dict[str, dict]:
    """Learn each recurring MOVEMENT debit series' destination account, by
    greedily pairing it against MOVEMENT credits landing on the user's other
    own accounts.

    This exists because the cashflow projection would otherwise be
    asymmetric about the user's own internal transfers: an outbound
    standing order to the user's own savings account is projected as a bill
    (it consumes balance on the source account, so it belongs in the walk,
    see the `debits` comment in `_compute_cashflow_patterns`), but nothing
    mirrors the matching inbound credit on the DESTINATION account, so that
    account's own simulation never sees the money it is actually about to
    receive and can be falsely reported short. Description matching alone
    (categorisation.py Pass 2's byte-identical rule) misses most real
    pairs, since the two legs of one transfer routinely read differently
    ("KEVIN MAINGI HSBC STO" debit vs "MAINGI K M HSBC" credit, same day,
    same amount), so this runs its own, more permissive three-pass match
    and then demands repeat evidence before trusting the result (see the
    evidence gate below). `confirmed_transfer_pairs_col` (the sync-time
    learned-pair table) is not consulted here on purpose: that table
    relabels a single transaction's CATEGORY by description match, so it
    would miss exactly the pairs this function exists for.

    Collision handling: two unrelated recurring transfers can be the same
    amount on the same date (e.g. two different standing orders that both
    move a round £50 on payday) and so both become candidates for the SAME
    credit within one pass. Picking whichever one happens to sort first
    would be an arbitrary guess dressed up as a match, and a wrong guess
    here is worse than no match at all: it would mean mirroring money into
    an account it never actually reached. So before a credit is consumed,
    `_run_pass` checks whether more than one series could legitimately
    claim it and, if so, resolves the collision by name affinity
    (`_has_affinity`) between each contending series' description and the
    credit's own destination account. If affinity picks out exactly one
    series, that series wins the credit. If it picks out none, or more than
    one, the credit is left unconsumed by everyone this pass, failing
    closed rather than guessing. Uncontended credits (the overwhelming
    majority) are entirely unaffected by any of this.

    Returns `{series_key(debit): {"dest_account_id", "dest_account_name",
    "dest_account_bank", "dest_account_spendable"}}`. A series absent from
    the result has no learned destination, either it never matched with
    enough repeat evidence, or
    every candidate credit it could have matched was already claimed by a
    more confident pass or an earlier debit occurrence.
    """
    def _kind(t: dict) -> str:
        return kind_of(kind_map, t.get("custom_category") or t.get("category"))

    candidate_debits = sorted(
        (t for t in raw
         if t.get("transaction_type") == "debit"
         and _kind(t) == MOVEMENT
         and str(t.get("account_id") or "") in account_map),
        key=_tx_sort_key,
    )
    # Credit-card destinations are excluded up front. The simulations this
    # feeds never treat a credit card's balance as spendable cash (it's a
    # credit limit, not cash on hand; same exclusion as every other walk in
    # this file), so learning one as a destination would only be dead
    # weight nothing downstream would ever use. Card-repayment destinations
    # are learned separately, by the mirror-image sibling below.
    candidate_credits = sorted(
        (t for t in raw
         if t.get("transaction_type") == "credit"
         and _kind(t) == MOVEMENT
         and str(t.get("account_id") or "") in account_map
         and not account_map[str(t.get("account_id"))]["is_credit_card"]),
        key=_tx_sort_key,
    )
    votes = _match_transfer_votes(candidate_debits, candidate_credits, account_map)
    return _gate_destination_votes(votes, account_map)


def _learn_card_repayment_destinations(raw: list[dict], account_map: dict, kind_map) -> dict[str, dict]:
    """Learn each recurring Debt/card-repayment debit series' destination
    CREDIT CARD account — the mirror image of `_learn_transfer_destinations`
    just above, which deliberately EXCLUDES credit-card destinations because
    a card balance isn't spendable cash. Nothing today links a card
    repayment to the card it pays off at all: on real data every one of six
    recurring card-repayment series carries `dest_account_id: null`, purely
    because the matching credit lands on a credit-card account and the
    general channel throws exactly that kind of credit away by design.
    Manual amount+date inspection resolves all six cleanly (each payment
    debit has a same-date, same-amount credit on exactly one credit-card
    account) — this function automates that.

    Reuses `_learn_transfer_destinations`'s own matching engine
    (`_match_transfer_votes`) and evidence gate (`_gate_destination_votes`)
    verbatim; only the CANDIDATE POOLS differ. Candidate debits are the same
    MOVEMENT-kind pool `_learn_transfer_destinations` uses (the "Debt"
    category is itself MOVEMENT-kind, see categories.py's
    BUILTIN_CATEGORY_KINDS, so no separate category filter is needed here).
    Candidate credits are restricted to landing on a credit-card account
    instead of excluded from doing so. Two consequences worth being
    explicit about:

    1. A current-account destination (e.g. "KEVIN MAINGI CREDIT VIA MOBILE
       - PY", which matches a same-day same-amount credit into the user's
       own Premier CURRENT account, not a card) is NEVER linked here — the
       credit pool structurally excludes it, so that series stays unlinked
       exactly as before this function existed.
    2. This result is intentionally NEVER merged into
       `_learn_transfer_destinations`'s own `dest_account_id` field. That
       field feeds `internal_inflows` (see the two read sites in
       `_build_cashflow_response`, both gated on `r.get("dest_account_id")`
       plus a MOVEMENT-kind check), which mirrors an outbound bill as an
       INBOUND credit on its destination account for the per-account
       balance walks. A card is not a spendable destination and must never
       receive a mirrored inflow — so this function's result is carried on
       separate `card_dest_*` fields (see `_serialise_pattern`) that
       `internal_inflows` never reads, checked directly: neither of its two
       call sites references `card_dest_account_id` at all.

    Same evidence gate, same collision handling, same return shape as
    `_learn_transfer_destinations` (plus `dest_account_balance`, the card's
    live balance at compute time — used by the projection cap, see
    `_card_repayment_projection`).
    """
    def _kind(t: dict) -> str:
        return kind_of(kind_map, t.get("custom_category") or t.get("category"))

    candidate_debits = sorted(
        (t for t in raw
         if t.get("transaction_type") == "debit"
         and _kind(t) == MOVEMENT
         and str(t.get("account_id") or "") in account_map),
        key=_tx_sort_key,
    )
    candidate_credits = sorted(
        (t for t in raw
         if t.get("transaction_type") == "credit"
         and _kind(t) == MOVEMENT
         and str(t.get("account_id") or "") in account_map
         and account_map[str(t.get("account_id"))]["is_credit_card"]),
        key=_tx_sort_key,
    )
    votes = _match_transfer_votes(candidate_debits, candidate_credits, account_map)
    return _gate_destination_votes(votes, account_map)


# ── Balance-aware card-repayment projection (steps 2+3) ─────────────────────
#
# Step 2, the cap: a series linked to a credit card by
# `_learn_card_repayment_destinations` never needs to project more than that
# card's own outstanding debt -- the payment can't exceed the balance. If the
# card is currently in credit, no payment is coming at all.
#
# Step 3, the classifier: distinguishes a card that pays a fixed/minimum
# amount regardless of spend (trailing mean stays correct) from one that
# tracks its own spend closely enough (a "full-statement-ish" payer) that the
# trailing MEAN of just 2-3 historical payments is a worse estimate than
# spend observed since the last payment. Deliberately conservative: anything
# that doesn't clearly land in one camp or the other is "ambiguous" and keeps
# the trailing mean untouched.
CARD_CLASSIFY_MIN_CYCLES = 3             # fewer valid ratio cycles than this => ambiguous, not enough evidence either way
CARD_CLASSIFY_TRAILING_WINDOW_DAYS = 32  # spend window for a series' EARLIEST in-view occurrence (no prior payment to anchor to) -- midpoint of a 30-35d statement cycle
CARD_FIXED_PAYER_RATIO_CEILING = 0.35    # payment/spend at or below this reads as "not tracking spend" (a minimum/fixed payment)
CARD_FULL_PAYER_RATIO_FLOOR = 0.5        # payment/spend at or above this reads as "tracking spend" (task's own steer: "say >= 0.5")
CARD_FULL_PAYER_RATIO_CEILING = 1.5      # paying more than 1.5x a cycle's own spend is a catch-up/lump-sum payment, not ordinary evidence of full-statement behaviour
CARD_CLASSIFY_CONSISTENCY_SHARE = 0.6    # share of valid cycles that must land in a verdict's band to trust it -- matches Amex BA's real ratios (3 of 5 cycles = 0.6)
CARD_MIN_SPEND_FOR_RATIO = 1.0           # a cycle with less spend than this produces a meaningless ratio (near-divide-by-zero); excluded from both bands rather than counted as "fixed"

# Balance-transfer-shaped debit on a CREDIT CARD's own transaction stream --
# NOT spend, and a non-negotiable carve-out (see `_card_repayment_projection`
# docstring). Matches the BT principal itself ("BALANCE TRANSFER BT000254
# 1432", the prompt example "COMP BAL XFR") and its fee line ("BALANCE
# TRANSFER FEE 1432"), which is categorised like any other fee (Bills) and so
# needs its own description match rather than relying on category alone.
_BT_SHAPED_DESC_RE = re.compile(r"bal(?:ance)?\s*(?:xfr|transfer)|transfer\s*fee", re.IGNORECASE)


def _is_bt_shaped_card_debit(t: dict) -> bool:
    """Whether a DEBIT on a credit-card account's own transaction stream is
    balance-transfer-shaped rather than real spend: matched by description
    (`_BT_SHAPED_DESC_RE`, covers the fee lines too) OR by category ==
    "Transfer" (the BT principal itself; an ordinary card purchase is never
    categorised Transfer, so this is a safe signal scoped to a card's own
    debit stream specifically -- it is NOT applied to payer-side debits
    anywhere in this file).
    """
    desc = t.get("description") or ""
    if _BT_SHAPED_DESC_RE.search(desc):
        return True
    return (t.get("custom_category") or t.get("category") or "") == "Transfer"


def _card_repayment_projection(
    recurring_spend: list[dict], raw: list[dict], account_map: dict,
    card_dest_by_key: dict[str, dict], today: _date,
) -> dict[str, dict]:
    """Steps 2 (the cap) and 3 (the deterministic payer classifier and
    balance-derived amount for confident full-payers) of the balance-aware
    card-repayment projection.

    For every series in `card_dest_by_key` (a Debt series linked to the card
    it pays off, see `_learn_card_repayment_destinations`):

    1. Classify the card from its OWN spend history: for each historical
       payment, the card's own non-BT debits in the window since the
       previous payment (or a trailing ~32-day fallback for the earliest
       in-view payment) give a payment/spend ratio. >= `CARD_CLASSIFY_MIN_CYCLES`
       valid ratios, consistently (>= `CARD_CLASSIFY_CONSISTENCY_SHARE`) at
       or below `CARD_FIXED_PAYER_RATIO_CEILING` => "fixed"; consistently
       inside [`CARD_FULL_PAYER_RATIO_FLOOR`, `CARD_FULL_PAYER_RATIO_CEILING`]
       => "full_payer"; anything else, including too little history, =>
       "ambiguous". A BT-shaped debit ANYWHERE examined (any historical
       window, or the projection window below) forces "ambiguous"
       unconditionally, overriding whatever the ratios alone would have
       said -- this is the non-negotiable carve-out: NatWest MC#2 took a
       ~£994 balance transfer on 2026-08-07 while its DD stayed ~£62, and
       without this carve-out a naive spend-since-last-payment estimate
       for its NEXT projection (last payment 2026-07-31 -> today) would
       read that £994 BT as if it were spend and blow the projection up to
       roughly its size instead of ~£62.
    2. For a CONFIDENT full-payer only, the projected amount becomes spend
       on the card since the last observed payment (same BT exclusions) --
       replacing the trailing mean, not averaging with it.
    3. Independently of classification, cap whatever amount step 1/2 landed
       on at the card's own outstanding debt (abs(balance) when balance <
       0, else 0). A card currently in credit takes no payment at all --
       `suppressed=True` for that series rather than a misleading £0 bill.

    Returns `{series_key: {"final_amount", "amount_basis", "suppressed",
    "verdict", "ratios"}}` for exactly the series `card_dest_by_key` links;
    every other series (everything without a learned card destination) is
    simply absent from the result, and `_serialise_pattern` treats absence
    as "nothing changed" for it.
    """
    # Card account_id -> its own debit transactions. `raw` holds every
    # account's transactions for this user; this classifier only ever cares
    # about the CARD's own spend, never the payer's.
    card_debits: dict[str, list[dict]] = defaultdict(list)
    for t in raw:
        if t.get("transaction_type") != "debit":
            continue
        aid = str(t.get("account_id") or "")
        if aid and account_map.get(aid, {}).get("is_credit_card"):
            card_debits[aid].append(t)

    def _spend_in_window(card_id: str, start_exclusive, end_inclusive) -> tuple[float, bool]:
        """(non-BT spend total, whether any BT-shaped debit fell in this
        window) for `card_id` over (start_exclusive, end_inclusive]."""
        total = 0.0
        bt_seen = False
        for t in card_debits.get(card_id, []):
            d = _tx_day(t)
            if not (start_exclusive < d <= end_inclusive):
                continue
            if _is_bt_shaped_card_debit(t):
                bt_seen = True
                continue
            total += _tx_amt(t)
        return total, bt_seen

    result: dict[str, dict] = {}
    for r in recurring_spend:
        key = r["key"]
        card_dest = card_dest_by_key.get(key)
        if not card_dest:
            continue
        card_id = card_dest["dest_account_id"]
        card_balance = card_dest.get("dest_account_balance")
        outstanding = abs(card_balance) if isinstance(card_balance, (int, float)) and card_balance < 0 else 0.0

        occ = sorted(r.get("occurrences_detail") or [], key=lambda o: o["date"])
        ratios: list[float] = []
        bt_seen_anywhere = False
        prev_date = None
        for o in occ:
            this_date = _date.fromisoformat(o["date"])
            start = prev_date if prev_date is not None else this_date - timedelta(days=CARD_CLASSIFY_TRAILING_WINDOW_DAYS)
            spend, bt_seen = _spend_in_window(card_id, start, this_date)
            bt_seen_anywhere = bt_seen_anywhere or bt_seen
            if spend >= CARD_MIN_SPEND_FOR_RATIO:
                ratios.append(o["amount"] / spend)
            prev_date = this_date

        # The upcoming projection's own window: last observed payment to
        # today. Checked for BT shape unconditionally (even if it never
        # feeds a ratio) so a BT landing AFTER the last historical payment
        # still trips the carve-out -- NatWest MC#2's real case: its last
        # observed payment (31 Jul) predates its BT (7 Aug) by a week, so
        # the BT never appears in any historical ratio window above, only
        # in this one.
        last_payment_date = _date.fromisoformat(occ[-1]["date"]) if occ else None
        spend_since_last, bt_seen_since_last = (
            _spend_in_window(card_id, last_payment_date, today) if last_payment_date else (0.0, False)
        )
        bt_seen_anywhere = bt_seen_anywhere or bt_seen_since_last

        # ── Classify ─────────────────────────────────────────────────────
        verdict = "ambiguous"
        if not bt_seen_anywhere and len(ratios) >= CARD_CLASSIFY_MIN_CYCLES:
            full_share  = sum(1 for x in ratios if CARD_FULL_PAYER_RATIO_FLOOR <= x <= CARD_FULL_PAYER_RATIO_CEILING) / len(ratios)
            fixed_share = sum(1 for x in ratios if x <= CARD_FIXED_PAYER_RATIO_CEILING) / len(ratios)
            if full_share >= CARD_CLASSIFY_CONSISTENCY_SHARE:
                verdict = "full_payer"
            elif fixed_share >= CARD_CLASSIFY_CONSISTENCY_SHARE:
                verdict = "fixed"
            # else stays "ambiguous" -- neither band is consistent enough

        # ── Amount: estimator (confident full-payers only), then the cap ──
        final_amount = r["avg_amount"]
        amount_basis = None
        if verdict == "full_payer":
            final_amount = round(spend_since_last, 2)
            amount_basis = "balance_estimate"
        if final_amount > outstanding:
            final_amount = round(outstanding, 2)
            amount_basis = "balance_estimate"

        result[key] = {
            "final_amount": final_amount,
            "amount_basis": amount_basis,
            # A card in credit (outstanding <= 0) takes no payment; suppress
            # the projected occurrence rather than emit a misleading £0 bill
            # (see this function's docstring, step 3).
            "suppressed": outstanding <= 0,
            "verdict": verdict,
            "ratios": [round(x, 3) for x in ratios],
        }
    return result


async def _compute_cashflow_patterns(uid: str) -> dict:
    """
    Full cashflow computation — scans 180 days of transactions for recurring
    debit-side detection and own-transfer destination learning (90 days for
    everything else), runs AI prediction, returns the recurring patterns and
    account snapshot needed to serve the cashflow view. Stored in
    cashflow_cache_col after every sync; never called on page load.
    """
    # A monthly series only ever has 3-4 occurrences inside a flat 90-day
    # window, so the calendar rolling forward one day at a time flips that
    # series between detected/undetected, and between payday-anchored and
    # naive-interval prediction, purely because an occurrence fell out of the
    # window. This bit twice in the same 24 hours on live data: a payday
    # standing-order series with occurrences on 24 Apr, 29 May, 26 Jun and
    # 31 Jul 2026 dropped from 3 to 2 in-window occurrences and vanished from
    # recurring_spend entirely, and after a same-day partial fix it detected
    # again from 2 points but the weekday-anchor logic needs 3+ points to
    # engage, so it mispredicted Wed 26 Aug instead of the true Fri 28 Aug and
    # rendered as a wrongly-rolled "pending, hasn't left yet" bill on screen.
    # The same 90-day cliff also cost `_learn_transfer_destinations` its
    # Chase evidence, dropping it to 1 in-window vote, below its 2-vote gate.
    # The fix is a wider evidence window on the inputs that actually need
    # more points to stay stable (debit-side recurring detection, transfer
    # destination learning), not another patch on a symptom. This flat
    # 90-day cutoff on detection inputs must not come back.
    now = datetime.now()
    cutoff90 = now - timedelta(days=90)
    cutoff180 = now - timedelta(days=180)
    cutoff120 = now - timedelta(days=120)  # BNPL plan-reconstruction window (see build_bnpl_projections below)

    proj = {"merchant_name": 1, "description": 1, "amount": 1, "date": 1,
            "transaction_type": 1, "category": 1, "custom_category": 1,
            "custom_category_at": 1, "account_id": 1, "own_transfer_match": 1,
            "currency": 1, "is_pending": 1,
            "party_sort_code": 1, "party_number": 1, "bank_code": 1,
            "first_seen": 1, "activity_date": 1}
    raw: list[dict] = await transactions_col.find(
        {"user_id": uid, "date": {"$gte": cutoff180}}, proj
    ).to_list(None)
    raw += await yapily_transactions_col.find(
        {"user_id": uid, "date": {"$gte": cutoff180}}, proj
    ).to_list(None)
    prefs = await preferences_col.find_one({"user_id": uid}) or {}
    from app.services.income_evidence import historical_income_context, select_income_evidence
    income_context = await historical_income_context(
        uid, cutoff180, raw, (transactions_col, yapily_transactions_col), proj,
        include_pairs=bool(_build_confirmed_income_map(prefs.get("income_streams"))),
    )

    # accounts_col/yapily_accounts_col docs today only ever populate "type"/
    # "subtype" (see truelayer_sync.py, finexer_sync.py); "account_type"/
    # "account_subtype" are projected too for forward-compat with
    # is_credit_card_account's dual lookup (mirrors companion.py/behaviour.py/
    # needle.py) in case a future writer uses the longer key names.
    acct_proj_map = {"name": 1, "balance": 1, "currency": 1, "provider": 1,
                      "type": 1, "subtype": 1, "account_type": 1, "account_subtype": 1,
                      "include_in_safe_to_spend": 1, "status": 1}
    acct_docs = (
        await accounts_col.find({"user_id": uid}, acct_proj_map).to_list(None)
        + await yapily_accounts_col.find({"user_id": uid}, acct_proj_map).to_list(None)
    )
    account_map: dict[str, dict] = {
        str(a["_id"]): {
            "name": a.get("name", "Account"),
            "balance": round(float(a.get("balance", 0)), 2),
            "provider": a.get("provider"),
            "is_credit_card": is_credit_card_account(a),
            # Pool membership by `_split_balances`'s own rule (see
            # `_account_pool_kind`), NOT `is_credit_card_account` above --
            # this flag exists so `_learn_transfer_destinations` can tell a
            # POOLED consumer (spendable_balance) whether a learned
            # destination is actually inside that pool, and must answer with
            # the same rule `_split_balances` uses or the two would drift.
            "is_spendable": _account_pool_kind(a) == "spendable",
        }
        for a in acct_docs
        if str(a.get("currency", "GBP")).upper() in {"GBP", ""}
    }

    # Learn each own-transfer bill's destination account (see
    # `_learn_transfer_destinations`'s docstring for why this channel exists
    # and how it stays conservative) so `_serialise_pattern` below can carry
    # it through into the cached pattern, and `_build_cashflow_response` can
    # later mirror the matching inbound credit into `internal_inflows`.
    kind_map = await get_category_kinds(uid)
    # Revalidate both legs before detecting income or learning destinations.
    # Provider category resets are safe to repair only while the source facts
    # and the other owned account still support the original match.
    from app.services.own_account_transfers import resolve_transfer_evidence
    account_currency = {a["_id"]: a.get("currency") for a in acct_docs}
    current_count = len(raw)
    all_evidence = [{**row, "currency": str(row.get("currency") or account_currency.get(row.get("account_id")) or "").upper()} for row in [*raw, *income_context]]
    all_evidence = resolve_transfer_evidence(
        all_evidence, {name for name, kind in kind_map.items() if kind == MOVEMENT},
        owned_account_ids=set(account_currency),
    )
    raw = all_evidence[:current_count]
    dest_by_key = _learn_transfer_destinations(raw, account_map, kind_map)
    # Card-repayment destinations (see `_learn_card_repayment_destinations`'s
    # docstring for why this is a SEPARATE map from `dest_by_key` above, and
    # for the internal_inflows non-interference guarantee). Consumed below by
    # `_card_repayment_projection` (the balance-aware cap and classifier) and
    # carried through `_serialise_pattern` on `card_dest_*` fields.
    card_dest_by_key = _learn_card_repayment_destinations(raw, account_map, kind_map)
    # Debits are NOT filtered by category (Transfer included): anything that
    # regularly leaves the account on a date belongs in the projection
    # regardless of what it's called, because it consumes balance and can
    # block a payment even when it isn't a bill (e.g. a standing order into
    # your own savings still empties the current account). Credits keep the
    # Transfer exclusion — this is about outflows that consume balance, not
    # inflows, and widening it would risk double-reading a self-transfer as
    # recurring "income" as well as a recurring "bill" on the source side.
    #
    # Recurring-BILL detection reads the full 180-day `raw` (debits_180,
    # netted against reversal_credits=credits_180 from the same window) so a
    # monthly series keeps 5-6 points in view instead of teetering on 3-4.
    # Everything else that doesn't need extra points to stay stable keeps
    # reading the narrower 90-day slice (raw_90): the single-occurrence AI
    # candidate heuristic, non_recurring_debits/avg_daily_spend, and
    # recurring-INCOME detection retains its 90-day occurrence window.
    # Older corrections are context only, never extra forecast occurrences.
    raw_90 = [t for t in raw if t["date"] >= cutoff90]

    debits_180  = [t for t in raw if t.get("transaction_type") == "debit"]
    credits_180 = [t for t in raw if t.get("transaction_type") == "credit"
                   and (t.get("custom_category") or t.get("category") or "Other") not in NOT_INCOME_CREDIT_CATEGORIES]
    # BNPL debits, gathered independently of `debits_180` above (which never
    # contains them once `_detect_recurring`'s guard runs — see
    # app/services/bnpl.py). A pay-in-3 plan completes inside ~60 days, so
    # 120 is generous headroom without dragging in an unrelated older plan.
    bnpl_debits = [t for t in debits_180 if t["date"] >= cutoff120 and is_bnpl_txn(t)]
    debits_90  = [t for t in raw_90 if t.get("transaction_type") == "debit"]
    income_evidence = select_income_evidence(all_evidence)
    income_credits_180 = [t for t in income_evidence.credits if t["date"] >= cutoff180]
    income_credits = [t for t in income_credits_180 if t["date"] >= cutoff90]

    trusted   = set(prefs.get("recurring_categories") or DEFAULT_RECURRING_CATEGORIES)
    dismissed = IssuerFallbackSet(prefs.get("dismissed_recurring") or [])
    # Keys the user has explicitly told the undo-log "this IS recurring"
    # (POST /dismissed-series/override) — outranks the engine judge by
    # design, see apply_verdicts' docstring in recurring_judge.py.
    judge_overrides = IssuerFallbackSet(prefs.get("judge_overrides") or [])
    pay_period_config = prefs.get("pay_period_config") or {"type": "calendar_month"}
    _today = timeutil.user_today()

    # Build confirmed income map for schedule-aware detection (see
    # `_build_confirmed_income_map`'s docstring for why this is a pure
    # helper, not inline, and what it guards against).
    _confirmed_income_map = income_evidence.confirmed(
        _build_confirmed_income_map(prefs.get("income_streams"))
    )

    recurring_spend  = _detect_recurring(debits_180, trusted_categories=trusted, today=_today, is_income=False, pay_period_config=pay_period_config, reversal_credits=credits_180)
    recurring_spend  = [r for r in recurring_spend if r["key"] not in dismissed]
    # Engine scrutiny pass (app/services/recurring_judge.py): a series only
    # ever gets here via `dismissed_recurring`'s choke point above, so the
    # veto is applied right next to it — every consumer that reads
    # `recurring_spend` from here on (this function's own return, the
    # cashflow_cache_col doc it becomes, /cashflow, /planning, companion,
    # penny tools) inherits the same, single decision. Only SUSPECT series
    # (trusted-category bypass that would fail the generic gate — see
    # `is_suspect`) ever reach the LLM; everyone else is a no-op pass
    # through. Vetoed series are tracked separately from the user's own
    # `dismissed_recurring` list, not merged into it (see `apply_verdicts`).
    _judge_verdicts = await judge_suspect_series(uid, recurring_spend, account_map)
    _anomalies = anomalous_amounts_by_key(recurring_spend, _judge_verdicts)
    recurring_spend, engine_vetoed_recurring = apply_verdicts(recurring_spend, _judge_verdicts, judge_overrides)
    if _anomalies:
        # G509: the judge kept the series but named one-off charges inside it; re-detect
        # that key without them so amount, cadence and next date come from the real series.
        # A split key holds several series under one key: re-detect each flagged key ONCE.
        _redo = []
        _redone: set[str] = set()
        for _r in recurring_spend:
            _bad = _anomalies.get(_r["key"])
            if not _bad:
                _redo.append(_r)
                continue
            if _r["key"] in _redone:
                continue
            _redone.add(_r["key"])
            _rows = [t for t in debits_180 if series_key(t) == _r["key"]
                     and round(abs(float(t.get("amount", 0))), 2) not in _bad]
            _again = _detect_recurring(_rows, trusted_categories=trusted, today=_today, is_income=False,
                                       pay_period_config=pay_period_config, reversal_credits=credits_180)
            _redo.extend(_again or [x for x in recurring_spend if x["key"] == _r["key"]])
        recurring_spend = _redo
    # Balance-aware card-repayment projection (steps 2+3): for every series
    # `_learn_card_repayment_destinations` linked to a card, cap/override its
    # projected amount from the card's own history and live balance. Reads
    # `r["occurrences_detail"]` off the still-unserialised `recurring_spend`
    # dicts (see `_detect_recurring`) and the full 180-day `raw`, so it must
    # run before `_serialise_pattern` strips both away.
    card_repayment_projection = _card_repayment_projection(recurring_spend, raw, account_map, card_dest_by_key, _today)
    recurring_income = _detect_recurring(income_credits, today=_today, is_income=True, pay_period_config=pay_period_config, confirmed_income=_confirmed_income_map)
    recurring_income = [r for r in recurring_income if r["key"] not in dismissed]
    # G158: a stream the user confirmed must keep forecasting even when the
    # 90-day window/2-occurrence floor above loses it (see
    # `_confirmed_income_fallback`'s docstring for the exact failure this
    # closes). `income_credits_by_key` mirrors `_detect_recurring`'s own
    # bucketing so the synthesised entry's `occurrences`/`amounts_recent`
    # reflect whatever evidence is actually still in the 90-day window (0 or
    # 1 points -- below the floor is exactly why this fallback exists).
    income_credits_by_key: dict[str, list] = defaultdict(list)
    for _t in income_credits:
        _k = series_key(_t)
        if _k:
            income_credits_by_key[_k].append(_t)
    # G160: widest-window landing-account evidence, for when a confirmed
    # stream's narrower (90-day) matches above are empty -- see
    # `_confirmed_income_fallback`'s `latest_credit_by_key` docstring for
    # why this needs to be the newest CREDIT under the key, not a detected
    # pattern. Uses the same correction-aware selection as detection,
    # restricted to the original 180-day window for landing evidence.
    latest_income_credit_by_key: dict[str, dict] = {}
    for _t in income_credits_180:
        _k = series_key(_t)
        if not _k:
            continue
        _prev = latest_income_credit_by_key.get(_k)
        if _prev is None or _t["date"] > _prev["date"]:
            latest_income_credit_by_key[_k] = _t
    # G157 build step 2/3: credits already accounted for -- either inside an
    # already-detected payer_key series, or under a raw key a confirmed
    # stream already claims via `income_credits_by_key`/`latest_income_
    # credit_by_key` above -- are excluded, so `_confirmed_income_fallback`'s
    # deterministic-attach step only ever considers credits with no home yet.
    _detected_payer_keys = {r["key"] for r in recurring_income}
    _unattributed_income_credits = [
        t for t in income_credits_180
        if _payer_key(t) not in _detected_payer_keys and series_key(t) not in _confirmed_income_map
    ]
    _income_attachments_log: list[dict] = []
    recurring_income = recurring_income + _confirmed_income_fallback(
        recurring_income, _confirmed_income_map, dismissed, _today,
        income_credits_by_key, latest_income_credit_by_key,
        _unattributed_income_credits, _income_attachments_log,
    )
    if _income_attachments_log:
        await _process_income_payer_attachments(uid, _income_attachments_log, _today)

    # G163/G167 interim lapse signal (until G157's payer matcher replaces
    # it): has each confirmed stream's, or each reliable DETECTED pattern's,
    # most recently due occurrence actually landed? See
    # `_late_reliable_income`'s docstring. The raw `preferences.income_
    # streams` entry carries no account_id of its own (a user-confirmed
    # schedule/amount only) — attribute each stream to the account its own
    # `recurring_income` entry (detected, or the G158 fallback just merged
    # in above) landed in, same precedence `income_credit_ok`'s per-account
    # check already relies on.
    _recurring_income_by_key = {r["key"]: r for r in recurring_income}
    _confirmed_map_with_accounts = {
        _k: {**_v, "account_id": (_recurring_income_by_key.get(_k) or {}).get("account_id")}
        for _k, _v in _confirmed_income_map.items()
    }
    late_income = _late_reliable_income(
        _confirmed_map_with_accounts, recurring_income, income_credits_180, _today,
    )

    heuristic_keys = {r["key"] for r in recurring_spend}
    single_debits: dict[str, dict] = {}
    for t in debits_90:
        # First-occurrence AI guessing is only allowed in trusted categories —
        # a one-off restaurant or car park should never reach the model
        cat = t.get("custom_category") or t.get("category") or "Other"
        if cat not in trusted:
            continue
        key = series_key(t)
        if not key or key in heuristic_keys or key in dismissed:
            continue
        if key in single_debits:
            single_debits[key]["count"] += 1
        else:
            single_debits[key] = {"key": key, "avg_amount": abs(float(t.get("amount", 0))), "last_date": t["date"], "count": 1, "category": cat, "account_id": str(t.get("account_id") or "") or None}

    def _prefix_token(key: str) -> str:
        # First token of the key; use first two joined if token[0] < 6 chars
        # e.g. "NETFLIX.COM 18665797172" → "NETFLIX.COM"; "EE 203832" → "EE 203832"
        parts = key.split()
        return parts[0] if len(parts[0]) >= 6 else " ".join(parts[:2])

    def _within_15pct(a: float, b: float) -> bool:
        ref = max(a, b)
        return ref == 0 or abs(a - b) / ref <= 0.15

    heuristic_prefixes = {_prefix_token(k): r["avg_amount"] for r in recurring_spend for k in [r["key"]]}

    raw_candidates = [v for v in single_debits.values() if v["count"] == 1 and v["avg_amount"] >= 10]
    # Drop candidates whose prefix+amount already match a deterministic recurring entry
    # (e.g. "NETFLIX.COM 203832 LND" shadowed by heuristic "NETFLIX.COM 18665797172", same £12.99)
    filtered_candidates: list[dict] = []
    for c in raw_candidates:
        pfx = _prefix_token(c["key"])
        if pfx in heuristic_prefixes and _within_15pct(c["avg_amount"], heuristic_prefixes[pfx]):
            continue  # Netflix phantom-bill guard: same prefix+~amount already heuristic-detected
        filtered_candidates.append(c)
    # Among remaining candidates with matching prefix+amount, keep only the most recent
    best_by_prefix: dict[str, dict] = {}
    for c in filtered_candidates:
        pfx = _prefix_token(c["key"])
        existing = best_by_prefix.get(pfx)
        if existing is None:
            best_by_prefix[pfx] = c
        elif _within_15pct(c["avg_amount"], existing["avg_amount"]) and c["last_date"] > existing["last_date"]:
            # same prefix+~amount: keep the one with the most recent last_date
            best_by_prefix[pfx] = c
        # different amounts under same prefix → keep both via separate prefix keys (won't collide here)
    ai_candidates = list(best_by_prefix.values())
    ai_predictions = await _ai_recurring_predict(ai_candidates, uid)
    for pred in ai_predictions:
        pfx = _prefix_token(pred["key"])
        # Guard: don't append if an existing recurring_spend entry shares prefix+~amount
        dup = any(
            _prefix_token(r["key"]) == pfx and _within_15pct(pred.get("avg_amount", 0), r["avg_amount"])
            for r in recurring_spend
        )
        # G509: a single charge older than two cycles has stopped; never project it.
        _stale = _ai_prediction_is_stale(pred, _today)
        if pred["key"] not in heuristic_keys and pred["key"] not in dismissed and not dup and not _stale:
            recurring_spend.append(pred)

    recurring_keys = {r["key"] for r in recurring_spend}
    non_recurring_debits = [
        t for t in debits_90
        if series_key(t) not in recurring_keys
    ]
    avg_daily_spend = (sum(abs(float(t.get("amount", 0))) for t in non_recurring_debits) / 90) if non_recurring_debits else 0

    acct_proj = {"balance": 1, "currency": 1, "type": 1, "subtype": 1, "include_in_safe_to_spend": 1, "status": 1}
    all_accounts = (
        await accounts_col.find({"user_id": uid}, acct_proj).to_list(None)
        + await yapily_accounts_col.find({"user_id": uid}, acct_proj).to_list(None)
    )
    available_balance = round(sum(
        float(a.get("balance", 0))
        for a in all_accounts
        if str(a.get("currency", "GBP")).upper() in {"GBP", ""}
        and float(a.get("balance", 0)) > 0
        and not connection_ended(a)  # A192: a frozen balance is not available cash
    ), 2)
    # Same pool as the Home Safe-to-Spend hero, split spendable vs savings so
    # the Planning runway can use exactly the hero's "spendable cash" figure
    # instead of the all-positive-balances sum above (which silently counts
    # savings). See _split_balances docstring for the shared classification
    # rules.
    spendable_balance, savings_balance = _split_balances(all_accounts)

    def _serialise_pattern(r: dict) -> dict:
        acct = account_map.get(r.get("account_id") or "") if r.get("account_id") else None
        # dest_* is only ever populated for a MOVEMENT-kind spend series with
        # enough repeat evidence (see `_learn_transfer_destinations`). Every
        # other pattern (ordinary bills, all of `recurring_income`) carries
        # None here, which `_build_cashflow_response` reads as "nothing to
        # mirror".
        dest = dest_by_key.get(r["key"])
        # Card-repayment link + balance-aware amount (see
        # `_learn_card_repayment_destinations` and
        # `_card_repayment_projection`). `card_proj` is only ever non-None
        # for a series in `card_dest_by_key` -- i.e. never for
        # `recurring_income`, which shares this function but has no card
        # repayments in it.
        card_dest = card_dest_by_key.get(r["key"])
        card_proj = card_repayment_projection.get(r["key"])
        avg_amount = r["avg_amount"]
        amount_basis = None
        suppressed = False
        if card_proj:
            avg_amount = card_proj["final_amount"]
            amount_basis = card_proj["amount_basis"]
            suppressed = card_proj["suppressed"]
        return {
            "key":             r["key"],
            # G403: a per-card repayment key carries the card account id, so
            # present issuer plus card name instead. The key stays the identity.
            "display_name":    r.get("display_name") or repayment_display_name(
                r["key"], display_account_name(card_dest["dest_account_name"]) if card_dest else None),
            # G174: set only on a DETECTED entry `_confirmed_income_fallback`
            # deferred to instead of synthesising a duplicate (see its
            # dedupe-guard comment) -- the confirmed stream's own key, so
            # `income_credit_ok` can treat this series as that confirmed
            # stream under a changed payroll reference. None for every
            # ordinary pattern (ordinary bills, recurring_spend, and any
            # income series that isn't standing in for a confirmed one).
            "confirmed_alias": r.get("confirmed_alias"),
            "avg_amount":      round(avg_amount, 2),
            "avg_interval":    r.get("avg_interval"),
            "next_date":       r["next_date"].isoformat(),
            "account_id":      r.get("account_id"),
            "account_name":    acct["name"] if acct else None,
            "account_bank":    acct.get("provider") if acct else None,
            "account_balance": acct["balance"] if acct else None,
            "is_credit_card":  acct.get("is_credit_card", False) if acct else False,
            "category":        r.get("category"),
            "monthly_anchor":  r.get("monthly_anchor"),
            "dest_account_id":   dest["dest_account_id"] if dest else None,
            "dest_account_name": dest["dest_account_name"] if dest else None,
            "dest_account_bank": dest["dest_account_bank"] if dest else None,
            "dest_account_spendable": dest["dest_account_spendable"] if dest else None,
            # G434: an own-savings standing order whose savings account is held elsewhere.
            # Card-repayment destination (Step 1) -- DELIBERATELY separate
            # fields from dest_account_id/spendable above: those feed
            # `internal_inflows` (see `_build_cashflow_response`), and a
            # credit card must never receive a mirrored inflow. These fields
            # are read only by the amount_basis/suppressed handling above
            # and by any future UI wanting to show which card a repayment
            # series pays off; `internal_inflows`'s two read sites both key
            # off `dest_account_id`, never `card_dest_account_id`.
            "card_dest_account_id":   card_dest["dest_account_id"] if card_dest else None,
            "card_dest_account_name": card_dest["dest_account_name"] if card_dest else None,
            "card_dest_account_bank": card_dest["dest_account_bank"] if card_dest else None,
            # Present (non-None) exactly when the estimator (step 3) or the
            # cap (step 2) changed this series' projected amount away from
            # its plain trailing mean. The frontend renders these with a
            # leading "~" (agreed field name/contract, do not rename).
            "amount_basis":    amount_basis,
            # True when the linked card is currently in credit (no
            # outstanding debt): the occurrence-generation loop in
            # `_build_cashflow_response` skips emitting any bill for a
            # suppressed series rather than showing a misleading £0 payment.
            "suppressed":      suppressed,
        }

    # BNPL plan reconstruction (Part 2 of the fix — see app/services/bnpl.py).
    # Deliberately NOT part of `recurring_spend`: these are finite, contractual
    # schedules with a known instalment count, never a cadence for
    # `recurring_judge` to weigh in on (the Part 1 guard already keeps them
    # out of `_detect_recurring`'s input; this is the second reason they
    # never reach the judge — they're never even offered to it).
    # `_build_cashflow_response` turns each of these into a bill entry
    # directly (see its bnpl merge block), the same way it already merges
    # planned one-off expenses, rather than through `_occurrences`'s
    # cadence-stepping — a BNPL projection is a fixed date computed here
    # once, not a pattern to keep re-deriving future occurrences from.
    def _serialise_bnpl(p: dict) -> dict:
        acct = account_map.get(p.get("account_id") or "") if p.get("account_id") else None
        return {
            "provider":        p["provider"],
            "account_id":      p.get("account_id"),
            "account_name":    acct["name"] if acct else None,
            "account_bank":    acct.get("provider") if acct else None,
            "account_balance": acct["balance"] if acct else None,
            "is_credit_card":  acct.get("is_credit_card", False) if acct else False,
            "amount":          round(p["amount"], 2),
            "date":            p["date"].isoformat(),
            "instalment":      p["instalment"],
            "of":              p["of"],
            "plan_anchor":     p["plan_anchor"].isoformat(),
            # True only for the FINAL instalment of a plan reconstructed from
            # fewer than 3 observed instalments — a refund cancels remaining
            # instalments with no bank-feed signal, so this amount must never
            # read as promised. `_build_cashflow_response` reuses the same
            # `amount_basis: "balance_estimate"` contract the frontend
            # already renders with a leading "~" for every other uncertain
            # projected amount (see `_serialise_pattern` above) — this is
            # not a balance estimate, but it is the codebase's one existing
            # per-item "don't treat this figure as fact" marker, and reusing
            # it means the hedge renders correctly without a frontend change.
            "hedged":          p["hedged"],
        }

    bnpl_commitments = [_serialise_bnpl(p) for p in build_bnpl_projections(bnpl_debits)]

    return {
        "recurring_spend":  [_serialise_pattern(r) for r in recurring_spend],
        "bnpl_commitments": bnpl_commitments,
        "recurring_income": [
            {
                **_serialise_pattern(r),
                "occurrences": r.get("occurrences"),
                "income_history": r.get("income_history"),
                "amounts_recent": r.get("amounts_recent"),
                # G157 build step 4: missed-cycles lapse marker, carried
                # through to the cache doc so the companion ask pipeline can
                # raise the payday-confirmation ask without recomputing it.
                # None/False for a detected (non-synthesised) entry, which
                # never lapses by construction (it only exists because a
                # credit landed recently enough to detect it).
                "lapsed": r.get("lapsed", False),
                "missed_cycles": r.get("missed_cycles"),
                "source": r.get("source"),
                # G157 review fix (blocker 2): True when the credit
                # deterministically attached to a confirmed stream landed
                # in a different account than the stream's own usual one --
                # the companion ask pipeline raises "your pay seems to
                # land somewhere new" for this rather than inferring.
                "account_changed_from_usual": r.get("account_changed_from_usual", False),
                "usual_account_id": r.get("usual_account_id"),
            }
            for r in recurring_income
        ],
        # The engine's own vetoes (app/services/recurring_judge.py) — kept
        # distinct from the user's `dismissed_recurring` preference, with the
        # reason and timestamp, so a future UI can surface "Sorted set this
        # aside: <reason>" without conflating the two.
        "engine_vetoed_recurring": engine_vetoed_recurring,
        "avg_daily_spend":  round(avg_daily_spend, 2),
        "available_balance": available_balance,
        "spendable_balance": spendable_balance,
        "savings_balance":  savings_balance,
        # G163/G167 interim lapse signal — see `_late_reliable_income`.
        "late_income":      late_income,
    }


# G177 read path: N concurrent reads of a dirty doc must run ONE recompute,
# and a failing recompute must not be retried by every request. In-process
# (single uvicorn process, same trade-off as derived_caches' debounce dict);
# bounded so it cannot grow with the user count.
_DIRTY_RETRY_SECONDS = 60
_READ_LOCKS_MAX = 512
_read_recompute_locks: dict[str, asyncio.Lock] = {}


def _read_lock(uid: str) -> asyncio.Lock:
    lock = _read_recompute_locks.get(uid)
    if lock is None:
        if len(_read_recompute_locks) >= _READ_LOCKS_MAX:
            for k in [k for k, v in _read_recompute_locks.items() if not v.locked()]:
                del _read_recompute_locks[k]
        lock = _read_recompute_locks[uid] = asyncio.Lock()
    return lock


async def recompute_if_dirty_for_read(uid: str, cached: dict | None) -> dict | None:
    """Return `cached`, or a freshly recomputed doc if a sync marked it dirty
    (`dirty_since`). Single-flight per user; after a failed recompute stamps
    `dirty_retry_after` so reads serve the stale doc for
    _DIRTY_RETRY_SECONDS instead of re-running the expensive compute."""
    if not cached or cached.get("dirty_since") is None:
        return cached

    def _backing_off(doc):
        ra = doc.get("dirty_retry_after")
        return ra is not None and ra > datetime.now()  # naive-ok: cache stamp

    if _backing_off(cached):
        return cached
    async with _read_lock(uid):
        fresh = await cashflow_cache_col.find_one({"_id": uid})
        if not fresh or fresh.get("dirty_since") is None or _backing_off(fresh):
            return fresh or cached  # another reader already recomputed (or is backing off)
        # clear_ai_cache stays True (the default), like the pipeline path:
        # the AI recurring predictions must see the new transactions too.
        await compute_and_cache_cashflow(uid)
        after = await cashflow_cache_col.find_one({"_id": uid})
        if after is not None and after.get("dirty_since") is not None:
            await cashflow_cache_col.update_one(
                {"_id": uid},
                {"$set": {"dirty_retry_after": datetime.now() + timedelta(seconds=_DIRTY_RETRY_SECONDS)}},  # naive-ok: cache stamp
            )
        return after or fresh


async def serve_stored_cashflow_for_read(uid: str, cached: dict | None) -> dict | None:
    """E20: the E18 contract for a reader that is not GET /cashflow itself.

    A request path never recomputes the cashflow patterns on a stored doc. A
    doc a sync marked dirty (G177), one written by an older PATTERNS_VERSION or
    one with an owed worker rerun (`model_work_pending`) is returned as it
    stands and the recompute is enqueued on the worker (single-flight per user,
    job `recompute:<uid>`). Only a MISSING doc computes here, because there is
    nothing to serve; that compute never calls the model (the API process
    forbids it) and the worker is enqueued behind it. Returns None only when
    even that compute left no doc."""
    if cached:
        reason = None
        if cached.get("dirty_since") is not None:
            reason = "dirty"
        elif (cached.get("patterns_version") or 0) < PATTERNS_VERSION:
            reason = "patterns_version"
        elif cached.get("model_work_pending"):
            reason = "model_work"
        if reason:
            await _derived_caches.enqueue_cashflow_recompute(uid, reason=reason)
        return cached
    await compute_and_cache_cashflow(uid, clear_ai_cache=False)
    after = await cashflow_cache_col.find_one({"_id": uid})
    # Same as get_cashflow's inline path: an owed model rerun is throttle-exempt.
    await _derived_caches.enqueue_cashflow_recompute(
        uid, reason="model_work" if (after or {}).get("model_work_pending") else "no_cache")
    return after


def _ms(dt: datetime) -> datetime:
    """Truncate to Mongo's millisecond precision so the in-memory watermark
    and the stored one compare equal."""
    return dt.replace(microsecond=(dt.microsecond // 1000) * 1000)


async def compute_and_cache_cashflow(uid: str, clear_ai_cache: bool = True) -> bool:
    """Compute patterns and cache them. True only when this invocation stored them.

    Existing background callers ignore the result; an awaited review finish uses
    it to distinguish a successful write from a swallowed computation failure.
    """
    # G177/G190: the moment this recompute starts READING. It is the doc's
    # `computed_from` watermark: the write below only lands if no recompute
    # that started later has already landed, so a slow older task can never
    # overwrite a newer snapshot (a category correction made after the older
    # task's reads began). It also decides whether `dirty_since` may be
    # cleared: only a stamp this recompute started after.
    started_at = _ms(datetime.now())  # naive-ok: cache watermark, compared only with other naive cache stamps
    try:
        # Clear the in-process AI cache so the next compute gets fresh predictions.
        # Dismiss/restore skip this — they only change filters, so the cached
        # AI predictions stay valid and the rebuild takes milliseconds.
        if clear_ai_cache:
            _ai_recurring_cache.pop(uid, None)
        # E18: model work THIS compute owed but could not do (the API
        # process forbids model calls) is tracked per compute and recorded ON
        # the doc, so it survives a throttled or deduplicated enqueue, a lost
        # CAS, a restart and an overlapping compute; the worker's write (gate
        # open, nothing owed) clears it.
        with _recurring_judge.track_model_work() as _mw:
            data = await _compute_cashflow_patterns(uid)
        _owed_model_work = _mw["owed"]
        if _owed_model_work:
            data["model_work_pending"] = True
        data["computed_at"] = datetime.now()
        data["patterns_version"] = PATTERNS_VERSION
        # Which build of the engine produced this doc (G159): the reconcile
        # and the worker's deploy-time pass compare it with the running
        # build (app.services.derived_caches) so an engine change reaches
        # every user's forecast without waiting for a new transaction or a
        # hand-bumped PATTERNS_VERSION.
        data["engine_build"] = engine_build()
        # Refresh the memoised monthly cash-flow alongside the patterns so
        # per-request callers (safe-to-spend, debt, savings) read it for free.
        try:
            from app.services.cashflow import monthly_cashflow as _mcf, MONTHLY_CF_VERSION as _MONTHLY_CF_VERSION
            _cf = await _mcf(uid, datetime.now() - timedelta(days=90))
            data["monthly_cf"] = {"data": _cf, "computed_at": datetime.now(), "version": _MONTHLY_CF_VERSION}  # naive-ok: hour-scale cache stamp
        except Exception as _mcf_e:
            print(f"[cashflow_cache] monthly_cf refresh failed for {uid}: {_mcf_e}")
        data["computed_from"] = started_at
        try:
            await cashflow_cache_col.update_one(
                # Compare-and-swap on the watermark. If a newer recompute has
                # already landed the filter matches nothing, the upsert then
                # tries to insert the same _id and Mongo raises
                # DuplicateKeyError: this (older) task lost, which is correct.
                {"_id": uid, "$or": [
                    {"computed_from": {"$exists": False}},
                    {"computed_from": {"$lte": started_at}},
                ]},
                # Fresh transactions/categories can move the 90-day medians the
                # Spend tiles compare against, so the memoised per-category
                # baselines go with the stale cashflow (see pace._read_cached_baseline).
                {"$set": data, "$unset": (
                    {"total_baselines": ""} if _owed_model_work
                    else {"total_baselines": "", "model_work_pending": ""}
                )},
                upsert=True,
            )
        except DuplicateKeyError:
            print(f"[cashflow_cache] recompute for {uid} superseded by a newer one; not written")
            return False
        # Clear the sync-staleness stamp (G177) iff it predates this
        # recompute's reads; one set after they began survives for the next.
        from app.services.derived_caches import clear_dirty
        await clear_dirty(uid, started_at)
        # Fresh data invalidates the response caches (same-process memory
        # layer here; the per-user data version bump below is what actually
        # makes every OTHER process's cached entries — and Mongo's — stale,
        # bounded at 6h if a version-bump signal is ever missed).
        # H146: awaited, so the bump has landed before the caller's next
        # version-compare (the money shape CAS in recompute_derived_caches).
        await response_cache.ainvalidate(uid)
        # G537: at sync, before any walk reads the forecast, settle due bills a
        # stored payment already paid under different wording (tiers 1 and 2 always;
        # tier 3 only where model calls are allowed, else the worker is owed it).
        from app.services import payment_check as _payment_check
        _pc = await _payment_check.run_for_user(uid)
        if _pc.get("owed"):
            _owed_model_work = True
        if _owed_model_work:
            # E18: this process may not call the model (the API), and the
            # compute skipped a judgement it owed; the worker finishes it.
            # The marker on the doc is the durable record; this enqueue is
            # the fast path and any later read re-enqueues if it is dropped.
            from app.services.derived_caches import enqueue_cashflow_recompute
            await enqueue_cashflow_recompute(uid, reason="model_work")
        return True
    except Exception as e:
        print(f"[cashflow_cache] compute failed for {uid}: {e}")
        return False


@router.get("/cashflow/at-risk-count")
async def at_risk_count(user: dict = Depends(current_user)):
    """Bills due strictly before the user's next payday that their account genuinely can't cover.

    Uses a running-balance simulation per account rather than comparing each bill
    in isolation.  The naive approach (bill.amount > account_balance) over-counts
    because N bills sharing one under-funded account each trip the check, inflating
    the badge by up to N-1.  The simulation walks bills and income in chronological
    order and only marks a bill at-risk when the running balance at that point in
    time is insufficient — reflecting payment sequencing and incoming income.
    """
    cached = await cashflow_cache_col.find_one({"_id": user["email"]})
    # E20 (E18 contract): never recompute on this request. A dirty, old-version
    # or model-work-pending doc is served as it stands and the worker recompute
    # is enqueued; a missing doc computes once, judge-free, and enqueues. The
    # stale figures are the same shape the badge always read.
    cached = await serve_stored_cashflow_for_read(user["email"], cached)
    if not cached:
        return {"count": 0}
    resp = await _build_cashflow_response(cached, uid=user["email"])

    # G364: the shared window-inputs builder (services/window_inputs.py)
    # turns the response, prefs and live balances into the lists the walk
    # below reads. This caller's own settings: balances of the accounts the
    # bills sit on only, looked up by id in both collections; no re-stamp
    # (the response builder already stamped), no exclusion re-drop.
    from app.services.window_inputs import bill_account_loader, build_window_inputs
    _user_prefs = await preferences_col.find_one({"user_id": user["email"]}) or {}
    _wi = await build_window_inputs(
        user["email"], resp, _user_prefs,
        load_balances=bill_account_loader(accounts_col, yapily_accounts_col),
    )
    window_income = _wi.window_income
    assessable_bills = _wi.assessable_bills
    if not assessable_bills:
        return {"count": 0}
    # G365: the walk is the one per-account walk (services/account_walk.py),
    # the same source the cover plan's closing walk reads. This caller's own
    # settings (the W-differences in that module's docstring): an inflow is
    # credited only to an account a bill of its own already seeded
    # (`inflow_admit="seeded"`, never seeding a new account, since an account
    # with no assessable bill can never be "at risk"), and there is no
    # preview salary. Income is credited ONLY to the account its history
    # actually landed in, and only when the prediction is reliable (see
    # `income_credit_ok`). G167: no reliability gate on an inflow and no
    # late-income line for one (see the comment block above `walk_sort_key`
    # in services/companion.py). G479: an inflow always counts, whether or
    # not its SOURCE can fund it (the G360 gate is gone). G163: same-day, credits before debits.
    from app.services.account_walk import count_at_risk, walk_events, window_events

    events, seed, _credited = window_events(_wi)
    _running, _min_running, _shortfall, bounced = walk_events(events, seed)

    # A deficit cascades (a bounced bill still debits the balance, so every
    # later item on a short account counts until income recovers it). G438: an
    # own-account movement counts like any predicted payment.
    at_risk = count_at_risk(bounced)

    return {"count": at_risk}


@router.post("/cashflow/dismiss-recurring")
async def dismiss_recurring(body: dict, user: dict = Depends(current_user)):
    """'Not a bill': permanently exclude a merchant from upcoming-payment
    prediction and rebuild the cashflow cache.

    Also stamps `dismissed_recurring_meta[key]` = {dismissed_at: now,
    hidden: false} — the undo-log's own record of *when* this happened,
    kept alongside (never instead of) `dismissed_recurring`, which stays
    the bare list of excluded keys and the sole source of truth for
    exclusion itself. See GET /dismissed-series for how the two combine.
    """
    uid = user["email"]
    key = (body.get("key") or "").strip()
    if not key:
        raise HTTPException(400, "key required")
    _affected = await affected_accounts.affected_for_removal(uid, key)  # G514/G517: stored results only, read before the version bump
    prefs = await preferences_col.find_one({"user_id": uid}) or {}
    meta = dict(prefs.get("dismissed_recurring_meta") or {})
    meta[key] = {"dismissed_at": datetime.now(), "hidden": False}
    await preferences_col.update_one(
        {"user_id": uid},
        {
            "$addToSet": {"dismissed_recurring": key},
            "$set": {"user_id": uid, "dismissed_recurring_meta": meta},
        },
        upsert=True,
    )
    # G510: this rebuild stays awaited. The dismissal filter is applied when the
    # stored forecast is computed, and about 19 other readers (committed spend,
    # pace, debt plan, card statements, Penny tools) use that stored doc directly,
    # so replying before it lands would let them show a dismissed series as live.
    # AI predictions are kept (clear_ai_cache=False), so it is a transaction read
    # plus pattern pass, not a model call.
    await compute_and_cache_cashflow(uid, clear_ai_cache=False)
    return _ok_after_override(await _refresh_after_override(uid), _affected)


@router.post("/cashflow/payment-check/not-this-one")
async def payment_check_not_this_one(body: dict, user: dict = Depends(current_user)):
    """G537 "Not this one": the payment the check matched to this bill is not its
    payment. It is excluded for this bill for good, anything it taught the card's
    rule or the bill's alias is undone, and the bill counts again."""
    uid = user["email"]
    key = str(body.get("bill_key") or "").strip()
    if not key or len(key) > 300:
        raise HTTPException(400, "bill_key required")
    from app.services import payment_check as _payment_check
    if not await _payment_check.not_this_one(uid, key):
        raise HTTPException(404, "No matched payment for this bill")
    return {"ok": True}


@router.post("/cashflow/payment-check/answer")
async def payment_check_answer(body: dict, user: dict = Depends(current_user)):
    """G538 "Check this": the one-tap yes or no. Scoped to the caller's own open
    check, bill and transaction (the key and the payment are looked up under
    their user id, never trusted from the request)."""
    uid = user["email"]
    key = str(body.get("bill_key") or "").strip()
    answer = body.get("answer")
    if not key or len(key) > 300:
        raise HTTPException(400, "bill_key required")
    if answer not in ("yes", "no"):
        raise HTTPException(400, "answer must be yes or no")
    from app.services import payment_check as _payment_check
    result = await _payment_check.answer_check(uid, key, answer == "yes")
    if result == "missing":
        raise HTTPException(404, "No open check for this bill")
    if result == "stale":
        # Closed, nothing changed: the payment or the bill is no longer what was asked about.
        return {"ok": False, "stale": True, "message": "This payment has already been matched."}
    return {"ok": True}


@router.post("/cashflow/restore-recurring")
async def restore_recurring(body: dict, user: dict = Depends(current_user)):
    """Undo a dismiss: allow the merchant back into predictions and rebuild.

    Removes both the key (from `dismissed_recurring`) and its meta entry
    (from `dismissed_recurring_meta`) — a restored series has nothing left
    for the undo-log to track, so no meta should linger for it.
    """
    uid = user["email"]
    key = (body.get("key") or "").strip()
    if not key:
        raise HTTPException(400, "key required")
    _affected = await affected_accounts.affected_for_series(uid, key, False)  # G514: stored results only, read before the version bump
    prefs = await preferences_col.find_one({"user_id": uid}) or {}
    meta = dict(prefs.get("dismissed_recurring_meta") or {})
    meta.pop(key, None)
    await preferences_col.update_one(
        {"user_id": uid},
        {"$pull": {"dismissed_recurring": key}, "$set": {"dismissed_recurring_meta": meta}},
    )
    await compute_and_cache_cashflow(uid, clear_ai_cache=False)
    return _ok_after_override(await _refresh_after_override(uid), _affected)


# ── Undo-log: /dismissed-series ─────────────────────────────────────────
#
# Owner decision, 2026-08-28 (verbatim intent): entries older than 60 days
# are hidden from the user's view (the exclusion itself continues
# regardless); a "delete" completely hides the entry from view "but we
# still know never to include it" — the key is retained forever. This is a
# pure VISIBILITY layer over two existing exclusion mechanisms
# (dismissed_recurring, engine_vetoed_recurring) — nothing here ever makes
# a key start projecting again except the explicit override endpoint.

DISMISSED_SERIES_WINDOW_DAYS = 60
# How far back to scan the user's own transaction history for display
# enrichment (display_name/bank/typical_amount/cadence_label/last_seen) —
# matches the 180-day window `_compute_cashflow_patterns` already reads for
# recurring-BILL detection, so a series enrichment sees the same evidence
# the detector itself would have.
_ENRICH_LOOKBACK_DAYS = 180


def _within_window(ts, now: datetime, days: int = DISMISSED_SERIES_WINDOW_DAYS) -> bool:
    """True when `ts` is within `days` of `now`. Takes `now` explicitly
    (never calls datetime.now() itself) so callers — and tests — can pin
    the reference instant precisely rather than racing the wall clock
    around a day boundary. `ts` may be a real datetime (the normal case,
    both storage sites below use datetime.now()/judged_at) or, defensively,
    an ISO string."""
    if ts is None:
        return False
    if isinstance(ts, str):
        try:
            ts = datetime.fromisoformat(ts)
        except ValueError:
            return False
    if not isinstance(ts, datetime):
        return False
    delta = now - ts
    return timedelta(0) <= delta <= timedelta(days=days)


def _stamp_missing_meta(dismissed: list, meta: dict, now: datetime) -> tuple[dict, bool]:
    """Lazy migration for `dismissed_recurring` keys that predate
    `dismissed_recurring_meta`: stamp dismissed_at=now, hidden=false the
    first time this runs for a given key. Deliberately NOT backdated to the
    (unknown) original dismissal — the 60-day undo-log clock starts at
    migration, so the owner gets one full review window on legacy
    dismissals rather than every pre-existing dismissal instantly aging out
    of view the moment this feature ships. Returns (possibly-unchanged
    meta, whether anything changed) so the caller only writes when needed.
    """
    updated = dict(meta)
    changed = False
    for key in dismissed:
        if key not in updated:
            updated[key] = {"dismissed_at": now, "hidden": False}
            changed = True
    return updated, changed


def _cadence_label_for_dates(dates: list) -> str | None:
    """Plain-English cadence phrase for /dismissed-series display only —
    NOT used by the detector (_detect_recurring keeps its own, stricter,
    interval-tolerance gates). Returns None whenever the pattern isn't
    clean enough to name with confidence, rather than guessing."""
    if len(dates) < 2:
        return None
    days = sorted(d.date() if hasattr(d, "date") else d for d in dates)
    intervals = [(days[i] - days[i - 1]).days for i in range(1, len(days))]
    avg = sum(intervals) / len(intervals)
    spread = max(intervals) - min(intervals)
    if 25 <= avg <= 35:
        return "monthly" if spread <= 4 else "roughly monthly"
    if 20 <= avg <= 45:
        return "roughly monthly"
    if 5 <= avg <= 9:
        return "weekly"
    return None


async def _enrich_dismissed_keys(uid: str, keys: set) -> dict:
    """Best-effort display fields for each series `key`, derived from the
    user's own recent transaction history via the SAME `series_key`
    bucketing `_detect_recurring` uses (not reinvented). A key with no
    matching transactions in `_ENRICH_LOOKBACK_DAYS` — a very old
    dismissal, or an engine veto whose evidence has since rolled off —
    falls back to the raw key as display_name and None for the rest,
    rather than failing the whole listing.
    """
    empty = {"display_name": None, "bank": None, "typical_amount": None,
              "cadence_label": None, "last_seen": None}
    if not keys:
        return {}

    cutoff = datetime.now() - timedelta(days=_ENRICH_LOOKBACK_DAYS)
    proj = {"merchant_name": 1, "description": 1, "amount": 1, "date": 1, "account_id": 1,
            "own_transfer_match": 1}
    raw: list = await transactions_col.find({"user_id": uid, "date": {"$gte": cutoff}}, proj).to_list(None)
    raw += await yapily_transactions_col.find({"user_id": uid, "date": {"$gte": cutoff}}, proj).to_list(None)

    buckets: dict = defaultdict(list)
    for t in raw:
        k = series_key(t)
        if k in keys:
            buckets[k].append(t)

    bank_by_account: dict = {}
    if any(buckets.values()):
        acct_proj = {"provider": 1}
        for col in (accounts_col, yapily_accounts_col):
            async for a in col.find({"user_id": uid}, acct_proj):
                bank_by_account[str(a["_id"])] = a.get("provider")

    result: dict = {}
    for key in keys:
        items = sorted(buckets.get(key, []), key=lambda t: t["date"])
        if not items:
            result[key] = {**empty, "display_name": repayment_display_name(key) or key}
            continue
        latest = items[-1]
        display_name = (latest.get("merchant_name") or latest.get("description") or key).strip() or key
        display_name = repayment_display_name(key, None) or display_name
        amounts = sorted(abs(float(t.get("amount", 0))) for t in items)
        typical_amount = round(amounts[len(amounts) // 2], 2)
        last_seen_dt = latest["date"]
        last_seen = (last_seen_dt.date() if hasattr(last_seen_dt, "date") else last_seen_dt).isoformat()
        acct_id = latest.get("account_id")
        bank = bank_by_account.get(str(acct_id)) if acct_id else None
        result[key] = {
            "display_name": display_name,
            "bank": bank,
            "typical_amount": typical_amount,
            "cadence_label": _cadence_label_for_dates([t["date"] for t in items]),
            "last_seen": last_seen,
        }
    return result


def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


@router.get("/dismissed-series")
async def dismissed_series(user: dict = Depends(current_user)):
    """The undo-log: every user dismissal and engine veto still within the
    60-day review window and not individually hidden. Filtering happens
    entirely server-side — a hidden or stale row never reaches the client.
    """
    uid = user["email"]
    now = datetime.now()
    prefs = await preferences_col.find_one({"user_id": uid}) or {}
    dismissed = list(prefs.get("dismissed_recurring") or [])
    vetoed_hidden = set(prefs.get("vetoed_hidden") or [])

    meta, migrated = _stamp_missing_meta(dismissed, dict(prefs.get("dismissed_recurring_meta") or {}), now)
    if migrated:
        await preferences_col.update_one(
            {"user_id": uid},
            {"$set": {"dismissed_recurring_meta": meta, "user_id": uid}},
            upsert=True,
        )

    user_keys = [
        k for k in dismissed
        if not (meta.get(k) or {}).get("hidden")
        and _within_window((meta.get(k) or {}).get("dismissed_at"), now)
    ]

    cached = await cashflow_cache_col.find_one({"_id": uid}) or {}
    engine_entries = [
        e for e in (cached.get("engine_vetoed_recurring") or [])
        if e.get("key") not in vetoed_hidden and _within_window(e.get("vetoed_at"), now)
    ]

    enrichment = await _enrich_dismissed_keys(uid, set(user_keys) | {e["key"] for e in engine_entries})

    user_rows = [
        {**enrichment[k], "key": k, "dismissed_at": _iso((meta.get(k) or {}).get("dismissed_at"))}
        for k in user_keys
    ]
    engine_rows = [
        {
            **enrichment[e["key"]], "key": e["key"],
            "reason": e.get("reason"), "confidence": e.get("confidence"),
            "vetoed_at": _iso(e.get("vetoed_at")),
        }
        for e in engine_entries
    ]
    return {"user": user_rows, "engine": engine_rows}


@router.post("/dismissed-series/hide")
async def hide_dismissed_series(body: dict, user: dict = Depends(current_user)):
    """Hide (or, hidden=false, un-hide) one undo-log row from GET
    /dismissed-series without touching the exclusion it represents — a
    "delete" in the owner's language. For provenance="user" this flips
    `dismissed_recurring_meta[key].hidden`; for "engine" it adds/removes
    `key` from `vetoed_hidden`. `hidden=false` exists specifically so the
    client's undo toast can reverse a hide through this same endpoint,
    without a second mechanism.

    Both provenances 404 on a `key` that doesn't refer to a real row,
    matching shape — otherwise an arbitrary string could grow
    `vetoed_hidden` unboundedly with nothing to ever unhide. Engine
    UNHIDE is the one asymmetric case: it validates against
    `vetoed_hidden` membership instead of the live veto list, because the
    veto entry may legitimately have rolled off `engine_vetoed_recurring`
    (a re-judge, a dismiss, a recompute) by the time the user's undo toast
    fires — an unhide for a key you previously hid must still succeed.
    """
    uid = user["email"]
    key = (body.get("key") or "").strip()
    provenance = body.get("provenance")
    hidden = bool(body.get("hidden"))
    if not key or provenance not in ("user", "engine"):
        raise HTTPException(400, "key and provenance ('user'|'engine') required")

    if provenance == "user":
        prefs = await preferences_col.find_one({"user_id": uid}) or {}
        dismissed = list(prefs.get("dismissed_recurring") or [])
        if key not in dismissed:
            raise HTTPException(404, "not a dismissed key")
        meta, _ = _stamp_missing_meta(dismissed, dict(prefs.get("dismissed_recurring_meta") or {}), datetime.now())
        entry = dict(meta.get(key) or {"dismissed_at": datetime.now()})
        entry["hidden"] = hidden
        meta[key] = entry
        await preferences_col.update_one(
            {"user_id": uid},
            {"$set": {"dismissed_recurring_meta": meta, "user_id": uid}},
            upsert=True,
        )
    else:
        prefs = await preferences_col.find_one({"user_id": uid}) or {}
        cached = await cashflow_cache_col.find_one({"_id": uid}) or {}
        vetoed_keys = {e.get("key") for e in (cached.get("engine_vetoed_recurring") or [])}
        if hidden:
            if key not in vetoed_keys:
                raise HTTPException(404, "not a vetoed key")
        else:
            vetoed_hidden = set(prefs.get("vetoed_hidden") or [])
            if key not in vetoed_keys and key not in vetoed_hidden:
                raise HTTPException(404, "not a vetoed key")
        op = {"$addToSet": {"vetoed_hidden": key}} if hidden else {"$pull": {"vetoed_hidden": key}}
        await preferences_col.update_one(
            {"user_id": uid}, {**op, "$set": {"user_id": uid}}, upsert=True
        )
    return {"ok": True}


@router.post("/dismissed-series/override")
async def override_engine_veto(body: dict, user: dict = Depends(current_user)):
    """User says "this IS recurring": permanently exempt `key` from the
    engine's veto (recurring_judge.apply_verdicts skips it for good, even
    across re-judges — see that function's docstring) and let it back into
    the live projection immediately via the same cache rebuild dismiss/
    restore already trigger.

    404s when `key` is neither a live veto nor an existing override —
    same "don't let an arbitrary string grow this list" guard as the hide
    endpoint. A repeat override of a key already in `judge_overrides` is
    treated as idempotent success, not an error, since re-submitting an
    override you already hold is a legitimate no-op for a client, not a
    mistaken key.
    """
    uid = user["email"]
    key = (body.get("key") or "").strip()
    if not key:
        raise HTTPException(400, "key required")

    prefs = await preferences_col.find_one({"user_id": uid}) or {}
    judge_overrides = set(prefs.get("judge_overrides") or [])
    if key not in judge_overrides:
        cached = await cashflow_cache_col.find_one({"_id": uid}) or {}
        vetoed_keys = {e.get("key") for e in (cached.get("engine_vetoed_recurring") or [])}
        if key not in vetoed_keys:
            raise HTTPException(404, "not a vetoed key")

    await preferences_col.update_one(
        {"user_id": uid},
        {"$addToSet": {"judge_overrides": key}, "$set": {"user_id": uid}},
        upsert=True,
    )
    # Belt-and-braces: drop the now-stale cached veto entry immediately,
    # in addition to the full recompute below (which would also drop it
    # via apply_verdicts, but a recompute failure must not leave a
    # contradictory cached entry sitting alongside the fresh override).
    await cashflow_cache_col.update_one({"_id": uid}, {"$pull": {"engine_vetoed_recurring": {"key": key}}})
    await compute_and_cache_cashflow(uid, clear_ai_cache=False)
    return {"ok": True}


def _validate_schedule(schedule: dict) -> dict | None:
    """Validate a user-provided schedule dict. Returns cleaned dict or None if invalid."""
    if not isinstance(schedule, dict):
        return None
    t = schedule.get("type")
    if t not in ("weekly", "biweekly", "day_of_month", "last_weekday"):
        return None
    if t in ("weekly", "last_weekday"):
        wd = schedule.get("weekday")
        if not isinstance(wd, int) or not (0 <= wd <= 6):
            return None
        return {"type": t, "weekday": wd}
    if t == "biweekly":
        wd = schedule.get("weekday")
        if not isinstance(wd, int) or not (0 <= wd <= 6):
            return None
        anchor_str = schedule.get("anchor", "")
        try:
            anchor_date = _date.fromisoformat(str(anchor_str))
        except (ValueError, TypeError):
            anchor_date = timeutil.user_today()
        # Shift anchor to the nearest matching weekday (forward)
        delta = (wd - anchor_date.weekday()) % 7
        if delta != 0:
            anchor_date = anchor_date + timedelta(days=delta)
        return {"type": t, "weekday": wd, "anchor": anchor_date.isoformat()}
    if t == "day_of_month":
        day = schedule.get("day")
        if not isinstance(day, int) or not (1 <= day <= 31):
            return None
        return {"type": t, "day": day}
    return None


# G510: override writes return as soon as the version is bumped; the warm runs
# in a per-user background loop (never two at once, never one per edit).
_override_warm: dict[str, dict] = {}
_SERIES_ROWS_CACHE = "upcoming_series_rows"
_series_sink: contextvars.ContextVar[dict | None] = contextvars.ContextVar("g510_series_sink", default=None)


def _ok_after_override(version: int | None, affected_account_ids: list[str] | None = None) -> dict:
    """G510 contract for the client: `data_version` is the version the write
    produced. Every read after this reply is computed or served under a newer
    or equal version, so it can never be a pre-edit figure; `refreshing` says
    the stored results are being rebuilt, so a read may be slower, not wrong.

    G514: `affected_account_ids` lists the accounts whose figures can move (the
    paying account plus any account a stored suggested move or earmark links to
    it), or null for "every account" when that cannot be told from stored
    results. See app.services.affected_accounts."""
    if not version:
        return {"ok": True, "affected_account_ids": affected_account_ids}
    return {"ok": True, "data_version": version, "refreshing": True, "affected_account_ids": affected_account_ids}


async def _refresh_after_override(uid: str) -> int | None:
    """G510 (H145): after a write that changes what Home and Upcoming show,
    bump the data version synchronously (cheap, and the guarantee: every cached
    response is stale from this point, so no read can serve a pre-edit figure)
    and hand the rebuild to a background loop. Returns the new version.

    No forecast recompute here: overrides apply when the cashflow response is
    built. Not a bill rebuilds the stored forecast itself before calling this.

    The override is already written, so nothing here may fail the request."""
    try:
        version = await response_cache.ainvalidate(uid)
    finally:
        from app.services import reduce_ledger
        reduce_ledger.disarm()  # G518: only bumps up to here belong to the reduce-only edit
    _schedule_override_warm(uid)
    return version


def _schedule_override_warm(uid: str) -> None:
    """Start the background warm for uid, or mark the running one dirty so it
    goes round again (single flight, coalescing: N rapid edits cost at most
    one extra pass). No await between the check and the set, so no race."""
    state = _override_warm.get(uid)
    if state is not None:
        state["dirty"] = True
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.warning("override refresh: no running loop for %s, warm skipped", uid)
        return
    state = {"dirty": False, "task": None}
    _override_warm[uid] = state
    state["task"] = loop.create_task(_override_warm_loop(uid, state))


async def _override_warm_loop(uid: str, state: dict) -> None:
    try:
        from app.services import warmup
        while True:
            state["dirty"] = False
            try:
                # A warm that began before this edit cannot hold post-edit
                # figures (its writes are version-skipped); let it finish and
                # start a fresh one rather than joining it. Shielded so that
                # cancelling this loop never cancels the shared warm task.
                prior = getattr(warmup, "_inflight", {}).get(uid)
                if prior is not None and not prior.done():
                    try:
                        await asyncio.shield(prior)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.exception("override refresh: pre-edit warm failed for %s", uid)
                sink: dict = {"uid": uid, "rows": None}
                token = _series_sink.set(sink)
                try:
                    await warmup.warm_user(uid, include_cover_plan=False)  # E17: keep the cover-plan compute off the request path
                finally:
                    _series_sink.reset(token)
                if sink["rows"] is not None:
                    v, by_name = sink["rows"]
                    await response_cache.aput(_SERIES_ROWS_CACHE, uid, by_name, version=v)
                else:
                    await _store_series_rows(uid)  # the warm built no cashflow response
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("override refresh: background warm failed for %s", uid)
            if not state["dirty"]:
                break
    finally:
        # Synchronous with the dirty check above: a later edit starts a new loop.
        if _override_warm.get(uid) is state:
            _override_warm.pop(uid, None)


async def _drain_override_warm() -> None:
    """Await every pending background warm (tests and shutdown)."""
    while _override_warm:
        tasks = [s["task"] for s in _override_warm.values() if s.get("task")]
        if not tasks:
            break
        await asyncio.gather(*tasks, return_exceptions=True)


def _series_rows_by_name(resp: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for b in list(resp.get("upcoming_bills") or []) + list(resp.get("upcoming_income") or []):
        if b.get("name") and b.get("occurrence_id"):
            out.setdefault(b["name"], []).append({
                "occurrence_id": b.get("occurrence_id"),
                "date": b.get("original_date") or b.get("expected_date"),
                "edited": bool(b.get("edited")),
            })
    return out


def _pattern_sig(pat: dict, rule_docs: list[dict], income_streams: list | None = None) -> str:
    """What decides a series' raw occurrence dates: its stored pattern fields, any saved rule and the
    confirmed income schedules (preferences.income_streams). Stored rows whose signature differs from
    the current one are not re-resolvable and force a build."""
    parts = [str("monthly_anchor" in pat), str(pat.get("confirmed_alias"))]
    parts += [str(pat.get(f)) for f in ("next_date", "avg_interval", "monthly_anchor")]
    parts += sorted(json.dumps(r.get("schedule"), sort_keys=True, default=str) for r in rule_docs if saved_key_applies(r.get("key"), pat.get("key")))
    parts.append(json.dumps(income_streams or [], sort_keys=True, default=str))
    return hashlib.sha1("|".join(parts).encode()).hexdigest()


async def _series_inputs(uid: str) -> tuple[list[dict], list | None]:
    rule_docs = await upcoming_rules_col.find({"uid": uid}).to_list(None)
    prefs_doc = await preferences_col.find_one({"user_id": uid}, {"income_streams": 1}) or {}
    return rule_docs, prefs_doc.get("income_streams")


async def _series_payload(resp: dict, cached: dict, uid: str) -> dict:
    """What is stored: {"series": [{"key", "rows", "sig"}]}. A list, not a dict keyed by bill name,
    because bill names are free text and Mongo field names must not hold dots, dollars or NULs."""
    by_name = _series_rows_by_name(resp)
    rule_docs, streams = await _series_inputs(uid)
    pats = {p["key"]: p for p in list(cached.get("recurring_spend", [])) + list(cached.get("recurring_income", [])) if p.get("key")}
    return {"series": [
        {"key": k, "rows": rows, "sig": _pattern_sig(pats[k], rule_docs, streams) if k in pats else None}
        for k, rows in by_name.items()
    ]}


def _stored_series(payload: dict | None, key: str) -> dict | None:
    for e in (payload or {}).get("series") or []:
        if e.get("key") == key:
            return e
    return None


async def _store_series_rows(uid: str) -> None:
    """Build the per-series occurrence rows once, under a version pinned first,
    so the G503 collision check can read them instead of building a response."""
    v = await response_cache.snapshot(uid)
    cached = await cashflow_cache_col.find_one({"_id": uid})
    if not cached:
        return
    resp = await _build_cashflow_response(cached, uid=uid)
    await response_cache.aput(_SERIES_ROWS_CACHE, uid, await _series_payload(resp, cached, uid), version=v)


async def _series_rows(uid: str, key: str, cached: dict | None) -> list[dict]:
    """Rows for one series, never from a response build after an edit.

    1. Current stored rows (version-checked) when the warm has refilled them.
    2. Otherwise (every override bumps the version, so this is the normal case
       just after an edit) the last stored rows of any version: an occurrence's
       raw date is stable across edits, so its raw ids are re-resolved against
       the current saved overrides, which is exactly what the build does for
       dates and the edited flag.
    3. Only a user with nothing stored, or whose pattern or rule for this series
       changed since (a sync, apply-rule, clear-rule: the raw dates moved), pays
       for a build, which also refills the store."""
    hit = await response_cache.aget(_SERIES_ROWS_CACHE, uid)
    if hit is not None:
        return list((_stored_series(hit, key) or {}).get("rows") or [])
    stale = await response_cache.astale(_SERIES_ROWS_CACHE, uid)
    pat = next((p for p in (cached or {}).get("recurring_spend", []) + (cached or {}).get("recurring_income", []) if p.get("key") == key), None)
    entry = _stored_series(stale, key)
    if entry is not None and pat is not None:
        # Only when the series' pattern, rule and income schedules are the ones the rows were built from: a
        # sync, a rule change or a schedule change moves the raw dates, and then the build below is the only honest answer.
        rule_docs, streams = await _series_inputs(uid)
        if entry.get("sig") == _pattern_sig(pat, rule_docs, streams):
            raws = sorted({d for d in (_ov_parse(r.get("occurrence_id")) for r in (entry.get("rows") or [])) if d})
            if not raws:
                return []
            overrides = await upcoming_overrides_col.find({"uid": uid}).to_list(None)
            resolved = resolve_series_occurrences(raws, pat.get("avg_amount") or 0, float(pat.get("avg_interval") or 30), overrides, saved_key_applies, key)
            return [{"occurrence_id": r["raw"], "date": r["final"], "edited": r["edited"]} for r in resolved]
    if not cached:
        return []
    v = await response_cache.snapshot(uid)
    resp = await _build_cashflow_response(cached, uid=uid)
    await response_cache.aput(_SERIES_ROWS_CACHE, uid, await _series_payload(resp, cached, uid), version=v)
    return _series_rows_by_name(resp).get(key, [])


@router.post("/cashflow/edit-upcoming")
async def edit_upcoming(body: dict, user: dict = Depends(current_user)):
    """Override a single upcoming occurrence's date and/or amount."""
    uid = user["email"]
    key = (body.get("key") or "").strip()
    date_str = (body.get("occurrence_id") or body.get("date") or "").strip()  # G502: the raw predicted date
    scope = (body.get("scope") or "one").strip()
    new_date = (body.get("new_date") or "").strip() or None
    new_amount = body.get("new_amount")

    if not key:
        raise HTTPException(400, "key required")
    _affected = await affected_accounts.affected_for_series(  # G514: stored results only, read before the version bump
        uid, key, await affected_accounts.edit_reduces_need(uid, key, date_str, new_date, new_amount))
    if not date_str:
        raise HTTPException(400, "date required")
    if scope not in ("one", "future"):
        raise HTTPException(400, "scope must be 'one' or 'future'")
    # Validate ISO dates
    try:
        _date.fromisoformat(date_str)
        if new_date:
            _date.fromisoformat(new_date)
    except ValueError:
        raise HTTPException(400, "invalid date format, use ISO 8601 (YYYY-MM-DD)")
    if new_amount is not None:
        try:
            new_amount = float(new_amount)
            if new_amount <= 0:
                raise ValueError
        except (TypeError, ValueError):
            raise HTTPException(400, "new_amount must be a positive number")
    if new_date is None and new_amount is None:
        raise HTTPException(400, "at least one of new_date or new_amount must be provided")

    if new_date:
        # G503: never let an edit land close enough to a neighbouring occurrence to hide it.
        try:
            _cached = await cashflow_cache_col.find_one({"_id": uid})
            _rows = await _series_rows(uid, key, _cached)  # G510: stored rows, no response build on a hit
            _pat = next((p for p in (_cached or {}).get("recurring_spend", []) + (_cached or {}).get("recurring_income", []) if p.get("key") == key), None)
            _reason = edit_collision_reason(_rows, date_str, new_date, scope, float(_pat["avg_interval"]) if _pat and _pat.get("avg_interval") else None)
        except Exception:
            logger.exception("edit-upcoming collision check failed for %s", uid)
            _reason = None  # the read-time resolver never hides a row, so failing open cannot lose a payment
        if _reason:
            raise HTTPException(400, _reason)

    doc = {
        "uid": uid,
        "key": key,
        "date": date_str,
        "scope": scope,
        "new_date": new_date,
        "new_amount": new_amount,
        "created_at": datetime.now(),
    }
    await upcoming_overrides_col.update_one(
        {"uid": uid, "key": key, "date": date_str, "scope": scope},
        {"$set": doc},
        upsert=True,
    )
    # Overrides are applied at read time by _build_cashflow_response, so the
    # old rebuild here (result discarded) was redundant; G399 refreshes the
    # stored results instead.
    return _ok_after_override(await _refresh_after_override(uid), _affected)


@router.post("/cashflow/clear-override")
async def clear_override(body: dict, user: dict = Depends(current_user)):
    """Remove all overrides for a given occurrence key+date."""
    uid = user["email"]
    key = (body.get("key") or "").strip()
    date_str = (body.get("occurrence_id") or body.get("date") or "").strip()
    if not key:
        raise HTTPException(400, "key required")
    _affected = await affected_accounts.affected_for_series(uid, key, False)  # G514: stored results only, read before the version bump
    if not date_str:
        raise HTTPException(400, "date required")
    # G502: also clears overrides saved before stable ids, whose date was a display date near this one.
    dates = resolve_clear_dates(date_str)
    await upcoming_overrides_col.delete_many({"uid": uid, "key": key, "date": {"$in": dates}})
    return _ok_after_override(await _refresh_after_override(uid), _affected)


@router.post("/cashflow/skip-occurrence")
async def skip_occurrence(body: dict, user: dict = Depends(current_user)):
    """Mark a single upcoming bill occurrence as user-dismissed (per-occurrence skip).

    The skip can be undone with POST /cashflow/clear-override using the same key+date.
    """
    uid = user["email"]
    key = (body.get("key") or "").strip()
    date_str = (body.get("occurrence_id") or body.get("date") or "").strip()  # G502: the raw predicted date
    if not key:
        raise HTTPException(400, "key required")
    _affected = await affected_accounts.affected_for_series(uid, key, True)  # G514: stored results only, read before the version bump
    if not date_str:
        raise HTTPException(400, "date required")
    try:
        _date.fromisoformat(date_str)
    except ValueError:
        raise HTTPException(400, "invalid date format, use ISO 8601 (YYYY-MM-DD)")

    doc = {
        "uid": uid,
        "key": key,
        "date": date_str,
        "scope": "one",
        "skip": True,
        "created_at": datetime.now(),
    }
    await upcoming_overrides_col.update_one(
        {"uid": uid, "key": key, "scope": "one", "date": date_str},
        {"$set": doc},
        upsert=True,
    )
    # The discarded read-time rebuild that used to sit here was redundant:
    # overrides are applied when the response is built, and nothing reads
    # the `_override_rebuild` stamp. G399 refreshes the stored results.
    return _ok_after_override(await _refresh_after_override(uid), _affected)


@router.post("/cashflow/preview-rule")
async def preview_rule(body: dict, user: dict = Depends(current_user)):
    """Parse plain-English recurrence description via Haiku → return schedule + next 3 dates."""
    uid = user["email"]
    key = (body.get("key") or "").strip()
    text = (body.get("text") or "").strip()
    anchor_str = (body.get("anchor_date") or "").strip()
    if not key:
        raise HTTPException(400, "key required")
    if not text:
        raise HTTPException(400, "text required")
    if len(text) > 200:
        raise HTTPException(400, "text too long (max 200 chars)")
    try:
        anchor_date = _date.fromisoformat(anchor_str)
    except (ValueError, TypeError):
        anchor_date = timeutil.user_today()

    today_iso = timeutil.user_today().isoformat()
    prompt = (
        f"Today is {today_iso}. The recurring item is: \"{key}\". "
        f"The anchor date (last known occurrence) is: {anchor_date.isoformat()}.\n\n"
        "The user describes when a recurring payment happens, in plain English. "
        "Map it to EXACTLY one of these JSON schedules (weekday: 0=Monday … 6=Sunday):\n"
        "{\"type\":\"weekly\",\"weekday\":N} — e.g. \"every Sunday\"\n"
        "{\"type\":\"biweekly\",\"weekday\":N,\"anchor\":\"YYYY-MM-DD\"} — e.g. \"every other Friday\"; "
        "use the anchor date provided, adjusted to the nearest matching weekday\n"
        "{\"type\":\"day_of_month\",\"day\":N} — e.g. \"the 15th of each month\" (day 1-31)\n"
        "{\"type\":\"last_weekday\",\"weekday\":N} — e.g. \"last Friday of the month\"\n"
        "If the description can't be expressed as one of these, reply {\"error\":\"<short plain-English reason>\"}.\n"
        "Reply ONLY with the JSON object.\n\n"
        f"User description: \"{text}\""
    )

    _soft_error = {"ok": False, "error": "Couldn't understand that, try something like 'every Sunday' or 'last Friday of the month'"}
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await openrouter_chat(
                {"model": "anthropic/claude-haiku-4-5", "max_tokens": 300,
                 "messages": [{"role": "user", "content": prompt}]},
                user_id=uid, pipeline="cashflow_rule_preview", client=client,
            )
        if r.status_code != 200:
            return _soft_error
        content = r.json()["choices"][0]["message"]["content"].strip()
        m = re.search(r"\{.*\}", content, re.DOTALL)
        if not m:
            return _soft_error
        raw_sched = json.loads(m.group(0))
    except Exception:
        return _soft_error

    if raw_sched.get("error"):
        return {"ok": False, "error": raw_sched["error"]}

    schedule = _validate_schedule(raw_sched)
    if schedule is None:
        return _soft_error

    # Build label (never 500)
    try:
        label = _schedule_label_svc(schedule)
    except Exception:
        t = schedule["type"]
        wd_names = ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"]
        if t == "weekly":
            label = f"every {wd_names[schedule['weekday']]}"
        elif t == "biweekly":
            label = f"every other {wd_names[schedule['weekday']]}"
        elif t == "day_of_month":
            label = f"around the {schedule['day']} each month"
        elif t == "last_weekday":
            label = f"the last {wd_names[schedule['weekday']]} each month"
        else:
            label = "on a regular schedule"

    # Compute next 3 occurrences (today counts if it matches)
    from datetime import timedelta as _td2
    d = _next_occ_svc(schedule, timeutil.user_today() - timedelta(days=1))
    next_dates = [d]
    for _ in range(2):
        d = _next_occ_svc(schedule, d)
        next_dates.append(d)

    return {
        "ok": True,
        "schedule": schedule,
        "label": label,
        "next_dates": [d.isoformat() for d in next_dates],
    }


@router.post("/cashflow/apply-rule")
async def apply_rule(body: dict, user: dict = Depends(current_user)):
    """Persist a validated recurrence rule for an upcoming item."""
    uid = user["email"]
    key = (body.get("key") or "").strip()
    if not key:
        raise HTTPException(400, "key required")
    _affected = await affected_accounts.affected_for_series(uid, key, False)  # G514: stored results only, read before the version bump
    schedule = _validate_schedule(body.get("schedule") or {})
    if schedule is None:
        raise HTTPException(400, "invalid schedule")

    try:
        label = _schedule_label_svc(schedule)
    except Exception:
        label = "on a regular schedule"

    doc = {
        "uid": uid,
        "key": key,
        "schedule": schedule,
        "label": label,
        "created_at": datetime.now(),
    }
    await upcoming_rules_col.update_one(
        {"uid": uid, "key": key},
        {"$set": doc},
        upsert=True,
    )
    # Delete all overrides for this key — rule is the new source of truth
    await upcoming_overrides_col.delete_many({"uid": uid, "key": key})
    # Touch cache rebuild timestamp
    await cashflow_cache_col.update_one(
        {"_id": uid},
        {"$set": {"_override_rebuild": datetime.now()}},
    )
    receipt = _ok_after_override(await _refresh_after_override(uid), _affected)
    return {**receipt, "label": label}


@router.post("/cashflow/clear-rule")
async def clear_rule(body: dict, user: dict = Depends(current_user)):
    """Remove a user-defined recurrence rule for an upcoming item."""
    uid = user["email"]
    key = (body.get("key") or "").strip()
    if not key:
        raise HTTPException(400, "key required")
    _affected = await affected_accounts.affected_for_series(uid, key, False)  # G514: stored results only, read before the version bump
    await upcoming_rules_col.delete_many({"uid": uid, "key": key})
    await cashflow_cache_col.update_one(
        {"_id": uid},
        {"$set": {"_override_rebuild": datetime.now()}},
    )
    return _ok_after_override(await _refresh_after_override(uid), _affected)


async def _build_cashflow_response(cached: dict, uid: str | None = None, prefs: dict | None = None) -> dict:
    """G510: the build itself is `_build_cashflow_response_impl`. When the
    override warm loop is running for this uid it leaves a sink in a context
    variable, and the build deposits its per-series rows there under a version
    pinned before it started, so the loop refills the collision-check store
    from the build the warm already did instead of building a second time."""
    sink = _series_sink.get()
    if sink is None or not uid or sink.get("uid") != uid:
        return await _build_cashflow_response_impl(cached, uid=uid, prefs=prefs)
    v = await response_cache.snapshot(uid)
    resp = await _build_cashflow_response_impl(cached, uid=uid, prefs=prefs)
    try:
        sink["rows"] = (v, await _series_payload(resp, cached, uid))
    except Exception:
        logger.exception("series sink capture failed for %s", uid)
    return resp


async def _build_cashflow_response_impl(cached: dict, uid: str | None = None, prefs: dict | None = None) -> dict:
    """Reconstruct the time-sensitive cashflow response from stored patterns.

    Pass `prefs` (the user's preferences doc) when the caller has already
    fetched it, to avoid a duplicate find_one per request."""
    # Naive Europe/London wall-clock "now" (G161): today_d/window_end below
    # are user-facing calendar arithmetic (bill due dates, days_away) and
    # must use the user's London day regardless of host TZ. The generous
    # `_obs_since` lookback further down reuses this same value as a Mongo
    # query bound against naive-UTC-stored transaction dates; the window is
    # wide enough (weeks) that the sub-hour London/UTC offset is immaterial.
    today = timeutil.user_now().replace(tzinfo=None)
    today_d = today.date()
    # 35 days covers any monthly pay period; the frontend clips to period end.
    # Weekly-ish bills repeat within the window instead of showing once.
    window_end = today + timedelta(days=35)

    spend_patterns  = cached.get("recurring_spend", [])
    income_patterns = cached.get("recurring_income", [])

    # Every `upcoming_bills` entry carries a `kind` (discretionary /
    # commitment / movement), resolved through the shared kind map — never a
    # hardcoded set — so consumers can tell "council tax" (commitment) apart
    # from "transfer to my own savings" (movement): both consume balance and
    # both belong in the projection, but only one is a genuine risk. No uid
    # (one caller, notifications.py, doesn't have one) falls back to the
    # built-in kinds only — no custom-category overrides, but never crashes.
    kind_map = await get_category_kinds(uid) if uid else CategoryKinds(dict(BUILTIN_CATEGORY_KINDS))

    # --- observation index for bill matching ---
    observed: dict = {}
    card_keys_by_base: dict[str, set] = {}
    if uid:
        _obs_since = today - timedelta(days=PENDING_GIVE_UP_DAYS + OBSERVATION_LOOKBACK_DAYS + 1)
        async def _load_recent_observations(_col):
            rows = []
            try:
                async for _t in _col.find(
                    {"user_id": uid, "date": {"$gte": _obs_since}, "transaction_type": "debit"},
                    {"merchant_name": 1, "description": 1, "amount": 1, "date": 1,
                     "category": 1, "custom_category": 1, "account_id": 1,
                     "own_transfer_match": 1}  # G403: the wrapper keys a linked repayment per card
                ):
                    rows.append(_t)
            except Exception:
                return []
            return rows

        # These collections are independent and both have a user/date index.
        # Reading them concurrently keeps a warm cashflow response from paying
        # the sum of two database round trips before Planning can render.
        _obs_batches = await asyncio.gather(*(
            _load_recent_observations(_col)
            for _col in [transactions_col, yapily_transactions_col]
        ))
        _obs_pipeline_results = [row for batch in _obs_batches for row in batch]
        for _t in _obs_pipeline_results:
            # No category filter here (Transfer included): the projected
            # bill list itself can now contain Transfer-category outflows
            # (see the debits filter in `_compute_cashflow_patterns`), so
            # excluding Transfer from the observation index would leave
            # those bills permanently "pending" — never matched to the real
            # posting that already closed them.
            _key = series_key(_t)
            if not _key:
                continue
            if _key != _base_series_key(_t):
                # G403: remember which per-card keys a base key resolves to, so
                # an (unstampable) pending row can be matched to the same bill.
                card_keys_by_base.setdefault(_base_series_key(_t), set()).add(_key)
            _raw_d = _t.get("date")
            _d_obj = _raw_d.date() if hasattr(_raw_d, "date") else _raw_d
            observed.setdefault(_key, []).append({
                "date": _d_obj,
                "amount": abs(float(_t.get("amount", 0))),
                "account_id": str(_t.get("account_id") or ""),
                "category": _t.get("custom_category") or _t.get("category"),
                "text": f"{_t.get('merchant_name') or ''} {_t.get('description') or ''}",
                "used": False,
            })

    # --- pending observation index: bank-side PENDING debits (see
    # app/services/pending_transactions.py) -- same shape as `observed`
    # above, sourced from the sibling pending collection instead of
    # `transactions_col`. `_match_observed` (settled) is always checked
    # FIRST at every call site below; this index is only ever consulted as
    # a fallback, so a settled debit always takes priority over a pending
    # one for the same occurrence and nothing double-counts. The age filter
    # is the query-time half of the sweep backstop the module docstring
    # describes (the sync-time half runs inside `replace_pending_for_account`).
    pending_observed: dict = {}
    if uid:
        _pending_cutoff = datetime.utcnow() - timedelta(days=PENDING_TXN_MAX_AGE_DAYS)
        try:
            async for _pt in pending_transactions_col.find(
                {"user_id": uid, "first_seen": {"$gte": _pending_cutoff}},
                {"merchant_name": 1, "description": 1, "amount": 1, "date": 1, "account_id": 1},
            ):
                _pkey = series_key(_pt)
                if not _pkey:
                    continue
                _praw_d = _pt.get("date")
                _pd_obj = _praw_d.date() if hasattr(_praw_d, "date") else _praw_d
                _entry = {
                    "date": _pd_obj,
                    "amount": abs(float(_pt.get("amount", 0))),
                    "account_id": str(_pt.get("account_id") or ""),
                    "used": False,
                }
                pending_observed.setdefault(_pkey, []).append(_entry)
                # G403: a pending row is never stamped, so it carries the base
                # key; also register it under each per-card key that base key
                # resolves to (same dict, so one use consumes both).
                for _card_key in card_keys_by_base.get(_pkey, ()):
                    pending_observed.setdefault(_card_key, []).append(_entry)
        except Exception:
            pass

    # G362: income credits that already landed, so an income occurrence whose
    # money is already in the live balance is closed (display-only
    # `observed_income`) instead of being credited a second time by every walk.
    # Matched on amount band and account, never series key (G157: a payroll
    # reference change forks the key), mirroring `_income_credit_landed`.
    income_observed: list[dict] = []

    async def _load_income_observed() -> None:
        _inc_since = today - timedelta(days=OBSERVATION_LOOKBACK_DAYS + 1)

        async def _load_recent_income_credits(_col):
            rows = []
            try:
                async for _t in _col.find(
                    {"user_id": uid, "date": {"$gte": _inc_since}, "transaction_type": "credit"},
                    {"amount": 1, "date": 1, "category": 1, "custom_category": 1, "account_id": 1},
                ):
                    rows.append(_t)
            except Exception:
                return []
            return rows

        _inc_batches = await asyncio.gather(*(
            _load_recent_income_credits(_col)
            for _col in [transactions_col, yapily_transactions_col]
        ))
        for _batch in _inc_batches:
            for _t in _batch:
                if (_t.get("custom_category") or _t.get("category") or "Other") != "Income":
                    continue
                _raw_d = _t.get("date")
                _d_obj = _raw_d.date() if hasattr(_raw_d, "date") else _raw_d
                income_observed.append({
                    "date": _d_obj,
                    "amount": abs(float(_t.get("amount", 0))),
                    "account_id": str(_t.get("account_id") or ""),
                    "used": False,
                })
        income_observed.sort(key=lambda c: c["date"])

    # Load overrides for this user (empty list if no uid provided)
    overrides: list[dict] = []
    if uid:
        overrides = await upcoming_overrides_col.find({"uid": uid}).to_list(None)

    # Load confirmed income schedules so _occurrences can step correctly.
    # Same construction as `_compute_cashflow_patterns`'s `_confirmed_income_map`
    # -- reuse the one guarded builder rather than a second unguarded copy
    # (2026-09-24 review: this site had the same unguarded `s["key"]` bug).
    confirmed_income: dict[str, dict] = {}
    _steady_pay_cfg: dict | None = None
    _steady_confirmed_keys: set = set()
    if uid:
        _prefs_doc = prefs if prefs is not None else (await preferences_col.find_one({"user_id": uid}) or {})
        confirmed_income = _build_confirmed_income_map(_prefs_doc.get("income_streams"))
        _steady_pay_cfg = _prefs_doc.get("pay_period_config") or {"type": "calendar_month"}
        _steady_confirmed_keys = {
            s_.get("key") for s_ in (_prefs_doc.get("income_streams") or [])
            if isinstance(s_, dict) and s_.get("status") == "confirmed"
        }

    # Load user-defined AI recurrence rules (highest priority)
    rules: dict[str, dict] = IssuerFallbackDict()
    if uid:
        for rdoc in await upcoming_rules_col.find({"uid": uid}).to_list(None):
            rules[rdoc["key"]] = rdoc

    def _parse_date(s: str) -> datetime:
        return datetime.fromisoformat(s)

    def _match_observed(key, account_id, expected_amount, expected_d):
        tol = max(2.0, abs(expected_amount) * 0.15)
        lo = expected_d - timedelta(days=OBSERVATION_LOOKBACK_DAYS)
        for tx in observed.get(key, []):
            if tx["used"]:
                continue
            if not (lo <= tx["date"] <= today_d):
                continue
            if account_id and tx["account_id"] and tx["account_id"] != str(account_id):
                continue
            if abs(tx["amount"] - abs(expected_amount)) > tol:
                continue
            tx["used"] = True   # one debit closes at most one occurrence
            return True
        return False

    _spend_pattern_keys = {p.get("key") for p in spend_patterns}
    _ORPHAN_STOP_WORDS = frozenset({
        "the", "and", "for", "pay", "payment", "payments", "ltd", "limited", "plc", "direct", "debit", "dd", "sto",
        "standing", "order", "transfer", "from", "ref", "reference", "bill", "bills", "card", "bank", "uk", "gbp",
    })

    def _significant_words(text) -> set:
        return {w for w in re.findall(r"[a-z]{3,}", str(text or "").lower()) if w not in _ORPHAN_STOP_WORDS}

    def _match_orphan_observed(key, account_id, expected_amount, expected_d, category, series_name=None):
        """G428: a payment that is already past its predicted date and has
        already posted must not be walked a second time. `_match_observed`
        closes it by series key; when the bank's wording changed (a new
        reference on the same standing order) the key differs and the
        occurrence would sit "overdue" and be debited again from a balance
        that no longer holds the money. Fallback, deliberately narrow: the
        occurrence is already past, the debit is on the SAME account, in the
        SAME category, within 2 percent of the amount, dated in the lookback
        window, belongs to no recurring series of its own (so it is not another
        bill's payment), and is the ONLY such debit (ambiguity leaves the
        ordinary overdue ask to the user). Same one-debit-closes-one-occurrence
        rule as `_match_observed`."""
        if not account_id or not category or expected_d >= today_d:
            return False
        # The orphan debit's narrative must share a significant word (three or
        # more letters, not a stop word) with the series name, so a different
        # payee of the same size on the same day never closes it.
        series_words = _significant_words(series_name or key)
        if not series_words:
            return False
        want = abs(expected_amount)
        tol = max(1.0, want * 0.02)
        lo = expected_d - timedelta(days=OBSERVATION_LOOKBACK_DAYS)
        found = []
        for k, txs in observed.items():
            if k == key or k in _spend_pattern_keys:
                continue
            for tx in txs:
                if tx["used"] or not (lo <= tx["date"] <= today_d):
                    continue
                if tx["account_id"] != str(account_id) or tx.get("category") != category:
                    continue
                if not (series_words & _significant_words(tx.get("text"))):
                    continue
                if abs(tx["amount"] - want) > tol:
                    continue
                found.append(tx)
        if len(found) != 1:
            return False
        found[0]["used"] = True
        return True

    def _match_pending_observed(key, account_id, expected_amount, expected_d):
        """Same tolerances/contention rule as `_match_observed`, sourced from
        `pending_observed` instead. Only ever consulted after `_match_observed`
        returns False at every call site -- a settled debit always wins."""
        tol = max(2.0, abs(expected_amount) * 0.15)
        lo = expected_d - timedelta(days=OBSERVATION_LOOKBACK_DAYS)
        for tx in pending_observed.get(key, []):
            if tx["used"]:
                continue
            if not (lo <= tx["date"] <= today_d):
                continue
            if account_id and tx["account_id"] and tx["account_id"] != str(account_id):
                continue
            if abs(tx["amount"] - abs(expected_amount)) > tol:
                continue
            tx["used"] = True   # one pending debit closes at most one occurrence
            return True
        return False

    def _match_income_landed(account_id, expected_amount, expected_d):
        """G362: has a credit already landed for this income occurrence? Same
        tolerance and one-credit-closes-one-occurrence rule as
        `_match_observed`, matched on amount and account, not series key."""
        tol = max(2.0, abs(expected_amount) * 0.15)
        lo = expected_d - timedelta(days=OBSERVATION_LOOKBACK_DAYS)
        for c in income_observed:
            if c["used"]:
                continue
            if not (lo <= c["date"] <= today_d):
                continue
            if account_id and c["account_id"] and c["account_id"] != str(account_id):
                continue
            if abs(c["amount"] - abs(expected_amount)) > tol:
                continue
            c["used"] = True
            return True
        return False

    def _retire_superseded(out: list[datetime]) -> list[datetime]:
        """G509: a missed (past-due) occurrence is retired once the next one is due, so a
        carried-forward row never sits beside its own successor."""
        return [
            o for i, o in enumerate(out)
            if not (o.date() < today_d and i + 1 < len(out) and out[i + 1].date() <= today_d)
        ]

    def _occurrences(r: dict, include_past_due: bool = False) -> list[datetime]:
        interval = float(r.get("avg_interval") or 30)
        key = r.get("key", "")
        # G157: `confirmed_income` is still keyed on the OLD raw
        # `series_key`-shaped text stored in preferences; an income
        # pattern's own key is now a payer_key. Prefer the `confirmed_alias`
        # already stamped by `_confirmed_income_fallback` (cheap, no
        # re-tokenising), falling back to `_resolve_confirmed_alias` for a
        # pattern this function sees that step never touched (e.g. a bill,
        # or an income pattern from a cache doc predating this stamp).
        confirmed_sched = None
        if confirmed_income:
            _alias_key = r.get("confirmed_alias") or key
            _resolved = _resolve_confirmed_alias(confirmed_income, _alias_key)
            if _resolved:
                confirmed_sched = _resolved[1].get("schedule")

        # User rule takes TOP precedence — generate directly from the rule schedule
        if rule := rules.get(key):
            sched = rule["schedule"]
            d_date = _next_occ_svc(sched, (today_d - timedelta(days=PENDING_GIVE_UP_DAYS + 1)) if include_past_due else (today.date() - timedelta(days=1)))
            out: list[datetime] = []
            while d_date <= window_end.date() and len(out) < 12:
                out.append(datetime(d_date.year, d_date.month, d_date.day))
                d_date = _next_occ_svc(sched, d_date)
            return _retire_superseded(out)

        d = _parse_date(r["next_date"])
        out = []
        for _ in range(12):  # guard: at most 12 projections per pattern
            if d.date() > window_end.date():
                break
            if d.date() >= (today_d - timedelta(days=PENDING_GIVE_UP_DAYS) if include_past_due else today_d):
                out.append(d)
            # Step to next occurrence
            if confirmed_sched:
                next_d = _next_occ_svc(confirmed_sched, d.date())
                d = datetime(next_d.year, next_d.month, next_d.day)
            elif 28 <= interval <= 33:
                # Monthly bills step using the SAME anchor descriptor
                # `_detect_recurring` derived (day-of-month / EOM / nth-
                # weekday — see `_monthly_anchor`), not a fresh
                # day-carried-forward guess. Without this, a second
                # occurrence of a weekday-anchored bill inside the same
                # 35-day window (possible when `next_date` falls early
                # enough) would silently reuse the day-of-month clamp logic
                # and land on the wrong date. `_NO_MONTHLY_ANCHOR` (key
                # entirely absent, not merely `None`=EOM) means a cached
                # doc predates this field — fall back to the pre-existing
                # day-carry-forward behaviour rather than misread absence
                # as "confirmed EOM".
                _anchor = r.get("monthly_anchor", _NO_MONTHLY_ANCHOR)
                year  = d.year + (1 if d.month == 12 else 0)
                month = 1 if d.month == 12 else d.month + 1
                if _anchor is _NO_MONTHLY_ANCHOR:
                    day = min(d.day, monthrange(year, month)[1])
                    d = d.replace(year=year, month=month, day=day)
                else:
                    nd = _advance_month_to_anchor(d.date(), _anchor)
                    d = datetime(nd.year, nd.month, nd.day)
            else:
                d = d + timedelta(days=max(2, round(interval)))
        return _retire_superseded(out)

    def _resolved_occurrences(r: dict, occs: list[datetime]) -> list[dict]:
        """G502: the series' occurrences after saved overrides, each carrying its raw predicted
        date as `raw` (the stable occurrence id). See services/occurrence_overrides.py."""
        raws = [o.date() for o in occs]
        interval = float(r.get("avg_interval") or 30)
        if rules.get(r["key"]) and len(raws) >= 2:
            interval = float((raws[1] - raws[0]).days or interval)
        return resolve_series_occurrences(raws, r["avg_amount"], interval, overrides, saved_key_applies, r["key"])

    raw_bills = []
    _bill_occ_dates: list = []  # (date_obj, amount) tuples for weekly projection
    # Mirrored inbound events for own-transfer bills with a learned
    # destination (see `_learn_transfer_destinations`). A balance-walk
    # input only, built alongside `raw_bills` so every mirror inherits
    # exactly the gates its source occurrence passed. Never merged into
    # `upcoming_income`/balances/totals below; see the doctrine comment on
    # the returned `internal_inflows` key.
    # G436: an own-transfer occurrence dated today or earlier whose credit has ALREADY landed on its
    # destination is in that account's balance, so its mirrored inbound credit is closed (never
    # walked a second time). The debit leg is closed by `_match_observed` above exactly as for any
    # bill. Matched on destination account and amount band, one credit closes one occurrence,
    # non-Income credits only (salary is G362's, matched separately).
    transfer_credits_observed: list[dict] | None = None

    async def _transfer_credit_landed(dest_account_id, amount, expected_d) -> bool:
        nonlocal transfer_credits_observed
        if not uid or not dest_account_id:
            return False
        if transfer_credits_observed is None:
            transfer_credits_observed = []
            _since = today - timedelta(days=OBSERVATION_LOOKBACK_DAYS + 1)
            for _col in [transactions_col, yapily_transactions_col]:
                try:
                    async for _t in _col.find(
                        {"user_id": uid, "date": {"$gte": _since}, "transaction_type": "credit"},
                        {"amount": 1, "date": 1, "category": 1, "custom_category": 1, "account_id": 1},
                    ):
                        if (_t.get("custom_category") or _t.get("category") or "Other") == "Income":
                            continue
                        _raw_d = _t.get("date")
                        transfer_credits_observed.append({
                            "date": _raw_d.date() if hasattr(_raw_d, "date") else _raw_d,
                            "amount": abs(float(_t.get("amount", 0))),
                            "account_id": str(_t.get("account_id") or ""),
                            "used": False,
                        })
                except Exception:
                    continue
            transfer_credits_observed.sort(key=lambda c: c["date"])
        tol = max(2.0, abs(amount) * 0.15)
        lo = expected_d - timedelta(days=OBSERVATION_LOOKBACK_DAYS)
        for c in transfer_credits_observed:
            if c["used"] or not (lo <= c["date"] <= today_d):
                continue
            if c["account_id"] != str(dest_account_id) or abs(c["amount"] - abs(amount)) > tol:
                continue
            c["used"] = True
            return True
        return False

    raw_internal_inflows: list = []
    # Occurrences matched to a bank-side PENDING debit (`_match_pending_observed`
    # above) -- the account balance already reflects them, so unlike every
    # other entry in `raw_bills` they must NEVER enter a walk-facing list.
    # Kept wholly separate so at_risk_count, companion.py, spend_impact.py,
    # the payday plan, and the frontend Planning walk all inherit the
    # exclusion for free (none of them read this key) without needing to
    # know pending transactions exist at all -- the "do NOT patch sims
    # individually" requirement this satisfies. Surfaced only for DISPLAY
    # via the response's `observed_pending_bills` key.
    raw_observed_pending_bills: list = []
    for r in spend_patterns:
        if r.get("suppressed"):
            # Card-repayment series whose linked card is currently in credit
            # (see `_card_repayment_projection`, step 2): no payment is
            # coming, so no bill is emitted for it at all rather than a
            # misleading £0 entry.
            continue
        entries = []
        for _ro in _resolved_occurrences(r, _occurrences(r, include_past_due=True)):
            # G502: dismissed occurrences are already gone; `raw` is the stable occurrence id.
            occ_date_str, final_date, final_amount, edited = _ro["raw"], _ro["final"], _ro["amount"], _ro["edited"]
            D = _date.fromisoformat(final_date)
            if D > window_end.date():
                continue
            if uid and _match_observed(r["key"], r.get("account_id"), final_amount, D):
                continue          # CLOSED by an observed debit (early payments included)
            # Never for a card repayment: its amount moves and its payments are matched by the card link (G403/G413).
            _is_card_series = bool(r.get("is_credit_card") or r.get("card_dest_account_name") or r.get("card_dest_account_id"))
            if uid and not _is_card_series and _match_orphan_observed(r["key"], r.get("account_id"), final_amount, D, r.get("category"), r.get("key")):
                continue          # G428: already posted under reworded text
            # Bank-side PENDING debit (see app/services/pending_transactions.py):
            # the account balance already reflects this occurrence even
            # though our settled feed hasn't caught up yet. Checked only
            # as a fallback -- `_match_observed` above always wins when
            # both would match, so a settled debit is never shadowed by a
            # stale pending row. Bypasses the give-up horizon below (a
            # pending row is, for every practical purpose, already
            # resolved) so it can never lapse while still genuinely
            # pending; if the pending row later vanishes without settling,
            # this simply evaluates to False again next call and the
            # occurrence falls straight back into the ordinary give-up
            # check -- no persisted state, no double-firing.
            observed_pending = bool(uid) and _match_pending_observed(r["key"], r.get("account_id"), final_amount, D)
            if not observed_pending and D < today_d and (today_d - D).days >= PENDING_GIVE_UP_DAYS:
                continue          # give-up horizon: skipped this cycle
            pending = (D <= today_d) and not observed_pending  # due date arrived/passed, nothing (settled or pending) observed yet
            display_d = _next_working_day(max(D, today_d)) if pending else _next_working_day(D)
            if display_d > window_end.date():
                continue
            _occ_kind = kind_of(kind_map, r.get("category"))
            _bill_label = r.get("display_name") or repayment_display_name(
                r["key"], r.get("card_dest_account_name") and display_account_name(r.get("card_dest_account_name")))
            entries.append({
                "name":            r["key"],
                # Only present for a per-card repayment key (G403), so every other bill keeps its shape.
                **({"display_name": _bill_label} if _bill_label else {}),
                "amount":          final_amount,
                "expected_date":   display_d.isoformat(),
                "days_away":       (display_d - today_d).days,
                "account_id":      r.get("account_id"),
                "account_name":    display_account_name(r.get("account_name")) if r.get("account_name") else r.get("account_name"),
                "account_bank":    _bank_label(r.get("account_bank")),
                "account_balance": r.get("account_balance"),
                "is_credit_card":  r.get("is_credit_card", False),
                "category":        r.get("category"),
                "kind":            _occ_kind,
                # Present (non-None) exactly when `_card_repayment_projection`
                # (steps 2+3) replaced or reduced this amount away from the
                # plain trailing mean -- see `_serialise_pattern`. Frontend
                # renders these amounts with a leading "~".
                "amount_basis":    r.get("amount_basis"),
                "edited":          edited,
                "rule_label":      rules.get(r["key"], {}).get("label"),
                "pending":         pending,
                "observed_pending": observed_pending,
                "days_past_due":   (today_d - D).days if pending else 0,
                "original_date":   final_date if display_d.isoformat() != final_date else None,
                # G502: the raw predicted date, stable across edits; edit, dismiss and clear send this.
                "occurrence_id":   occ_date_str,
                # Stamped so the frontend's POOLED "£X left" runway (the
                # Planning list) can skip BOTH legs of a traced internal
                # transfer between two of the user's own spendable accounts:
                # for that pooled total the transfer is a no-op, but the
                # existing per-account walks (at_risk_count, companion.py,
                # spend_impact.py) still need the debit + the mirrored
                # `internal_inflows` credit exactly as before, so this only
                # ever ADDS a hint to the bill row, never removes the debit
                # itself. Only ever non-None for a MOVEMENT-kind occurrence
                # whose source pattern cleared `_learn_transfer_destinations`'s
                # evidence gate (same values `_serialise_pattern` already put
                # on the cached pattern); every other bill, and the planned
                # one-off branch below (never carries a learned destination),
                # leaves both fields None.
                "dest_account_id":        r.get("dest_account_id") if _occ_kind == MOVEMENT else None,
                "dest_account_spendable": r.get("dest_account_spendable") if _occ_kind == MOVEMENT else None,
                # Display name/bank for the two `_serialise_pattern` destination
                # pairs (self-transfer and card-repayment, kept deliberately
                # separate -- see the doctrine on `card_dest_account_id` above)
                # so a caller can name WHERE a movement is going without ever
                # touching `account_map`/Mongo itself (penny_chips.py's
                # home_payday_due chip is the first consumer). Same MOVEMENT
                # gate as the pair above -- these are user-chosen account
                # labels, not bank settlement narratives, so unlike `name`
                # they are safe to show verbatim.
                "dest_account_name":      r.get("dest_account_name") if _occ_kind == MOVEMENT else None,
                "dest_account_bank":      _bank_label(r.get("dest_account_bank")) if _occ_kind == MOVEMENT else None,
                "card_dest_account_name": r.get("card_dest_account_name") if _occ_kind == MOVEMENT else None,
                "card_dest_account_bank": _bank_label(r.get("card_dest_account_bank")) if _occ_kind == MOVEMENT else None,
                "card_dest_account_id":   r.get("card_dest_account_id") if _occ_kind == MOVEMENT else None,
                # G266: a card repayment is a payment at risk for coverage
                # (fees and interest if missed) while staying MOVEMENT-kind
                # so Spend totals and the pooled Safe to Spend walk never
                # count it as spending. Mirrors the rule in
                # categories.is_card_repayment, applied here for the walks.
                "is_card_repayment": _occ_kind == MOVEMENT and is_card_repayment(
                    r.get("category"),
                    source_is_credit_card=bool(r.get("is_credit_card", False)),
                    dest_account_id=r.get("dest_account_id"),
                    card_dest_account_id=r.get("card_dest_account_id"),
                ),
            })
        # collision guard: a rolled pending occurrence must never duplicate/overtake the next cycle
        kept = []
        for i, e in enumerate(entries):
            nxt = entries[i + 1] if i + 1 < len(entries) else None
            if e["pending"] and nxt is not None and e["expected_date"] >= nxt["expected_date"]:
                continue
            kept.append(e)
        # Split AFTER the collision guard (which must see the full picture,
        # same as before) -- an observed-pending occurrence never joins the
        # walk-facing `raw_bills` list (see `raw_observed_pending_bills`
        # above), only the display-only one, and is excluded from the
        # weekly-projection/mirrored-inflow bookkeeping below exactly the
        # same way a CLOSED (settled-match) occurrence already is (it never
        # reaches `entries` at all).
        walk_kept = [e for e in kept if not e["observed_pending"]]
        raw_observed_pending_bills.extend(e for e in kept if e["observed_pending"])
        raw_bills.extend(walk_kept)
        for e in walk_kept:
            if not e.get("planned"):
                _bill_occ_dates.append((_date.fromisoformat(e["expected_date"]), e["amount"]))
            # Mirror this occurrence into an inbound event on its learned
            # destination account. Every gate the outbound occurrence itself
            # just passed (per-occurrence overrides, `_match_observed`
            # closure, the give-up horizon, the working-day roll, the
            # collision guard above) is inherited for free, because this
            # only ever looks at what actually survived into `kept`. If the
            # outbound occurrence gets dropped, its mirror is never built at
            # all. `dest_account_id` is only ever populated for a MOVEMENT-
            # kind series (see `_learn_transfer_destinations`), so the kind
            # check here is belt-and-braces against a future caller
            # attaching a destination to something else. Planned one-off
            # expenses (merged in below from `planned_docs`) never carry a
            # learned destination and so are never mirrored.
            if (r.get("dest_account_id") and e["kind"] == MOVEMENT
                    and r["dest_account_id"] != e.get("account_id")):
                if (e["pending"] or e["days_away"] <= 0) and await _transfer_credit_landed(
                        r["dest_account_id"], e["amount"], _date.fromisoformat(e["expected_date"])):
                    continue  # G436: its credit is already in the destination's balance
                raw_internal_inflows.append({
                    "name":                e["name"],
                    "amount":              e["amount"],
                    "expected_date":       e["expected_date"],
                    "days_away":           e["days_away"],
                    "account_id":          r["dest_account_id"],
                    "account_name":        display_account_name(r.get("dest_account_name")) if r.get("dest_account_name") else r.get("dest_account_name"),
                    "account_bank":        _bank_label(r.get("dest_account_bank")),
                    "source_account_id":   e["account_id"],
                    "source_account_name": display_account_name(e["account_name"]) if e["account_name"] else e["account_name"],
                    # True only when the destination is inside the
                    # SPENDABLE pool (`_split_balances`'s own rule, via
                    # `_account_pool_kind` -- see `_learn_transfer_destinations`).
                    # A savings destination is still mirrored here (the
                    # per-account walks below genuinely need it), but a
                    # POOLED consumer must use this flag to skip crediting
                    # an inflow against a pool that structurally never
                    # contained the destination account -- e.g. a standing
                    # order into a savings pot must not be netted against
                    # spendable_balance, only against the savings figure.
                    "destination_spendable": bool(r.get("dest_account_spendable")),
                })
    # ── Merge planned one-off expenses ─────────────────────────────────────────
    if uid:
        from bson import ObjectId as _ObjId

        def _try_oid_inner(v: str):
            try:
                return _ObjId(v)
            except Exception:
                return v

        planned_docs = await planned_expenses_col.find(
            {"user_id": uid, "status": "planned"}
        ).to_list(None)
        for pdoc in planned_docs:
            pdate = pdoc["date"]
            if isinstance(pdate, datetime):
                pdate_d = pdate.date()
            else:
                pdate_d = pdate
            if pdate_d > window_end.date():
                continue
            if pdate_d < today_d and (today_d - pdate_d).days > PENDING_GIVE_UP_DAYS:
                continue          # past the expiry horizon; planned.py owns the flip to "missed" — planned expenses keep their own 7-day semantic (they already surface "missed" explicitly); recurring bills now use 10 with an ask at 5
            pending = pdate_d <= today_d      # due date arrived/passed, nothing observed
            display_d = _next_working_day(max(pdate_d, today_d)) if pending else _next_working_day(pdate_d)
            if display_d > window_end.date():
                continue
            days_away = (display_d - today_d).days
            acc_name = None
            acc_bank = None
            acc_balance = None
            acc_is_credit_card = False
            acc_id = pdoc.get("account_id")
            if acc_id:
                _acct_doc = None
                for _col in (accounts_col, yapily_accounts_col):
                    # account_type/account_subtype: forward-compat projection,
                    # see acct_proj_map comment above — no current writer sets them.
                    _acct_doc = await _col.find_one(
                        {"_id": _try_oid_inner(acc_id)},
                        {"name": 1, "provider": 1, "balance": 1,
                         "type": 1, "subtype": 1, "account_type": 1, "account_subtype": 1},
                    )
                    if _acct_doc:
                        break
                if _acct_doc:
                    acc_name = _acct_doc.get("name")
                    acc_bank = _bank_label(_acct_doc.get("provider"))
                    acc_balance = float(_acct_doc["balance"]) if _acct_doc.get("balance") is not None else None
                    acc_is_credit_card = is_credit_card_account(_acct_doc)
            raw_bills.append({
                "name":            pdoc["name"],
                "amount":          float(pdoc["amount"]),
                "expected_date":   display_d.isoformat(),
                "days_away":       days_away,
                "account_id":      acc_id,
                "account_name":    display_account_name(acc_name) if acc_name else acc_name,
                "account_bank":    acc_bank,
                "account_balance": acc_balance,
                "is_credit_card":  acc_is_credit_card,
                "category":        "Planned",
                "kind":            kind_of(kind_map, "Planned"),
                "edited":          False,
                "rule_label":      None,
                "planned":         True,
                "planned_id":      str(pdoc["_id"]),
                # G508: which card this one-off pays, when known (rules 3 over 4).
                "card_dest_account_id": str(pdoc["card_dest_account_id"]) if pdoc.get("card_dest_account_id") else None,
                "pending":         pending,
                "days_past_due":   (today_d - pdate_d).days if pending else 0,
                "original_date":   pdate_d.isoformat() if display_d != pdate_d else None,
            })

    # ── Merge BNPL projected instalments ────────────────────────────────────
    # Turned directly into bill entries here (mirroring the planned-expense
    # merge above) rather than through `_occurrences`: each cached entry is
    # already a single fixed future date computed once in
    # `_compute_cashflow_patterns` (see `build_bnpl_projections`), not a
    # cadence to keep re-deriving occurrences from. `bnpl_commitments` is
    # recomputed from the latest observed instalments on every sync (see
    # `compute_and_cache_cashflow`'s docstring), so once a real instalment
    # posts, the next computed cache simply stops projecting it — a plan
    # reconstructed with 3 observed instalments yields no projection at all.
    # That recomputation IS this plan's closure mechanism; it is
    # deliberately not routed through `_match_observed` below (that index is
    # keyed by `series_key`, which is exactly the field a BNPL descriptor
    # defeats — see app/services/bnpl.py's module docstring).
    for bp in cached.get("bnpl_commitments", []):
        D = _date.fromisoformat(bp["date"])
        if D > window_end.date():
            continue
        if D < today_d and (today_d - D).days >= PENDING_GIVE_UP_DAYS:
            continue          # give-up horizon: same grace every other bill gets
        pending = D <= today_d
        display_d = _next_working_day(max(D, today_d)) if pending else _next_working_day(D)
        if display_d > window_end.date():
            continue
        provider, n, of = bp["provider"], bp["instalment"], bp["of"]
        raw_bills.append({
            "name":            f"{provider} instalment {n} of {of}",
            "amount":          bp["amount"],
            "expected_date":   display_d.isoformat(),
            "days_away":       (display_d - today_d).days,
            "account_id":      bp.get("account_id"),
            "account_name":    display_account_name(bp.get("account_name")) if bp.get("account_name") else bp.get("account_name"),
            "account_bank":    _bank_label(bp.get("account_bank")),
            "account_balance": bp.get("account_balance"),
            "is_credit_card":  bp.get("is_credit_card", False),
            "category":        "BNPL",
            "kind":            COMMITMENT,
            # Reuses the existing "~"-render contract (see `_serialise_bnpl`'s
            # comment) for the FINAL projected instalment of a plan
            # reconstructed from fewer than 3 observed instalments — a
            # refund can cancel it silently, so it must never read as a
            # promised charge.
            "amount_basis":    "balance_estimate" if bp.get("hedged") else None,
            "edited":          False,
            "rule_label":      None,
            "pending":         pending,
            "days_past_due":   (today_d - D).days if pending else 0,
            "original_date":   bp["date"] if display_d.isoformat() != bp["date"] else None,
            "dest_account_id":        None,
            "dest_account_spendable": None,
            "bnpl": {
                "provider":    provider,
                "instalment":  n,
                "of":          of,
                "plan_anchor": bp["plan_anchor"],
            },
        })

    # G508: name each learned card repayment and planned one-off after the one
    # card it pays, when the name fits exactly one. The statement and plan
    # replacement below, and the one-off over learned rule, all work by card.
    if uid and any(b.get("planned") or b.get("kind") == MOVEMENT or b.get("category") in ("Transfer", "Debt") for b in raw_bills):
        try:
            from app.services import card_attribution
            _attr_cards = [a for a in await accounts_col.find({"user_id": uid}).to_list(None) if is_credit_card_account(a)]
            if _attr_cards:
                raw_bills = card_attribution.attribute_card_bills(raw_bills, _attr_cards)
        except Exception:
            logger.exception("card attribution failed for %s", mask_email(uid))

    # G412: optional dated card instructions enter at this single choke
    # point. Home, Upcoming, cover/payday plans and Penny all consume these
    # same occurrences. Undated cards keep their learned fallback unchanged.
    statement_bills = {}
    statement_card_ids = set()
    statement_bills_unverified = False
    if uid:
        try:
            from app.services.card_statements import apply_statement_bills, apply_statement_overrides, load_statement_bills, statement_card_for_bill
            statement_bills = await load_statement_bills(uid, today=today_d)
            if statement_bills:
                _statement_accounts = {str(a["_id"]): a for a in await accounts_col.find({"user_id": uid}).to_list(None)}
                _before_statement_bills = raw_bills
                raw_bills, statement_card_ids = apply_statement_bills(
                    raw_bills, statement_bills, _statement_accounts, today_d, window_end.date(),
                    observed_pending=raw_observed_pending_bills,
                )
                # G500: saved dismissals and edits on the dated statement payments.
                raw_bills = apply_statement_overrides(raw_bills, overrides, today_d, window_end.date())
                # Preserve the weekly projection's existing non-card scope.
                # Adjust only the learned occurrences the dated rule replaces.
                _bill_occ_dates.extend(
                    (_date.fromisoformat(b["expected_date"]), -b["amount"])
                    for b in _before_statement_bills
                    if statement_card_for_bill(b, statement_bills, statement_card_ids) in statement_card_ids and not b.get("planned")
                )
                _bill_occ_dates.extend(
                    (_date.fromisoformat(b["expected_date"]), b["amount"])
                    for b in raw_bills
                    if statement_card_for_bill(b, statement_bills, statement_card_ids) in statement_card_ids and not b.get("planned")
                )
        except Exception:
            logger.exception("dated card payments could not be checked for %s", mask_email(uid))
            statement_bills_unverified = True

    # G475: a card with a repayment plan has no other repayment. The plan is a
    # commitment, so its reserve (planned minus paid this period) already comes
    # from the plan readers; here the card's learned repayment AND its statement
    # estimate leave the one list every money view reads, so nothing is counted
    # twice. A paused, done or deleted plan replaces nothing. If the plans cannot
    # be read the predictions stay (over-reserving, never under).
    if uid:
        try:
            from app.services import card_repayment_plans
            _card_plans = await card_repayment_plans.active_card_plans(uid)
            if _card_plans:
                raw_bills, _plan_replaced = card_repayment_plans.replace_planned_card_bills(
                    raw_bills, set(_card_plans), statement_bills or None,
                )
                _bill_occ_dates.extend(
                    (_date.fromisoformat(b["expected_date"]), -b["amount"]) for b in _plan_replaced if not b.get("planned")
                )
        except Exception:
            logger.exception("card repayment plans could not be checked for %s", mask_email(uid))

    # G508: rule 3 over rule 4: a planned one-off for a card replaces that card's
    # learned prediction in the same cycle (never both).
    try:
        from app.services import card_attribution
        raw_bills, _oneoff_replaced = card_attribution.replace_learned_by_oneoffs(raw_bills)
        _bill_occ_dates.extend(
            (_date.fromisoformat(b["expected_date"]), -b["amount"]) for b in _oneoff_replaced
        )
    except Exception:
        logger.exception("one-off card repayment replacement failed")

    # G537: bills a stored payment with different wording already settled. Reads
    # the decisions the sync-time check stored; no model call, no transaction scan.
    raw_looks_paid_bills: list = []
    if uid:
        try:
            from app.services import payment_check as _payment_check
            raw_bills, _payment_checked = await _payment_check.apply_payment_check(uid, raw_bills, _bill_occ_dates)
            raw_looks_paid_bills.extend(_payment_checked)
        except Exception:
            logger.exception("payment check could not be applied for %s", mask_email(uid))

    # G504: bills the live balance already reflects although no transaction is stored.
    if uid:
        try:
            from app.services import looks_paid as _looks_paid
            raw_bills, _balance_looks_paid = await _looks_paid.apply_looks_paid(uid, raw_bills, _bill_occ_dates)
            raw_looks_paid_bills.extend(_balance_looks_paid)
        except Exception:
            logger.exception("looks-paid check failed for %s", mask_email(uid))
    looks_paid_bills = sorted(raw_looks_paid_bills, key=lambda x: (x["days_away"], -x["amount"]))
    upcoming_bills = sorted(raw_bills, key=lambda x: (x["days_away"], -x["amount"]))
    internal_inflows = sorted(raw_internal_inflows, key=lambda x: x["days_away"])
    observed_pending_bills = sorted(raw_observed_pending_bills, key=lambda x: (x["days_away"], -x["amount"]))

    raw_income = []
    raw_observed_income: list = []
    # Collect every in-window occurrence first, then let the EARLIEST claim a
    # landed credit (stable on pattern order), whatever order the cache lists
    # the patterns in.
    _income_occs: list[tuple] = []
    for _pi, r in enumerate(income_patterns):
        for _ro in _resolved_occurrences(r, _occurrences(r)):
            occ_date_str, final_date, final_amount, edited = _ro["raw"], _ro["final"], _ro["amount"], _ro["edited"]
            final_date_obj = _date.fromisoformat(final_date)
            days_away = (final_date_obj - today.date()).days
            if final_date_obj > window_end.date():
                continue
            if final_date_obj < today.date():
                continue
            _income_occs.append((final_date_obj, _pi, r, final_date, final_amount, edited, days_away, occ_date_str))
    _lo_gate = today_d - timedelta(days=OBSERVATION_LOOKBACK_DAYS)
    _hi_gate = today_d + timedelta(days=OBSERVATION_LOOKBACK_DAYS)
    if uid and any(_lo_gate <= o[0] <= _hi_gate for o in _income_occs):
        await _load_income_observed()
    _income_occs.sort(key=lambda o: (o[0], o[1]))
    for final_date_obj, _pi, r, final_date, final_amount, edited, days_away, _occ_id in _income_occs:
        _inc_item_closed = bool(income_observed) and _match_income_landed(r.get("account_id"), final_amount, final_date_obj)
        (raw_observed_income if _inc_item_closed else raw_income).append({
            "name":          r["key"],
            "display_name":  r.get("display_name"),
            # G174: carried from `_serialise_pattern` so `income_credit_ok`
            # can see it on the built `upcoming_income`/`payday_income`
            # item, not just the internal `recurring_income` list.
            "confirmed_alias": r.get("confirmed_alias"),
            "amount":        final_amount,
            "expected_date": final_date,
            "days_away":     days_away,
            "category":      r.get("category"),
            "edited":        edited,
            "occurrence_id": _occ_id,
            "rule_label":    rules.get(r["key"], {}).get("label"),
            "account_id":      r.get("account_id"),
            "account_name":    display_account_name(r.get("account_name")) if r.get("account_name") else r.get("account_name"),
            "account_bank":    _bank_label(r.get("account_bank")),
            "account_balance": r.get("account_balance"),
            "occurrences":     r.get("occurrences"),
            "amounts_recent":  r.get("amounts_recent"),
            "avg_interval":    r.get("avg_interval"),
            "income_history":  r.get("income_history"),
            "monthly_anchor":  r.get("monthly_anchor"),
            "source":          r.get("source"),
        })
    upcoming_income = sorted(raw_income, key=lambda x: x["days_away"])
    observed_income = sorted(raw_observed_income, key=lambda x: x["days_away"])
    # G359: stamp `steady_salary` / `credit_basis` so every per-account walk
    # (`income_credit_ok`) sees the same answer.
    stamp_credit_basis(upcoming_income, _steady_pay_cfg, _steady_confirmed_keys, today_d)

    avg_daily = cached.get("avg_daily_spend", 0)
    weeks = []
    for w in range(4):
        week_start = today + timedelta(days=w * 7)
        week_end   = week_start + timedelta(days=7)
        projected_income = sum(r["avg_amount"] for r in income_patterns if week_start.date() <= _parse_date(r["next_date"]).date() < week_end.date())
        projected_bills  = sum(amt for d, amt in _bill_occ_dates if week_start.date() <= d < week_end.date())
        weeks.append({
            "label":            week_start.strftime("%-d %b"),
            "projected_income": round(projected_income, 2),
            "projected_spend":  round(projected_bills + avg_daily * 7, 2),
            "projected_bills":  round(projected_bills, 2),
        })

    _cf_resp = {
        "card_statement_bills": statement_bills,
        "statement_card_ids": sorted(statement_card_ids),
        "statement_bills_unverified": statement_bills_unverified,
        "weekly_projection": weeks,
        "upcoming_bills":    upcoming_bills,
        "upcoming_income":   upcoming_income,
        # Mirrored inbound legs of the user's own outbound movement bills
        # (see the `raw_internal_inflows` comment above and
        # `_learn_transfer_destinations`). Deliberately a SEPARATE key from
        # `upcoming_income`, not merged into it, not summed into
        # `available_balance`/`spendable_balance`/`savings_balance`,
        # `weekly_projection`, or any income total below. A self-transfer is
        # not income, and stock/flow never mix in this codebase (see the
        # net-position doctrine). This is a balance-walk INPUT only; callers
        # (analytics.at_risk_count, companion.compute_today_items,
        # spend_impact._bills_risk) credit it to its destination account
        # inside their own running-balance simulations and nowhere else.
        "internal_inflows":  internal_inflows,
        # Occurrences matched to a bank-side PENDING debit (see
        # app/services/pending_transactions.py and `_match_pending_observed`
        # above) -- DISPLAY ONLY. The account balance already reflects
        # these, so they are deliberately absent from `upcoming_bills` (and
        # therefore from every at-risk/shortfall/payday-plan/runway walk
        # that consumes it); consumers wanting to show "left earlier today,
        # still settling" copy read this list separately.
        "observed_pending_bills": observed_pending_bills,
        # G504: occurrences the live balance already reflects although the bank has
        # not listed them (DISPLAY ONLY, excluded from `upcoming_bills` and every walk).
        "looks_paid_bills": looks_paid_bills,
        # G362: income occurrences whose credit has already landed (the live
        # balance contains it). DISPLAY ONLY, never read by any walk.
        "observed_income":   observed_income,
        "avg_daily_spend":   round(avg_daily, 2),
        "available_balance": cached.get("available_balance", 0),
        # Spendable-cash pool, parity with the Home Safe-to-Spend hero. May be
        # absent on caches computed before this field existed — the None
        # default lets consumers fall back to available_balance rather than
        # silently rendering a stale/incorrect 0.
        "spendable_balance": cached.get("spendable_balance"),
        "savings_balance":   cached.get("savings_balance", 0),
        # G163/G167 interim lapse signal (until G157's payer matcher
        # replaces it): confirmed income streams AND reliable detected
        # patterns whose most recently due occurrence has lapsed (expected
        # date + 1 day, no matching credit) — see `_late_reliable_income`.
        # `[]` default for a cache doc computed before this field existed.
        "late_income":       cached.get("late_income", []),
    }
    # G231: items on an account the user does not count towards Safe to Spend
    # leave every cashflow walk and list. One choke point, so Home, Upcoming,
    # the cover engine and Penny cannot disagree.
    if uid:
        from app.services.counted_accounts import excluded_account_ids, drop_excluded_items
        try:
            drop_excluded_items(_cf_resp, await excluded_account_ids(uid))
        except Exception:
            # Fail closed, loudly: the lookup failed, so say the exclusions are
            # unverified. Safe to Spend re-applies them from its own account
            # rows; other callers can see the flag.
            logger.exception("excluded account lookup failed for %s", mask_email(uid))
            _cf_resp["exclusions_unverified"] = True
    return _cf_resp


_CACHE_TTL_HOURS = 6


async def _get_txn_dates_for_income_key(uid: str, key: str) -> list:
    """Fetch sorted transaction dates for a given income stream key."""
    from datetime import timedelta as _td
    cutoff = datetime.now() - _td(days=90)
    proj = {"merchant_name": 1, "description": 1, "date": 1, "transaction_type": 1}
    raw = await transactions_col.find(
        {"user_id": uid, "date": {"$gte": cutoff}, "transaction_type": "credit"}, proj
    ).to_list(None)
    raw += await yapily_transactions_col.find(
        {"user_id": uid, "date": {"$gte": cutoff}, "transaction_type": "credit"}, proj
    ).to_list(None)
    dates = []
    for t in raw:
        t_key = series_key(t)
        if t_key == key:
            d = t["date"]
            if isinstance(d, datetime):
                d = d.date()
            dates.append(d)
    return sorted(dates)


@router.get("/cashflow")
async def get_cashflow(user: dict = Depends(current_user)):
    uid    = user["email"]
    # This response is rebuilt from the stored forecast on every request. Pin
    # its version before those reads so a concurrent write cannot be labelled
    # as if this build had seen it.
    build_version = await response_cache.strict_snapshot(uid)
    cached = await cashflow_cache_col.find_one({"_id": uid})

    # E18: the request path only ever serves the stored doc. A doc a sync
    # marked dirty (G177), one written by an older PATTERNS_VERSION, or one
    # past its TTL is served as it stands, flagged stale, and the recompute is
    # enqueued on the worker (single-flight per user). Only a MISSING doc
    # computes here, because there is nothing to serve, and that compute never
    # calls the model (the API process forbids it; the worker reruns it).
    stale = False
    if cached:
        computed_at = cached.get("computed_at")
        stale_reason = None
        if cached.get("dirty_since") is not None:
            stale_reason = "dirty"
        elif (cached.get("patterns_version") or 0) < PATTERNS_VERSION:
            stale_reason = "patterns_version"
        elif cached.get("model_work_pending"):
            stale_reason = "model_work"  # E18: owed worker rerun, not shown as stale
        elif computed_at and (datetime.now() - computed_at).total_seconds() > _CACHE_TTL_HOURS * 3600:  # naive-ok: hour-scale cache TTL, same as before
            stale_reason = "ttl"
        if stale_reason:
            stale = stale_reason in ("dirty", "patterns_version")
            from app.services.derived_caches import enqueue_cashflow_recompute
            await enqueue_cashflow_recompute(uid, reason=stale_reason)
        resp = await _build_cashflow_response(cached, uid=uid)
        data = cached
    else:
        # No cache yet — compute (judge-free), store, then return
        _started = _ms(datetime.now())  # naive-ok: cache watermark, same as compute_and_cache_cashflow
        with _recurring_judge.track_model_work() as _mw:
            data = await _compute_cashflow_patterns(uid)
        data["computed_at"] = datetime.now()
        data["patterns_version"] = PATTERNS_VERSION
        # G159 review fix #5: this is the other writer of a cashflow_cache
        # doc besides compute_and_cache_cashflow itself (a cache miss on a
        # plain GET), and it must carry the same stamp — an unstamped doc
        # reads as `engine_build() != None`, so cache_needs_recompute's
        # "auto" self-heal branch would treat it as stale forever and
        # recompute it on the very next reconcile tick regardless of
        # engine build.
        data["engine_build"] = engine_build()
        data["computed_from"] = _started
        _owed_model_work = _mw["owed"]
        if _owed_model_work:
            data["model_work_pending"] = True
        try:
            # Same compare-and-swap as compute_and_cache_cashflow (G177).
            await cashflow_cache_col.update_one(
                {"_id": uid, "$or": [
                    {"computed_from": {"$exists": False}},
                    {"computed_from": {"$lte": _started}},
                ]},
                {"$set": data}, upsert=True,
            )
        except DuplicateKeyError:
            pass  # a newer recompute landed first; serve this response, keep theirs
        resp = await _build_cashflow_response(data, uid=uid)
        from app.services.derived_caches import enqueue_cashflow_recompute
        await enqueue_cashflow_recompute(uid, reason="model_work" if _owed_model_work else "no_cache")

    # E18: how fresh the stored doc is, for a client that wants to say so.
    resp["cashflow_stale"] = stale
    _ca = data.get("computed_at")
    resp["cashflow_computed_at"] = _ca.isoformat() if isinstance(_ca, datetime) else None

    # G188: overlay LIVE pool balances onto the cached snapshot, through the
    # same helper Safe-to-Spend seeds from. Read per request (never cached
    # here), so no outer cache can serve a stale overlay. Failure-tolerant:
    # on error the cached snapshot stands, as before.
    try:
        _live_accs = await _safe_to_spend_accounts(uid)
        resp.update(_live_pool_balances(_live_accs))
        _overlay_live_account_balances(resp, _live_accs)
        resp["balances_live"] = True
    except Exception as _e:
        resp["balances_live"] = False
        logger.error(
            "live balance overlay failed for %s (%s); serving cached snapshot",
            mask_email(uid), type(_e).__name__,
        )

    # Augment with payday info
    from app.services.income import get_confirmed_payday as _gcp, derive_schedule as _ds, schedule_label as _sl, next_occurrence as _no
    from app.services.pay_period import _next_payday as _calc_np
    _prefs = await preferences_col.find_one({"user_id": uid}) or {}
    _pay_cfg = _prefs.get("pay_period_config", {"type": "calendar_month"})
    _today_d = timeutil.user_today()

    _confirmed = _gcp(_prefs, _today_d)
    if _confirmed:
        resp["next_payday"] = _confirmed[0].isoformat()
        resp["payday_source"] = "confirmed"
    elif _pay_cfg.get("type", "calendar_month") != "calendar_month":
        resp["next_payday"] = _calc_np(_today_d, _pay_cfg).isoformat()
        resp["payday_source"] = "period"
    else:
        resp["next_payday"] = None
        resp["payday_source"] = None

    # G327: ONE period definition for Upcoming (same builder as the Spend
    # verdict's `period`). next_payday above may be a confirmed salary date;
    # `period.payday` is always the period end + 1 and `payday_observed`
    # carries the confirmed date when it differs.
    resp["period"] = current_period_facts(
        _today_d, _pay_cfg, _confirmed[0] if _confirmed else None
    )

    # income_suggestion: largest mature un-rejected unconfirmed stream
    _dismissed = set(_prefs.get("dismissed_recurring") or [])
    _stored_map = _raw_income_stream_map(_prefs.get("income_streams"))
    _income_patterns = data.get("recurring_income", [])

    _candidates = []
    for p in _income_patterns:
        k = p["key"]
        if k in _dismissed:
            continue
        st = _stored_map.get(k, {}).get("status")
        if st in ("confirmed", "rejected"):
            continue
        if int(p.get("occurrences", 0)) < 2:
            continue
        _candidates.append(p)

    if _candidates and not _confirmed:
        _primary = max(_candidates, key=lambda x: x["avg_amount"])
        _txn_dates = await _get_txn_dates_for_income_key(uid, _primary["key"])
        _sug_sched = _ds(_txn_dates) if len(_txn_dates) >= 2 else None
        resp["income_suggestion"] = {
            "key": _primary["key"],
            "avg_amount": round(_primary["avg_amount"], 2),
            "schedule_label": _sl(_sug_sched) if _sug_sched else None,
            "next_date": _primary["next_date"],
        }
    else:
        resp["income_suggestion"] = None

    # Allocations — read live (cheap queries), never baked into
    # cashflow_cache_col: a mid-period fill or a newly created/edited
    # allocation must show up on the very next request, not after the next
    # cache recompute. Attached here at response-build time regardless of
    # whether `resp` came from the cache or a live compute above. Planning
    # subtracts `remaining` from its "to last" figure client-side using this
    # same enriched shape (see app/routers/allocations.py). Failure-tolerant
    # so a broken allocation never breaks the whole cashflow response.
    try:
        from app.routers.allocations import list_active_allocations
        resp["allocations"] = await list_active_allocations(uid)
    except Exception:
        logger.exception("allocations attach failed for %s — omitting", uid)
        resp["allocations"] = []

    # G227: the period's goal plan contributions, from the SAME function
    # Safe-to-Spend reads for commitments_reserved (total_reserved_slices), so
    # Home's "Plans reserved" and Upcoming's "Plans this period" are one
    # number. Read live, never cached. On failure the figure is 0 and
    # `plans_available` is false so the client can say so rather than imply
    # there are no plans.
    try:
        from app.routers.commitments import total_reserved_slices
        _plans, _plans_n = await total_reserved_slices(uid)
        resp["plans_reserved"] = round(_plans, 2)
        resp["plans_count"] = int(_plans_n)
        resp["plans_available"] = True
    except Exception:
        logger.exception("plans reserve attach failed for %s", uid)
        resp["plans_reserved"] = 0
        resp["plans_count"] = 0
        resp["plans_available"] = False

    return response_cache.with_data_version(resp, build_version)


def _parse_saving_amount(estimate: str | None) -> float:
    """Extract a monthly £ figure from a savings estimate string.

    Strategy:
    1. Look for an amount immediately after a savings verb ("save £X", "saving £X")
       to avoid picking up loan balances that appear earlier in the string.
    2. Fall back to the LAST £ amount in the string (the saving figure tends to
       appear after any referenced balances/prices).
    3. Determine the time unit; default to annual ÷ 12 when none is stated.
    """
    if not estimate:
        return 0.0

    clean = estimate.replace(",", "")
    low   = clean.lower()

    # 1. Savings-verb pattern: "save £3,600", "saving £37", "saves £200"
    m = re.search(r"sav(?:e|es|ing|ings)[^£]{0,30}£([\d]+(?:\.\d+)?)", low)

    # 2. Fall back: last £ amount in the string
    if not m:
        matches = list(re.finditer(r"£([\d]+(?:\.\d+)?)", clean))
        if not matches:
            return 0.0
        m = matches[-1]

    amount = float(m.group(1))

    is_monthly = "/mo" in low or "per month" in low or "a month" in low or "monthly" in low
    if is_monthly:
        return round(amount, 2)
    # Default to annual (covers /yr, "a year", "annually", unspecified)
    return round(amount / 12, 2)


async def compute_safe_to_spend(uid: str) -> dict:
    """Compute the safe-to-spend verdict for `uid` without touching the response cache.

    All logic lives here; the HTTP endpoint is a thin cache wrapper around this.

    Algorithm (pooled):
    1. Compute next_payday from pay_period_config / confirmed income schedule.
    2. Load cashflow cache; if absent → insufficient_data.
    3. Sum LIVE balances of spendable current accounts only. Yapily accounts
       are eligible only while their consent remains AUTHORIZED, matching
       GET /accounts; stale records from a revoked consent must never become
       phantom cash here.
       Exclusion rules (mirrors HomePage.tsx isSavings / isCredit heuristics):
         - subtype contains "SAVING" (case-insensitive) → savings account
         - type contains "credit" OR subtype contains "CREDIT" → credit card
         - balance < 0 → negative (credit card) — excluded
       If subtype is unavailable for an account we fall back to including all
       non-credit bank accounts so the figure is never silently zero.
    4. Walk a chronological timeline today → next_payday applying upcoming bills
       (negative) and pre-payday non-salary income (positive). Pool all accounts
       into one running balance seeded at the spendable cash sum.
    5. Track the MINIMUM running balance across the window — this is the safe floor.
    6. safe_to_spend = min_running_balance − buffer − commitments_reserved
       − allocations_reserved.
    6c. safe_to_spend_cash = safe_to_spend at this point. Card growth is a
        separate information fact and is never subtracted from this pay
        period's cash (G413 retired the fallback card reserve).
    7. Compute state: comfortable / tight / short on the cash-led figure.
    8. estimated = True when history is thin (n_months < 2).

    NOTE — `net_position` (period_net's period-to-date income/outflow/
    card-growth flow frame) is deliberately NOT computed here, unlike
    card_growth_unpaid above, and is NOT attached to this endpoint's
    response either (owner decision, 2026-08: the Home card's period-to-date
    ledger that used to read it was removed from the frontend). This
    function is also called directly, bypassing the 90s response cache, from
    several hot paths (can_i.py's payday-status/affordability/what-if
    handlers, planned.py's one-off preview) that never needed net_position —
    attaching a full-period transaction scan + get_category_kinds read to
    every one of those calls would be a real perf regression regardless.
    `period_net` itself still lives in app/services/net_position.py; its
    only consumer now is spend_impact.compute_spend_impact's net-negative
    permission gate, which fetches it directly, on its own request path.
    """
    from datetime import timedelta as _td
    from app.services.account_walk import POOLED_POLICY, pooled_seed, pooled_walk
    from app.services.pay_period import period_rhythm_label as _period_rhythm_label
    from app.services.cashflow import monthly_cashflow_cached as _monthly_cashflow
    from bson import ObjectId

    # ── 1. Preferences ─────────────────────────────────────────────────────────
    # Payday, today and the pay config come from the shared window-inputs
    # builder below (G367), the same derivation every walk uses.
    _prefs    = await preferences_col.find_one({"user_id": uid}) or {}

    # ── 2. Cashflow cache ─────────────────────────────────────────────────────
    cached = await cashflow_cache_col.find_one({"_id": uid})
    if not cached:
        return {"status": "insufficient_data"}

    resp = await _build_cashflow_response(cached, uid=uid)

    # ── 3. Spendable current-account balance ───────────────────────────────────
    def _is_savings(acc: dict) -> bool:
        return "saving" in (acc.get("subtype") or "").lower()

    def _try_oid(v: str):
        try:
            return ObjectId(v)
        except Exception:
            return v

    all_accs_raw = await _safe_to_spend_accounts(uid)

    # Shared with the Planning runway (_split_balances) so the two surfaces
    # can never diverge; savings_total is unused here — the hero shows a
    # single spendable figure, not a savings breakout.
    spendable_cash = pooled_seed(all_accs_raw)
    # G231: accounts the user chose not to count (named on the response so the
    # hero can say "Not counting N accounts" and link to Accounts).
    # Read from the pool rows themselves, so no extra query is needed. The same
    # set is re-applied to the walk's own lists inside `build_window_inputs`
    # (`reapply_exclusions="always"`, B10), so a failed lookup inside the
    # builder can never leave an excluded account's items in the walk: this
    # path never depends on that second query.
    _excluded_accounts = [
        {"id": str(a["_id"]), "name": a.get("name") or "Account"}
        for a in all_accs_raw
        if is_excluded(a) and a.get("_id") is not None
        and "credit" not in f"{a.get('type') or ''} {a.get('subtype') or ''}".lower()
    ]

    card_debt_total = 0.0
    for acc in all_accs_raw:
        if is_excluded(acc):
            continue
        # GBP only
        if str(acc.get("currency", "GBP")).upper() not in {"GBP", ""}:
            continue
        if _is_savings(acc):
            continue
        if is_debt_account(acc):
            # A181: a loan or mortgage is not a card bill; kept out of card_debt.
            continue
        bal = float(acc.get("balance") or 0)
        if bal < 0:
            # Negative-balance credit card or current account — treat as debt
            card_debt_total += abs(bal)
    card_debt = round(card_debt_total, 2)

    # ── 4. Window inputs and the pooled walk ───────────────────────────────────
    # G367: the window lists come from `build_window_inputs` (B10: the not
    # counted accounts re-dropped from the pool rows, no stamping, no balance
    # query: the loader hands back the rows fetched above) and the walk is
    # `account_walk.pooled_walk` under `POOLED_POLICY` (SD1 to SD6 in that
    # module's docstring). The seed is the pooled balance of every spendable
    # account, so a traced transfer between two accounts in that pool removes
    # neither leg (Planning's isPooledNoOp rule), and a charge ON a credit
    # card is out of the walk and never held back (G413 retired the step 6c reserve).
    from app.services.window_inputs import LoadedAccounts, build_window_inputs

    _excluded_ids = {a["id"] for a in _excluded_accounts}

    # G436: the rows also hand the window each account's own balance, so the
    # per-account walks below (the headline's basis) run on this same window with
    # no second query. The pooled walk never reads `live_balances`.
    _row_balances = {
        str(a["_id"]): float(a.get("balance") or 0.0)
        for a in all_accs_raw if a.get("_id") is not None
    }

    async def _pool_rows_loader(_assessable_bills: list[dict]) -> LoadedAccounts:
        return LoadedAccounts(live_balances=dict(_row_balances), excluded_account_ids=_excluded_ids)

    wi = await build_window_inputs(
        uid, resp, _prefs,
        load_balances=_pool_rows_loader,
        reapply_exclusions="always",
        load_when_no_bills=True,
    )
    _pay_cfg = wi.pay_cfg
    _today_d = wi.today
    next_payday = wi.next_pay
    days_until_payday = wi.days_to_pay
    from app.services.pay_period import payday_roll as _payday_roll
    _payday_roll_facts = _payday_roll(next_payday)
    _confirmed = (next_payday,) if wi.payday_source == "confirmed" else None

    # Whole-list view of the bills (not only the window) for the card wording
    # below, with the not-counted accounts dropped.
    _walk_lists = {"upcoming_bills": resp.get("upcoming_bills", []), "upcoming_income": []}
    from app.services.counted_accounts import drop_excluded_items as _drop_excluded
    _drop_excluded(_walk_lists, _excluded_ids)
    upcoming_bills = _walk_lists["upcoming_bills"]

    pooled = pooled_walk(wi, spendable_cash, POOLED_POLICY)
    window_bills = pooled.window_bills
    pooled_transfers_excluded = pooled.pooled_transfers_excluded
    card_charges_excluded_from_walk = pooled.card_charges_excluded_from_walk
    bills_total = pooled.bills_total
    income_before = pooled.income_before
    payday_income = pooled.payday_income

    # ── 5. Minimum running balance across the window ───────────────────────────
    min_running = pooled.min_running

    # ── 6. safe_to_spend = min_running − buffer ────────────────────────────────
    buffer = float(_prefs.get("safe_to_spend_buffer", 0.0))
    safe_to_spend = round(min_running - buffer, 2)

    # ── 6b. Commitments reserve ───────────────────────────────────────────────
    # Per-period slices promised to named future expenses come out BEFORE the
    # state/verdict is derived, so Safe-to-Spend never shows money that is
    # already spoken for. Failure-tolerant: any error → zero reserve.
    commitments_reserved = 0
    commitments_count = 0
    unavailable_components: list[str] = ["card_statement_bills"] if resp.get("statement_bills_unverified") else []
    try:
        from app.routers.commitments import total_reserved_slices
        commitments_reserved, commitments_count = await total_reserved_slices(uid)
        if commitments_reserved:
            safe_to_spend = round(safe_to_spend - commitments_reserved, 2)
    except Exception:
        logger.exception("commitments reserve failed for %s", uid)
        # Keep a backwards-compatible numeric verdict, but make the missing
        # reserve explicit. Callers must not treat this degraded result as an
        # unconditional spending permission.
        unavailable_components.append("commitments_reserve")
        commitments_reserved, commitments_count = 0, 0

    # ── 6b-2. Allocations reserve ─────────────────────────────────────────────
    # Simple per-pay-period envelopes (owner decision, 2026-08-29): only the
    # UNFILLED remainder of each active allocation is ever subtracted here —
    # filled money has already left the balance pool (it's sitting, spent, in
    # the fill account), so subtracting the full amount on top would
    # double-count it. See app/routers/allocations.py's module docstring.
    # Failure-tolerant: any error → zero reserve, matching the pattern above.
    allocations_reserved = 0.0
    allocations_count = 0
    try:
        from app.routers.allocations import total_reserved_remaining
        allocations_reserved, allocations_count = await total_reserved_remaining(uid)
        if allocations_reserved:
            safe_to_spend = round(safe_to_spend - allocations_reserved, 2)
    except Exception:
        logger.exception("allocations reserve failed for %s", uid)
        unavailable_components.append("allocations_reserve")
        allocations_reserved, allocations_count = 0.0, 0

    # ── 6b-3. Every account in isolation (G436) ───────────────────────────────
    # Kevin 2026-11-07: "every account in isolation, money in vs money out; the calculation
    # shouldn't really care that money is moving from one account to another." The headline is
    # the sum of every counted current account's own closing figure (balance + predicted money in
    # - predicted money out, negatives included; an own-account transfer is out on its source and
    # in on its destination, so it nets to zero), less the goals and set-asides reserved above and
    # the buffer. No other lines: income no counted account is credited with and payments from a
    # savings or manual account are not in it. Moves between current accounts net to zero too, so
    # the headline never depends on the cover plan; `companion.finalise_account_available` makes
    # the shown per-account Available add up to it. Fail closed: if the per-account figures cannot
    # be read the result is "degraded" and clamped below.
    lowest_projected = min_running
    accounts_total = None
    plans_total = round((commitments_reserved or 0) + (allocations_reserved or 0), 2)
    try:
        from app.services.account_available import account_bases, counted_current_ids
        # G481 (Kevin 2026-11-20): each counted account is cash now less whatever its bills before payday
        # exceed its money in before payday (money in only offsets, never adds); the signed sum keeps a
        # shortfall no account covers as a reduction. See services/account_available.py.
        accounts_total = round(sum(account_bases(wi, counted_current_ids(all_accs_raw)).values()), 2)
        lowest_projected = accounts_total
        safe_to_spend = round(accounts_total - buffer - plans_total, 2)
    except Exception:
        logger.exception("account-by-account left to spend failed for %s", uid)
        unavailable_components.append("account_positions")

    # ── 6b-4. Stale balances (G506) ───────────────────────────────────────────
    # An account whose scheduled sync is overdue (by STALE_SYNC_MARGIN_HOURS), whose last
    # sync failed, or whose consent has expired, may be showing money that is no longer there.
    # Fail closed through the existing degraded mode; the per-account detail rides
    # along so the screen can name the account.
    stale_accounts_list: list[dict] = []
    try:
        from app.core.subscription import open_banking_paused
        from app.services.stale_balances import stale_accounts_for
        # A plan without open banking skips every sync, so its retained bank
        # accounts would read as stale for good: nothing to flag, nothing to fix.
        if not await open_banking_paused(uid):
            stale_accounts_list = await stale_accounts_for(uid, all_accs_raw)
        if stale_accounts_list:
            unavailable_components.append("stale_balances")
    except Exception:
        logger.exception("stale balance check failed for %s", uid)
        unavailable_components.append("stale_balances")

    # ── 6c. Card growth fact (information only) ────────────────────────────────
    # G413 (Kevin, 2026-11-04): a card repayment is an ordinary payment. It is
    # predicted from history like any other recurring payment when there is
    # enough, and otherwise nothing is predicted and nothing is held back. The
    # old fail-closed card growth reserve is retired. Observed card growth and
    # new card spending stay visible as facts only and never touch the cash
    # figure. The helper groups one existing transaction read in memory, so
    # this does not introduce a query per card.
    safe_to_spend_cash = safe_to_spend
    card_growth_total = 0.0
    card_new_spend_total = 0.0
    card_growth_wording = None
    card_growth_due_date = None
    growth_card_ids: set[str] = set()
    try:
        from app.services.net_position import card_growth_by_card
        _period_start, _ = get_pay_period_for_date(_today_d, _pay_cfg)
        card_rows = await card_growth_by_card(
            uid, _period_start, _today_d, window_bills, card_charges_excluded_from_walk,
        )
        if card_rows is None:
            raise RuntimeError("card growth could not be verified")

        card_growth_total = round(max(0.0, sum(
            float(row.get("net_change", row["growth"])) for row in card_rows
        )), 2)
        # G24: purchases only, balance transfers/movement excluded, what the
        # Home hero's "went on cards" line shows. Kept separate from
        # card_growth_total, which stays the TRUE balance-growth figure.
        # Defaults to 0.0 for any row dict that predates this field.
        card_new_spend_total = round(sum(
            float(row.get("new_spend", 0.0)) for row in card_rows
        ), 2)
        growth_card_ids = {
            str(row["account_id"]) for row in card_rows
            if float(row["growth"]) > 0
        }
    except Exception:
        # An information fact failing never degrades the cash figure (G413).
        logger.exception("card growth fact failed for %s", uid)
        card_growth_total = 0.0
        card_new_spend_total = 0.0

    # Asked card terms affect wording only, never the safety arithmetic. A
    # missing or unavailable terms document falls back to the cautious carried
    # wording without degrading the calculation. This is one user-scoped query,
    # not a per-card fan-out.
    if card_growth_total > 0:
        card_growth_wording = "carried"
        try:
            terms = await card_terms_col.find({
                "user_id": uid,
                "account_id": {"$in": list(growth_card_ids)},
            }).to_list(len(growth_card_ids))
            clear_monthly_ids = {
                str(term.get("account_id"))
                for term in terms
                if term.get("usage") == "clear_monthly"
            }
            if growth_card_ids and growth_card_ids.issubset(clear_monthly_ids):
                card_growth_wording = "cleared_monthly"
                due_dates = sorted(
                    str(bill["expected_date"])
                    for bill in upcoming_bills
                    if str(bill.get("card_dest_account_id") or "") in growth_card_ids
                    and bill.get("expected_date")
                )
                card_growth_due_date = due_dates[0] if due_dates else None
        except Exception:
            logger.exception("card growth wording lookup failed for %s", uid)

    # A spending-permission calculation must fail closed. Retain the result
    # shape for direct callers, but never grant positive headroom when a known
    # reserve could not be loaded. The API health fields let presentation
    # layers explain the outage instead of presenting this sentinel as a real
    # shortfall.
    if unavailable_components:
        safe_to_spend = min(safe_to_spend, 0.0)

    # ── 7. State: comfortable / tight / short ─────────────────────────────────
    # "tight" threshold: below £100 or below ~10% of monthly discretionary spend,
    # whichever is higher — calibrated to be meaningful but not alarmist.
    # Derived on the cash-led figure (no card reserve since G413), so Home,
    # pace, spend_impact and Can I all reason over the same period boundary.
    from datetime import datetime as _dt
    _cutoff = _dt.now() - _td(days=90)
    _cf = await _monthly_cashflow(uid, _cutoff)
    monthly_spend = _cf.get("spending", 0.0)
    tight_threshold = max(100.0, monthly_spend * 0.10)

    if safe_to_spend <= 0:
        state = "short"
    elif safe_to_spend < tight_threshold:
        state = "tight"
    else:
        state = "comfortable"

    # short_reason names a genuine cash gap ("bills"). G413 retired the card
    # fallback reserve, so an unconfirmed card never makes the figure short.
    from app.services.net_position import short_reason_for
    short_reason = None if unavailable_components else short_reason_for(
        state, safe_to_spend_cash,
    )

    # G218: a shortfall caused only by set-asides (plans, envelopes) reads
    # amber, not red, on every surface; derived once, here.
    from app.services.net_position import plans_only_short_for
    plans_only_short = (not unavailable_components) and plans_only_short_for(
        state, short_reason, safe_to_spend_cash, round(lowest_projected, 2), buffer,
        commitments_reserved, allocations_reserved,
    )

    # ── 8. estimated flag ────────────────────────────────────────────────────
    estimated = _cf.get("n_months", 3) < 2

    _sync_ts = await last_bank_sync(uid)

    # G210: a first bank sync that is still running (or stuck) means every
    # figure above is computed from partial data. Report "syncing" with the
    # figures clamped to 0 so no verdict, least of all a red "short", reaches
    # the client; a FAILED first sync deliberately falls through to the
    # normal computation over whatever data exists.
    try:
        _first_sync = await first_sync_state(uid)
    except Exception:
        logger.exception("first_sync_state failed for %s", uid)
        _first_sync = {"state": "idle", "first_sync": False, "connections": []}
    # Only a GENUINE first sync (no connection has ever synced) withholds the
    # verdict. An established user adding a second bank keeps a normal
    # verdict, and a degraded calculation wins over syncing.
    _syncing = (
        bool(_first_sync.get("first_sync"))
        and _first_sync["state"] in ("syncing", "stalled")
        and not unavailable_components
    )
    if _syncing:
        safe_to_spend = 0
        safe_to_spend_cash = 0

    # `net_position` (period_net's income/outflow/card-growth flow frame) is
    # deliberately NOT computed here. compute_safe_to_spend is called
    # directly — bypassing the 90s response cache below — from several hot
    # paths (can_i.py's payday-status/affordability/what-if handlers,
    # planned.py's one-off preview, which calls it twice) that never read
    # net_position; it exists purely for the Home card's period-to-date
    # ledger. A full-period transaction scan across two collections plus a
    # get_category_kinds read on every one of those calls would be a real
    # perf regression. It's attached to the result in get_safe_to_spend
    # below instead, so only the cached GET /safe-to-spend response pays
    # for it, once per 90s per user.
    _out = {
        "status":              "ok",
        "calculation_version": SAFE_TO_SPEND_CALCULATION_VERSION,
        "calculation_status":  (
            "syncing" if _syncing
            else "degraded" if unavailable_components else "complete"
        ),
        "sync_state":          _first_sync["state"],
        "unavailable_components": unavailable_components,
        # G506: only when something is stale, so a clean response keeps its shape.
        **({"stale_accounts": stale_accounts_list} if stale_accounts_list else {}),
        "safe_to_spend":       safe_to_spend,
        "safe_to_spend_cash":  safe_to_spend_cash,
        "next_payday":         next_payday.isoformat(),
        "days_until_payday":   days_until_payday,
        # G527: only when the payday date is a weekend or bank holiday (informational, no figure moves).
        **(_payday_roll_facts if _payday_roll_facts["payday_rolled"] else {}),
        # G329: the same one-period builder as cashflow.period and the Spend
        # verdict's period, so Home's pinned-chart window never derives its
        # own dates from the client config.
        "period":              current_period_facts(
            _today_d, _pay_cfg, _confirmed[0] if _confirmed else None
        ),
        "bills_total":         bills_total,
        # B18: the bill-list IDENTITY behind bills_total (name/amount/
        # days_away only, no transaction detail) — sums to bills_total
        # exactly. Exists so app.services.safe_to_spend_history's daily
        # snapshot can record which bills made up the figure, not just the
        # total, without a second independent computation that could drift
        # from this one. Not currently read by the frontend; safe to add
        # (additive, same pattern as CashflowData's other optional fields).
        "window_bills":        window_bills,
        "pooled_transfers_excluded": pooled_transfers_excluded,
        "income_before_payday": income_before,
        "income_evidence": build_income_evidence(
            before_payday=pooled.window_income,
            expected_pay=wi.payday_day_income,
            income_total=income_before, pay_total=payday_income,
            today=_today_d, confirmed_keys=wi.confirmed_income_keys,
            income_streams=_prefs.get("income_streams"),
        ),
        "buffer":              buffer,
        "state":               state,
        "short_reason":        short_reason,
        "plans_only_short":    bool(plans_only_short),
        "estimated":           estimated,
        "spendable_now":       round(spendable_cash, 2),
        # The actual floor reached by the date-ordered bill/income walk.
        # This (rather than aggregate bills/income totals) is the missing
        # reconciling bridge from spendable_now to safe_to_spend_cash.
        "lowest_projected_balance": round(lowest_projected, 2),
        # G436: what the headline is made of: each counted current account's own
        # figure adds up to `accounts_total`; then plans and the buffer come off.
        "left_to_spend_lines": (None if accounts_total is None else {
            "accounts_total": accounts_total,
            "plans_total": plans_total,
            "buffer": buffer,
        }),
        "payday_income":       payday_income,
        "card_debt":           card_debt,
        "card_growth_total":   card_growth_total,
        "card_new_spend_total": card_new_spend_total,
        "card_growth_wording": card_growth_wording,
        "card_growth_due_date": card_growth_due_date,
        "commitments_reserved": round(commitments_reserved, 2),
        "commitments_count":   commitments_count,
        "commitments_reserved_period_label": (
            _period_rhythm_label(_pay_cfg) if commitments_reserved else None
        ),
        "allocations_reserved": allocations_reserved,
        "allocations_count":   allocations_count,
        "excluded_accounts_count": len(_excluded_accounts),
        "excluded_accounts":   _excluded_accounts,
        "last_synced":         _sync_ts.isoformat() if _sync_ts else None,
    }
    if _syncing:
        # Direct callers (history snapshot, Penny chips, Can I, planned) all
        # treat a non-"ok" status as "no verdict", so a clamped syncing payload
        # never reads as a real £0 "short". build_safe_to_spend_response turns
        # it back into "ok" for the client, which renders the syncing state.
        _out["status"] = "insufficient_data"
        _out["state"] = "syncing"
        _out["short_reason"] = None
        _out["plans_only_short"] = False
    return _out


async def get_cached_safe_to_spend(uid: str) -> dict:
    """Read-through for compute_safe_to_spend's hot direct callers (can_i.py's
    suggestions/refusal-fallback, grow.py's period gate, planned.py's
    before/after preview) that only ever need the base facts above, never
    net_position or pace — see compute_safe_to_spend's own docstring for why
    those direct callers bypass the response cache and skip net_position.

    Reuses GET /safe-to-spend's version-pinned, 6h-bounded cache (name
    "safe_to_spend" / "safe_to_spend_series") when a Home/Penny visit
    already populated it this window: same cache entries, so no separate
    cache namespace to keep in sync. That entry is a superset (base fields +
    "pace") — these callers only read base fields, so the extra "pace" key
    is harmless to ignore.

    Never WRITES to the cache itself, mirroring the established precedent in
    spend_impact.py's `_headroom()`: only get_safe_to_spend owns writes to
    this key, since it's the only caller that attaches the "pace" block —
    writing a bare compute_safe_to_spend() result here would leave a
    pace-less entry for any reader expecting the full GET /safe-to-spend
    shape, for up to the cache's TTL.
    """
    cached = await response_cache.aget("safe_to_spend", uid)
    if cached is None:
        cached = await response_cache.aget("safe_to_spend_series", uid)
    if _safe_to_spend_cache_current(cached):
        return cached
    return await compute_safe_to_spend(uid)


def _safe_to_spend_cache_current(payload: dict | None) -> bool:
    """Reject persisted payloads produced under older arithmetic rules."""
    return bool(
        isinstance(payload, dict)
        and payload.get("calculation_version") == SAFE_TO_SPEND_CALCULATION_VERSION
    )


async def build_safe_to_spend_response(uid: str, include_series: bool = False) -> dict:
    """Pure compute for GET /safe-to-spend's payload — compute_safe_to_spend's
    base facts plus the attached pace block. Deliberately does NOT cache
    anything itself: GET /safe-to-spend wraps this with its own aget/aput
    (below), and app.services.warmup.warm_user calls this directly and
    aputs the result itself, so the two call sites can never drift on what
    this endpoint's shape actually is."""
    result = await compute_safe_to_spend(uid)
    if result.get("calculation_status") == "syncing":
        # G210: the client renders this as the syncing card; no pace either.
        return {**result, "status": "ok"}
    if result.get("status") == "ok":
        try:
            from app.services.pace import compute_pace
            result = {**result, "pace": await compute_pace(uid, include_series=include_series, sts=result)}
        except Exception:
            logger.exception("pace computation failed for %s", uid)
    return result


@router.get("/safe-to-spend")
async def get_safe_to_spend(include: str = "", user: dict = Depends(current_user)):
    """Headline verdict + pace reading. `?include=series` adds the per-day pace series."""
    uid = user["email"]
    want_series = "series" in {p.strip() for p in include.split(",")}
    return await cached_safe_to_spend_response(uid, want_series=want_series)


async def cached_safe_to_spend_response(uid: str, want_series: bool = False) -> dict:
    """GET /safe-to-spend's read-through-and-fill, shared with GET /cashflow's
    G386 `forecast` key so both endpoints read and write the SAME cache entry
    (one pooled computation per user per cache window, whichever lands first)."""
    cache_name = "safe_to_spend_series" if want_series else "safe_to_spend"

    # ── 0. Mongo-backed response cache (6h safety bound; exact invalidation
    # via the per-user data version — see app/services/response_cache.py) ────
    _cached_resp = await response_cache.aget(cache_name, uid)
    if _safe_to_spend_cache_current(_cached_resp):
        return _cached_resp

    # The response field is a build-time floor, not a post-compute sample.
    # Do not cache when that floor cannot be verified.
    v = await response_cache.strict_snapshot(uid)
    result = await build_safe_to_spend_response(uid, include_series=want_series)
    # G210: never persist a "syncing" payload, so the verdict returns the
    # moment the sync lands instead of waiting out the cache.
    if v is not None and result.get("status") == "ok" and result.get("calculation_status") != "syncing":
        await response_cache.aput(cache_name, uid, result, version=v)
        # grow.py's cached "/grow" payload embeds a period gate derived from
        # THIS endpoint's figure (via get_cached_safe_to_spend below); retire
        # it now so the next /grow read recomputes against this fresher
        # moment instead of serving an older one for up to 6h (backlog B1).
        await response_cache.adrop("grow", uid)
    return response_cache.with_data_version(result, v)


@router.get("/pace/detail")
async def get_pace_detail(offset: int = 0, user: dict = Depends(current_user)):
    """Full category-trends payload for the Trends page.

    offset: 0 = current pay period (default), -1 = previous period, etc.
    Clamped to [-60, 0].  Response is cached per-offset; invalidating the
    user's cache (e.g. on new transactions) clears all offsets.
    """
    uid = user["email"]
    off = max(-60, min(0, int(offset)))
    cache_name = f"pace_detail:{off}"
    cached = await response_cache.aget(cache_name, uid)
    if cached is not None:
        return cached
    v = await response_cache.snapshot(uid)
    from app.services.pace import compute_pace_detail
    result = await compute_pace_detail(uid, offset=off)
    if result.get("status") == "ok":
        await response_cache.aput(cache_name, uid, result, version=v)
    return result


@router.get("/spend/category-signals")
async def get_category_signals(offset: int = 0, user: dict = Depends(current_user)):
    """Total-basis per-category readings for the Spend page tiles (× your usual + the Door).

    Returns per-category multiples and Door fields computed on TOTAL spend —
    the same basis as the Spend page's category tiles. offset: 0 = current
    period (default), negative = closed prior periods. Clamped to [-60, 0].
    """
    uid = user["email"]
    off = max(-60, min(0, int(offset)))
    cache_name = f"category_signals:{off}"
    cached = await response_cache.aget(cache_name, uid)
    if cached is not None:
        return cached
    v = await response_cache.snapshot(uid)
    from app.services.pace import compute_category_signals
    result = await compute_category_signals(uid, offset=off)
    await response_cache.aput(cache_name, uid, result, version=v)
    return result


async def _flagged_miscategorised(uid: str, exclude_ids: frozenset = frozenset()) -> list:
    """Shared guardrail query: debit rows (and, since G438, lone Income credits) that look like own-account transfers
    (matched via user_identity/is_own_transfer) but sit in a spend category
    rather than a money-to-self category. Excludes rows/series already
    dismissed. Returns flat list of annotated txn docs (adds _series_key and
    _effective_category).

    `exclude_ids` (owner device-testing fix 2) — the id of any transaction
    that is currently a leg of a live transfer-pair suggestion (see
    _transfer_pair_suggestions). Without this, a transaction could be asked
    about TWICE in the same review sheet: once as a pair-suggestion leg, once
    again inside its miscategorised series — reproduced live with a −£965
    "To Kevin Maingi" debit that was both the pair-suggestion's debit leg AND
    a member of the "To Kevin Maingi 2×" series. The pair is the better ask
    (it fixes both legs and learns the description pair), so the pair wins
    and the transaction is filtered out here, BEFORE grouping into series —
    a series keeps its other members; only the specific flagged row that's
    also a pair leg drops out. Callers must compute the pair-suggestion set
    first and pass every leg id (credit and debit) in here."""
    identity = await user_identity(uid)
    # G438: the empty-identity default is gone from is_own_transfer, so a user
    # with no name and no accounts simply has no name/account evidence.

    # Built from this user's actual kind map (built-ins + custom), not a
    # literal name set — a custom category the user declared `movement`
    # (e.g. "House Fund") must be excluded here exactly like Transfer/Savings
    # are, or the guardrail nags the user to recategorise money they already
    # told the app is a transfer.
    kind_map = await get_category_kinds(uid)  # ONE read per request
    money_to_self = [name for name in kind_map if is_non_spend(kind_map, name)]

    prefs = await preferences_col.find_one({"user_id": uid}) or {}
    dismissed = set(prefs.get("dismissed_miscategorised") or [])
    dismissed_series = set(prefs.get("dismissed_miscategorised_series") or [])

    # A manual category is an answer, not another reason to ask. Keep this
    # frequent dashboard query narrow; only fetch counterparts of candidate
    # rows with saved evidence, rather than reading all historic credits.
    txns = await transactions_col.find(
        {"user_id": uid, "transaction_type": "debit", "custom_category": None,
         "category": {"$nin": money_to_self}},
        {"merchant_name": 1, "description": 1, "amount": 1, "date": 1,
         "currency": 1, "category": 1, "custom_category": 1, "transaction_type": 1,
         "account_id": 1, "own_transfer_match": 1, "is_pending": 1},
    ).to_list(None)
    counterpart_ids = list({
        (t.get("own_transfer_match") or {}).get("counterpart_id") for t in txns
    } - {None})
    if counterpart_ids:
        owned = {a["_id"]: a async for a in accounts_col.find(
            {"user_id": uid}, {"currency": 1},
        )}
        counterparts = await transactions_col.find(
            {"user_id": uid, "_id": {"$in": counterpart_ids}},
            {"merchant_name": 1, "description": 1, "amount": 1, "date": 1,
             "currency": 1, "category": 1, "custom_category": 1, "transaction_type": 1,
             "account_id": 1, "own_transfer_match": 1, "is_pending": 1},
        ).to_list(None)
        from app.services.own_account_transfers import resolve_transfer_evidence
        candidate_ids = {str(t["_id"]) for t in txns}
        resolved = resolve_transfer_evidence(
            [{**t, "currency": str(t.get("currency") or owned.get(t.get("account_id"), {}).get("currency") or "").upper()}
             for t in txns + counterparts], set(money_to_self), owned_account_ids=set(owned),
        )
        txns = [t for t in resolved if str(t["_id"]) in candidate_ids]

    # G438 (Kevin 2026-11-07): a lone credit that carries the user's name (or an
    # account of theirs) and has no matching debit is a question too. It stays
    # Income until answered. Only plain Income credits with no user answer are
    # read; a credit that is a leg of a pair suggestion is excluded below.
    income_names = [name for name in kind_map if kind_of(kind_map, name) == INCOME]
    # Bounded to the last 90 days: an older lone credit is history, not a question.
    _lone_cutoff = datetime.combine(timeutil.user_today() - timedelta(days=90), datetime.min.time())
    if income_names:
        txns = txns + await transactions_col.find(
            {"user_id": uid, "transaction_type": "credit", "custom_category": None,
             "category": {"$in": income_names}, "date": {"$gte": _lone_cutoff}},
            {"merchant_name": 1, "description": 1, "amount": 1, "date": 1,
             "currency": 1, "category": 1, "custom_category": 1, "transaction_type": 1,
             "account_id": 1, "own_transfer_match": 1, "is_pending": 1},
        ).to_list(None)

    # ONE batched read of the counterpart debits for every credit amount in the
    # window (scoped to this user), instead of a query per credit.
    debits_by_amount: dict = defaultdict(list)
    _credit_amounts = list({t.get("amount") for t in txns if t.get("transaction_type") == "credit"} - {None})
    if _credit_amounts:
        for d in await transactions_col.find(
            {"user_id": uid, "transaction_type": "debit", "amount": {"$in": _credit_amounts},
             "date": {"$gte": _lone_cutoff - timedelta(days=5)}},
            {"account_id": 1, "date": 1, "amount": 1, "merchant_name": 1, "description": 1},
        ).to_list(None):
            debits_by_amount[d.get("amount")].append(d)

    account_meta = identity.get("account_meta") or {}
    learned_pairs = identity.get("learned_pairs") or frozenset()
    learned_keys: dict = {}
    from app.services.transfer_pruning import is_card_purchase
    kept = []
    for t in txns:
        is_credit = t.get("transaction_type") == "credit"
        if (t.get("transaction_type") not in ("debit", "credit") or t.get("custom_category") is not None
                or (t.get("category") in money_to_self and not (is_credit and t.get("category") in income_names))):
            continue
        if is_credit and t.get("own_transfer_match"):
            continue  # already part of an engine pair
        tid = str(t["_id"])
        if tid in dismissed:
            continue
        if tid in exclude_ids:
            continue
        sk = series_key(t) + ("|credit" if is_credit else "")  # money in never groups with money out
        if sk in dismissed_series:
            continue
        text = f"{t.get('merchant_name') or ''} {t.get('description') or ''}"
        evidence = own_transfer_evidence(text, identity, own_account_id=t.get("account_id"))
        if evidence is not None and is_credit:
            # A credit with a same-amount debit on another account that the pair rules
            # accept (G447: the same calendar day, a card repayment a few days, a learned
            # pair any date) already has a counterpart (asked as a pair, or answered): not lone.
            if any(
                d.get("account_id") != t.get("account_id") and d.get("date") is not None
                and pair_timing_ok(t, d, account_meta, learned_pairs, learned_keys)
                for d in debits_by_amount.get(t.get("amount"), ())
            ):
                continue
        if evidence is not None and not is_credit and is_card_purchase(t, account_meta.get(t.get("account_id"))):
            continue  # G447: a card purchase is never an own-account move (G443 pruning), so it is not asked as a lone leg either
        if evidence is not None:
            t["_series_key"] = sk
            t["_effective_category"] = t.get("custom_category") or t.get("category")
            t["_evidence"] = evidence
            kept.append(t)

    return kept


async def _resolve_period_bounds(uid: str, offset: int) -> tuple[_date, _date]:
    """Same pattern as pace.py's compute_pace_detail: walk back from today's
    pay period `offset` times. offset is expected pre-clamped to [-60, 0]."""
    prefs = await preferences_col.find_one({"user_id": uid}) or {}
    pay_cfg = prefs.get("pay_period_config", {"type": "calendar_month"})
    today = timeutil.user_today()
    period_start, period_end = get_pay_period_for_date(today, pay_cfg)
    for _ in range(-offset):
        period_start, period_end = prev_pay_period(period_start, pay_cfg)
    return period_start, period_end


def _series_touching_period(txns: list, period_start: _date, period_end: _date) -> set:
    """Series keys (see series_key/_series_key) that have at least one member
    transaction dated inside [period_start, period_end] — used to scope the
    Spend page's miscategorised banner to the current pay period without
    losing a series' full history for grouping/display."""
    keys = set()
    for t in txns:
        d = t.get("date")
        if d is None:
            continue
        d_date = d.date() if hasattr(d, "date") else d
        if period_start <= d_date <= period_end:
            keys.add(t["_series_key"])
    return keys


def _group_miscategorised(txns: list) -> list:
    """Group flagged transactions by recurrence series (_series_key). Each
    group's representative is its most recent member. Each result also
    carries `account_id` (the representative's) and `members` (up to 20
    individual transactions, date-descending) so the review sheet can list
    the actual payments behind a group, not just its representative row."""
    groups: dict = defaultdict(list)
    for t in txns:
        groups[t["_series_key"]].append(t)

    result = []
    for sk, members in groups.items():
        members.sort(key=lambda x: (x.get("date") is not None, x.get("date")), reverse=True)
        rep = members[0]
        member_dates = [m["date"] for m in members if m.get("date")]
        first_date = min(member_dates) if member_dates else None
        amounts = [m.get("amount") for m in members if m.get("amount") is not None]

        def _iso(d):
            return d.isoformat() if hasattr(d, "isoformat") else d

        result.append({
            "id": str(rep["_id"]),
            "ids": [str(m["_id"]) for m in members],
            "count": len(members),
            "series_key": sk,
            "merchant_name": rep.get("merchant_name"),
            "description": rep.get("description"),
            "amount": rep.get("amount"),
            "amount_min": min(amounts) if amounts else None,
            "amount_max": max(amounts) if amounts else None,
            "date": _iso(rep.get("date")),
            "first_date": _iso(first_date) if first_date is not None else None,
            "currency": rep.get("currency"),
            "category": rep.get("_effective_category"),
            "transaction_type": rep.get("transaction_type"),
            "account_id": rep.get("account_id") or "",
            # Real per-row evidence for the reason the representative was
            # flagged as an own-transfer: {"kind": "account", "account_id": ...}
            # or {"kind": "name"}. Representative wins; members aren't
            # reconciled against each other.
            "reason": rep.get("_evidence"),
            # Individual transactions behind this series, date-descending
            # (members is already sorted that way), capped at 20 — lets the
            # review sheet list the actual payments rather than just the
            # representative row.
            "members": [
                {
                    "id": str(m["_id"]),
                    "date": _iso(m.get("date")),
                    "amount": m.get("amount"),
                    "account_id": m.get("account_id") or "",
                    "description": m.get("description"),
                    "merchant_name": m.get("merchant_name"),
                }
                for m in members[:20]
            ],
        })

    result.sort(key=lambda g: g.get("date") or "", reverse=True)
    return result


def _pair_leg_ids(pairs: list[dict]) -> frozenset:
    """Every transaction id (both legs) across a list of transfer-pair
    suggestions — see _flagged_miscategorised's `exclude_ids` doc for why
    (owner device-testing fix 2: one transaction, one ask)."""
    ids: set[str] = set()
    for p in pairs:
        ids.add(p["credit"]["id"])
        ids.add(p["debit"]["id"])
    return frozenset(ids)


def _separate_review_snapshot(credit: dict, debit: dict) -> dict:
    """Bank facts that make a rejected candidate safe to show separately."""
    def leg(row: dict) -> dict:
        date = row.get("date")
        return {
            "id": str(row["_id"]), "transaction_type": row.get("transaction_type"),
            "account_id": row.get("account_id"), "amount": row.get("amount"),
            "currency": str(row.get("currency") or "").upper(),
            "date": date.isoformat() if hasattr(date, "isoformat") else date,
            "merchant_name": row.get("merchant_name"), "description": row.get("description"),
        }
    return {"credit": leg(credit), "debit": leg(debit)}


def _same_separate_review_leg(row: dict, snapshot: dict) -> bool:
    date = row.get("date")
    row_date = date.isoformat() if hasattr(date, "isoformat") else date
    return (
        str(row.get("_id")) == str(snapshot.get("id"))
        and row.get("transaction_type") == snapshot.get("transaction_type")
        and row.get("account_id") == snapshot.get("account_id")
        and row.get("amount") == snapshot.get("amount")
        and str(row.get("currency") or "").upper() == str(snapshot.get("currency") or "").upper()
        and row_date == snapshot.get("date")
        and row.get("merchant_name") == snapshot.get("merchant_name")
        and row.get("description") == snapshot.get("description")
    )


async def _separate_pair_review_items(uid: str) -> list[dict]:
    """Still-unanswered legs from pairs the user chose to review separately.

    A declined pair is not a category decision. Its saved snapshot merely
    keeps the two individual questions available until each is answered or
    its own provider record changes.
    """
    prefs = await preferences_col.find_one({"user_id": uid}) or {}
    raw_snapshots = prefs.get("separate_transfer_pair_reviews") or []
    # The original experimental shape was a mapping.  Read it for one
    # release, but new writes use an array and $addToSet so concurrent review
    # decisions cannot overwrite one another with a read-modify-write race.
    if isinstance(raw_snapshots, dict):
        snapshots = [{"pair_key": key, **value} for key, value in raw_snapshots.items() if isinstance(value, dict)]
    elif isinstance(raw_snapshots, list):
        snapshots = [value for value in raw_snapshots if isinstance(value, dict)]
    else:
        snapshots = []
    if not snapshots:
        return []
    ids = {str(leg.get("id")) for pair in snapshots
           for leg in (pair.get("credit"), pair.get("debit"))
           if isinstance(leg, dict) and leg.get("id")}
    if not ids:
        return []
    rows = await transactions_col.find(
        {"user_id": uid, "_id": {"$in": list(ids)}},
        {"merchant_name": 1, "description": 1, "amount": 1, "date": 1,
         "currency": 1, "category": 1, "custom_category": 1, "transaction_type": 1,
         "account_id": 1, "is_pending": 1, "own_transfer_match": 1},
    ).to_list(None)
    counterpart_ids = {
        (row.get("own_transfer_match") or {}).get("counterpart_id") for row in rows
    } - {None} - {str(row.get("_id")) for row in rows}
    if counterpart_ids:
        rows.extend(await transactions_col.find(
            {"user_id": uid, "_id": {"$in": list(counterpart_ids)}},
            {"merchant_name": 1, "description": 1, "amount": 1, "date": 1,
             "currency": 1, "category": 1, "custom_category": 1, "transaction_type": 1,
             "account_id": 1, "is_pending": 1, "own_transfer_match": 1},
        ).to_list(None))
    account_ids = {row.get("account_id") for row in rows} - {None}
    accounts = {account["_id"]: account async for account in accounts_col.find(
        {"user_id": uid, "_id": {"$in": list(account_ids)}}, {"currency": 1},
    )}
    # Dismissal uses the account currency when a provider did not carry one
    # on its transaction row.  Use the same normalisation on every read so
    # that a valid saved review does not disappear after a refresh.
    rows = [{**row, "currency": str(row.get("currency") or accounts.get(row.get("account_id"), {}).get("currency") or "").upper()}
            for row in rows]
    by_id = {str(row["_id"]): row for row in rows}
    kinds = await get_category_kinds(uid)
    movement_categories = {name for name, kind in kinds.items() if kind == MOVEMENT}
    def unresolved(row: dict) -> bool:
        # The queue exists because the user deliberately declined to treat
        # these two payments as one transfer.  An automatic category is not
        # an answer to either individual question. Only a saved custom choice
        # or a pending bank record removes it from review.
        return not row.get("is_pending") and row.get("custom_category") is None

    result: list[dict] = []
    seen: set[str] = set()
    for snapshot in snapshots:
        credit_snapshot, debit_snapshot = snapshot.get("credit"), snapshot.get("debit")
        if not isinstance(credit_snapshot, dict) or not isinstance(debit_snapshot, dict):
            continue
        credit = by_id.get(str(credit_snapshot.get("id")))
        debit = by_id.get(str(debit_snapshot.get("id")))
        # A provider can amend one leg without changing the other.  Retire
        # only the amended leg's question: the unchanged payment still needs
        # the user's answer, and a category decision on its counterpart must
        # never make it disappear.
        valid_rows = (
            (debit, debit_snapshot) if debit and _same_separate_review_leg(debit, debit_snapshot) else (None, None),
            (credit, credit_snapshot) if credit and _same_separate_review_leg(credit, credit_snapshot) else (None, None),
        )
        for row, _snapshot in valid_rows:
            if row is None:
                continue
            from app.services.own_account_transfers import has_valid_explicit_confirmation
            if has_valid_explicit_confirmation(row, by_id, accounts, movement_categories=movement_categories):
                continue
            row_id = str(row["_id"])
            if row_id in seen or not unresolved(row):
                continue
            seen.add(row_id)
            date = row.get("date")
            iso_date = date.isoformat() if hasattr(date, "isoformat") else date
            result.append({
                "id": row_id, "ids": [row_id], "count": 1,
                "series_key": f"separate:{row_id}",
                "merchant_name": row.get("merchant_name"), "description": row.get("description"),
                "amount": row.get("amount"), "amount_min": row.get("amount"), "amount_max": row.get("amount"),
                "date": iso_date, "first_date": iso_date, "currency": row.get("currency"),
                "category": row.get("custom_category") or row.get("category"),
                "transaction_type": row.get("transaction_type"), "account_id": row.get("account_id") or "",
                "reason": None, "members": [],
            })
    result.sort(key=lambda item: item.get("date") or "", reverse=True)
    return result


_SLIM_FLAGGED_FIELDS = (
    "merchant_name", "description", "amount", "date", "currency", "account_id",
    "transaction_type", "_series_key", "_effective_category", "_evidence",
)


def _slim_flagged(t: dict) -> dict:
    """The fields grouping and period scoping read from a flagged row, in a
    shape the stored review document can hold."""
    return {"_id": str(t["_id"]), **{k: t.get(k) for k in _SLIM_FLAGGED_FIELDS}}


async def _build_review_state(uid: str) -> dict:
    """Compute the whole review candidate set (G390: done at sync, stored).

    Pair suggestions come FIRST (owner device-testing fix 2) so their leg ids
    can be filtered out of the flagged-series set: one transaction gets one
    ask. The three shapes are a disjoint partition; filtering raw rows before
    grouping matters because a paired payment can be the newest member of a
    wider recurring series whose older siblings remain useful."""
    pairs = await _transfer_pair_suggestions(uid)
    separate_items = await _separate_pair_review_items(uid)
    excluded_ids = _pair_leg_ids(pairs) | frozenset(item["id"] for item in separate_items)
    flagged = await _flagged_miscategorised(uid, exclude_ids=excluded_ids)
    return {
        "pairs": pairs,
        "separate_items": separate_items,
        "flagged": [_slim_flagged(t) for t in flagged],
    }


async def _review_inputs_fingerprint(uid: str) -> str:
    """Hash of everything besides transaction edits that changes the review
    state: the user's decisions (row and series dismissals, dismissed or
    split pairs with G382's snapshots, learned pairs), category kinds,
    identity, account facts and the transaction count. A decision change
    therefore rebuilds the stored state from the same decisions, and a
    recompute can never drop one."""
    prefs = await preferences_col.find_one(
        {"user_id": uid},
        {"dismissed_miscategorised": 1, "dismissed_miscategorised_series": 1,
         "dismissed_transfer_pairs": 1, "separate_transfer_pair_reviews": 1},
    ) or {}
    learned = await confirmed_transfer_pairs_col.find(
        {"user_id": uid}, {"key_a": 1, "key_b": 1, "source": 1},
    ).to_list(None)
    kinds = await get_category_kinds(uid)
    identity = await user_identity(uid)
    accounts = [
        [str(a["_id"]), a.get("currency"), a.get("provider"), a.get("type"), a.get("subtype")]
        async for a in accounts_col.find(
            {"user_id": uid}, {"currency": 1, "provider": 1, "type": 1, "subtype": 1},
        )
    ]
    txn_count = await transactions_col.count_documents({"user_id": uid})
    # G442: the model's verdicts (and the user's undo overrides) change what the
    # review asks, so they are part of the stored state's identity.
    from app.services.own_account_transfers import (
        HISTORY_DAYS, OWN_TRANSFER_MATCH_VERSION, REVIEW_RULES_VERSION, ai_state_signature,
    )
    from app.services.own_transfer_judge import PROMPT_VERSION
    material = {
        "ai_verdicts": await ai_state_signature(uid),
        # G447: a changed rule or prompt rebuilds the stored list (deploy -> worker refresh)
        "rules": [REVIEW_RULES_VERSION, PROMPT_VERSION, OWN_TRANSFER_MATCH_VERSION, HISTORY_DAYS],
        "dismissed_rows": sorted(str(x) for x in prefs.get("dismissed_miscategorised") or []),
        "dismissed_series": sorted(str(x) for x in prefs.get("dismissed_miscategorised_series") or []),
        "dismissed_pairs": sorted(str(x) for x in prefs.get("dismissed_transfer_pairs") or []),
        "separate": prefs.get("separate_transfer_pair_reviews") or [],
        "learned": sorted((*sorted((str(d.get("key_a")), str(d.get("key_b")))), str(d.get("source") or "")) for d in learned),
        "kinds": sorted((str(k), str(v)) for k, v in dict(kinds).items()),
        "name_tokens": sorted(str(x) for x in identity.get("name_tokens") or []),
        "own_ids": sorted(identity.get("own_ids") or []),
        "accounts": sorted(accounts, key=lambda a: a[0]),
        "txn_count": txn_count,
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, default=str).encode()).hexdigest()


async def get_review_state(uid: str) -> dict:
    """Serve the review candidates from the per-user store; recompute inline
    only when the store is absent or stale, then save it."""
    from app.services import transfer_review_store as store
    fingerprint = await _review_inputs_fingerprint(uid)
    doc = await store.load(uid)
    if store.is_valid(doc, fingerprint):
        return doc["state"]
    built_epoch = int((doc or {}).get("epoch") or 0)
    state = await _build_review_state(uid)
    await store.save(uid, state, fingerprint, built_epoch)
    return state


async def refresh_review_state(uid: str) -> None:
    """Sync-pipeline hook: rebuild the stored review state now, so the next
    open reads storage. Never raises into the sync that called it."""
    try:
        await get_review_state(uid)
    except Exception:
        logger.exception("refresh_review_state failed")


@router.get("/transactions/miscategorised-count")
async def get_miscategorised_count(offset: int = 0, user: dict = Depends(current_user)):
    """Read-only guardrail feeding the Spend page's quiet banner: how many
    recurring-transfer SERIES look like own-account transfers (matched via
    user_identity/is_own_transfer) but are sitting in a spend category rather
    than one of the money-to-self categories. Diagnostic only — does not
    write anything.

    Scoped to the requested pay period (offset: 0 = current, negative = prior
    closed periods, clamped to [-60, 0] like /spend/verdict and friends) — a
    series only counts here if at least one of its members falls inside that
    period. Without this, mostly-historical series sat next to period-scoped
    figures elsewhere on the Spend page and inflated the banner. The sibling
    review-sheet endpoint (/transactions/miscategorised) deliberately stays
    all-time — it's a standalone "clean up your history" surface, not
    period-anchored.

    Additive field `review_total` breaks from the period-scoped semantics
    above on purpose: it's the all-time count the review sheet will actually
    show (series + pairs + individually reviewed rejected-pair legs), so the Spend banner can say "N to review" and
    have tapping it land on exactly N items instead of a smaller
    period-scoped number. `count` and `pair_count` stay period-scoped
    unchanged for whatever other UI still keys off them."""
    uid = user["email"]
    off = max(-60, min(0, int(offset)))
    cache_name = f"miscategorised_count:{off}"
    cached = await response_cache.aget(cache_name, uid)
    if cached is not None:
        return cached
    v = await response_cache.snapshot(uid)

    state = await get_review_state(uid)
    pairs = state["pairs"]
    separate_items = state["separate_items"]
    txns = state["flagged"]
    period_start, period_end = await _resolve_period_bounds(uid, off)
    in_period_keys = _series_touching_period(txns, period_start, period_end)
    period_txns = [t for t in txns if t["_series_key"] in in_period_keys]

    groups = _group_miscategorised(period_txns)

    def _leg_in_period(leg: dict) -> bool:
        d = leg.get("date")
        if not d:
            return False
        try:
            leg_date = _date.fromisoformat(str(d)[:10])
        except ValueError:
            return False
        return period_start <= leg_date <= period_end

    pair_count = sum(1 for p in pairs if _leg_in_period(p["credit"]) or _leg_in_period(p["debit"]))

    # review_total: the all-time total the review sheet will actually show
    # (every flagged series, not just this period's, plus every suggested
    # pair, already capped at 10 by _transfer_pair_suggestions itself) — so
    # the Spend banner can report exactly what tapping it reveals. `count`
    # and `pair_count` above stay period-scoped, unchanged, for other UI.
    review_total = min(50, len(_group_miscategorised(txns))) + len(pairs) + len(separate_items)

    result = {"count": len(groups), "ids": [g["id"] for g in groups][:50], "pair_count": pair_count, "review_total": review_total}
    await response_cache.aput(cache_name, uid, result, version=v)
    return result


@router.get("/transactions/miscategorised")
async def get_miscategorised_transactions(user: dict = Depends(current_user)):
    """Grouped rows behind the miscategorised-transfers guardrail, for the
    'review miscategorised transfers' sheet. Recurring transfers (same payee,
    different dates) collapse to one series entry; dismissing a series hides
    all its members, past and future.

    A transaction that is currently a leg of a live transfer-pair suggestion
    (this same sheet's own "Possibly the same transfer" section) is excluded
    here (owner device-testing fix 2) — the pair is the better ask, and a
    transaction must only be asked about once per sheet."""
    uid = user["email"]
    cache_name = "miscategorised_list"
    cached = await response_cache.aget(cache_name, uid)
    if cached is not None:
        return cached
    v = await response_cache.snapshot(uid)

    state = await get_review_state(uid)
    items = _group_miscategorised(state["flagged"])[:50]
    separate_items = state["separate_items"]
    # Additive response field.  These single-payment questions include a
    # credit where appropriate, so keeping them distinct lets old clients
    # continue their debit-series rendering unchanged.
    result = {"items": items, "separate_items": separate_items}
    await response_cache.aput(cache_name, uid, result, version=v)
    return result


@router.post("/transactions/{txn_id}/dismiss-miscategorised")
async def dismiss_miscategorised(txn_id: str, user: dict = Depends(current_user)):
    """Dismiss a single miscategorised-transfer row from the review sheet.
    Does not change the transaction's category — only hides it from the
    guardrail count/list going forward."""
    uid = user["email"]
    await preferences_col.update_one(
        {"user_id": uid},
        {"$addToSet": {"dismissed_miscategorised": txn_id}, "$set": {"user_id": uid}},
        upsert=True,
    )
    # A successful decision must be visible to the very next read, including
    # another API process or the shared response cache.
    await response_cache.ainvalidate(uid)
    from app.services import transfer_review_store as _review_store  # G447 (H145): rebuild the stored list now, off this request
    _review_store.refresh_soon(uid)
    return {"ok": True}


@router.post("/transactions/dismiss-miscategorised-series")
async def dismiss_miscategorised_series(body: dict, user: dict = Depends(current_user)):
    """Dismiss an entire recurring-transfer series from the review sheet —
    covers all past members and future months with the same series key.
    Does not change any transaction's category."""
    uid = user["email"]
    series = body.get("series_key")
    if not series:
        raise HTTPException(400, "Provide 'series_key'")
    await preferences_col.update_one(
        {"user_id": uid},
        {"$addToSet": {"dismissed_miscategorised_series": series}, "$set": {"user_id": uid}},
        upsert=True,
    )
    # A successful decision must be visible to the very next read, including
    # another API process or the shared response cache.
    await response_cache.ainvalidate(uid)
    from app.services import transfer_review_store as _review_store  # G447 (H145): rebuild the stored list now, off this request
    _review_store.refresh_soon(uid)
    return {"ok": True}


# ── Cross-account transfer-pair suggestions ─────────────────────────────────
# Owner-designed companion to the miscategorised-transfers guardrail above.
# The sync-time matcher (categorisation.py Pass 2) only pairs a credit+debit
# when their normalised descriptions are byte-identical; when the two legs of
# a real transfer carry different descriptions (different bank rails,
# different narrative text) it never matches and the debit sits in spend.
# This surface finds those candidate pairs, lets the user confirm/reject them
# in the same "Review these transfers" sheet, and LEARNS a confirmed pair
# (keyed on the description PAIR, via canonical_merchant_key) so future
# occurrences auto-match at the next sync — see
# POST /transactions/confirm-transfer-pair and categorisation.py's
# learned-pair pass in Pass 2.

# Month/date-fragment tokens that survive the alphabetic-only regex below
# (numeric dates never match `[A-Za-z]+` so don't need listing here) — a
# statement line sharing only "aug" or "on" with another isn't evidence of
# anything, it's the two banks' shared date-stamping vocabulary.
_MONTH_TOKENS = {
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
    "january", "february", "march", "april", "june", "july", "august",
    "september", "october", "november", "december",
}

# Generic UK bank-narrative boilerplate: words that show up on huge swathes
# of UNRELATED statement lines (any "payment", any "transfer", any "direct
# debit") and so carry no evidence of a link between two SPECIFIC
# transactions, the same way a channel code or month doesn't. Confirmed live
# (owner review fix 2 follow-up): "DIRECT DEBIT PAYMENT 1432" and "NATWEST
# INITIAL PAYMENT" shared only the word "payment" and were flagged as an
# unrelated coincidence, not a real transfer pair.
_GENERIC_BANKING_TOKENS = {
    "payment", "payments", "paid", "pay", "transfer", "transfers", "transferred",
    "deposit", "deposits", "withdrawal", "withdrawals", "direct", "debit", "debits",
    "credit", "credits", "standing", "order", "orders", "initial", "faster",
    "request", "account", "accounts", "reference", "thank", "you", "from", "for",
    "via", "the", "and", "of", "on", "at", "in", "out", "ltd", "limited", "plc",
    "mr", "mrs", "ms", "dr", "bank", "banking", "card", "cards", "online", "mobile",
    "new", "not", "your", "with", "ref",
}


def _meaningful_tokens(text: str) -> set[str]:
    """Alphabetic tokens >=3 chars from `text`, excluding rail/channel codes
    (FT, BGC, FP, ...), month names, and generic bank-narrative boilerplate
    — the vocabulary two UNRELATED statement lines are likely to share by
    pure coincidence (evidence-gate fix 2: a shared "atm"/"bgc"/"aug"/
    "payment" is not evidence of a real transfer)."""
    out: set[str] = set()
    for tok in re.findall(r"[A-Za-z]+", text or ""):
        if len(tok) < 3:
            continue
        low = tok.lower()
        if tok.upper() in _CHANNEL_CODES:
            continue
        if low in _MONTH_TOKENS or low in _GENERIC_BANKING_TOKENS:
            continue
        out.add(low)
    return out


def _leg_tokens(t: dict) -> set[str]:
    return _meaningful_tokens(f"{t.get('merchant_name') or ''} {t.get('description') or ''}")


def _is_distinctive_amount(amount) -> bool:
    """True when `amount` carries non-zero pence (owner review fix 2
    follow-up). Round amounts are exactly where cross-account amount+date
    coincidences concentrate — confirmed live: a round £20.00 "Payment from
    <owner's name>" credit coincided with an unrelated £20.00 YouTube
    Premium debit purely by chance. A distinctive pence amount is far less
    likely to coincide with an unrelated transaction, so it's allowed to
    lean on weaker (one-leg) identity evidence; a round amount is not."""
    if amount is None:
        return False
    return abs(amount - round(amount)) > 0.005


def _has_pair_evidence(c: dict, d: dict, identity: dict, credit_claims_move: bool = False) -> bool:
    """Evidence gate for a candidate transfer-pair suggestion (owner review
    fix 2, tightened after a follow-up false positive): same amount + close
    dates alone is not enough — two unrelated transactions can coincide on
    both by chance (confirmed live: a client-income credit paired with an
    unrelated ATM withdrawal; separately, a round-amount credit that merely
    NAMES the owner paired with an unrelated subscription debit). Require
    at least one of:
      (a) `own_transfer_evidence` fires on BOTH legs' own texts — each side
          independently looks like an own-account movement, not just one, or
      (b) the two legs' texts share a meaningful token (>=3 chars,
          alphabetic, not a rail/channel code, not a month name, not generic
          banking boilerplate) — e.g. both sides carry "Main G" or a shared
          reference/payee fragment, or
      (c) `own_transfer_evidence` fires on exactly ONE leg AND the amount is
          distinctive (non-zero pence) — one-leg evidence alone is too weak
          exactly where coincidences concentrate: small ROUND amounts. A
          distinctive pence amount is enough corroboration to accept it.
    """
    # G438: a credit that already says it is a move (a movement-kind category or a
    # link to one of the user's accounts or goals) is evidence on its own leg, the
    # same test spending's pair scan applies, so what leaves Spend as pending is
    # exactly what this review asks about.
    from app.services.own_account_transfers import is_direct_debit
    if is_direct_debit(c) or is_direct_debit(d):
        # A194: a direct debit is never an own transfer by the bank's evidence, so
        # never asked as one; a user link on either leg still wins.
        return any(x.get("linked_offline_account_id") or x.get("linked_goal_id") for x in (c, d))
    if c.get("linked_offline_account_id") or c.get("linked_goal_id"):
        return True
    # G443: bank facts rule it out (a card purchase, a business, a third institution),
    # before the model and before the user is asked. A user answer on either leg wins.
    from app.services.transfer_pruning import pair_pruned_reason
    if pair_pruned_reason(c, d, identity.get("account_meta"), identity, credit_claims_move) is not None:
        return False
    # G442/G447: the model's standing verdict on this pair comes BEFORE any "the credit
    # already says it is a move" shortcut (G447: it used to follow it, so a credit
    # categorised as a transfer kept a not_transfer pair in the review). not_transfer
    # drops it and leaves it in Spend; unclear is asked, whatever rule evidence exists,
    # with the model's reason shown. A user link above always wins.
    from app.services.own_account_transfers import series_signature, history_series_signature, user_set_movement
    # G447: a USER-set movement category on either leg is the user's answer and beats a stale
    # verdict (the engine's own category, `credit_claims_move`, does not: it follows the verdict).
    if user_set_movement(c) or user_set_movement(d):
        return True
    verdict = ai_verdict_for(identity, c, d)
    if verdict == "not_transfer":
        return False
    blocked = identity.get("ai_blocked") or frozenset()
    if blocked and (frozenset((str(c.get("_id")), str(d.get("_id")))) in blocked or series_signature(c, d) in blocked or history_series_signature(c, d) in blocked):
        return True  # the user undid this series (or the model said unclear): asked, never decided by the G440 fallback
    if verdict == "unclear":
        return True
    if credit_claims_move:
        return True
    # G468: a NAMED pair that is not filed automatically (over 24 hours apart, or one of
    # several candidates) is asked here; Spend's pending scan applies the same test.
    from app.services.own_account_transfers import pair_is_named
    if pair_is_named(c, d, identity):
        return True
    c_text = f"{c.get('merchant_name') or ''} {c.get('description') or ''}"
    d_text = f"{d.get('merchant_name') or ''} {d.get('description') or ''}"
    from app.services.own_account_transfers import has_owner_transfer_reference
    c_evidence = own_transfer_evidence(c_text, identity, own_account_id=c.get("account_id")) is not None or has_owner_transfer_reference(c, identity.get("name_tokens") or [])
    d_evidence = own_transfer_evidence(d_text, identity, own_account_id=d.get("account_id")) is not None or has_owner_transfer_reference(d, identity.get("name_tokens") or [])
    if c_evidence and d_evidence:
        return True
    if _leg_tokens(c) & _leg_tokens(d):
        return True
    if (c_evidence or d_evidence) and _is_distinctive_amount(c.get("amount")):
        return True
    # Same-day, same-amount coincidences between two current accounts are accepted as asks by Kevin's rule (G469); dismissal is permanent.
    # G469 (Kevin 2026-11-14): Kevin's rule on its own is a question, however plain the text:
    # current accounts, the same London day, opposite directions, the same amount, and the
    # model has not answered (capped, skipped, or not yet run). Never left silently as income;
    # still an ask, never automatic. A not_transfer verdict returned False above.
    if verdict is None and _unjudged_same_day_current_pair(c, d, identity):
        return True
    return False


def _is_current_like(meta: dict | None) -> bool:
    """A positive current-account signal from the shared classifier (services/account_kinds.py,
    the one G456 and G438 use): empty metadata never qualifies, and never a card, savings or loan."""
    if not meta:
        return False
    from app.services.account_kinds import is_credit_card_account, is_current_account, is_debt_account, is_savings_account
    return (is_current_account(meta) and not is_credit_card_account(meta)
            and not is_savings_account(meta) and not is_debt_account(meta))


def _unjudged_same_day_current_pair(c: dict, d: dict, identity: dict) -> bool:
    from app.services.own_account_transfers import leg_instant, same_calendar_day
    meta = identity.get("account_meta") or {}
    if str(c.get("account_id")) == str(d.get("account_id")):
        return False
    if not (_is_current_like(meta.get(str(c.get("account_id")))) and _is_current_like(meta.get(str(d.get("account_id"))))):
        return False
    if c.get("transaction_type") != "credit" or d.get("transaction_type") != "debit":
        return False
    return same_calendar_day(leg_instant(c), leg_instant(d))


def _has_named_bank_transfer_reference(credit: dict, debit: dict, accounts: dict) -> bool:
    """A bank-labelled balance transfer is review evidence, never auto proof.

    Some feeds concatenate FROM/BAL/TFR with an abbreviated bank name. Require
    the other owned account's bank and an outgoing transfer narrative too.
    """
    source = accounts.get(debit.get("account_id")) or {}
    provider = str(source.get("provider") or "")
    bank_tokens = [w.lower() for w in re.findall(r"[A-Za-z]+", provider)
                   if len(w) >= 5 and w.lower() not in {"limited", "building", "society", "finexer", "truelayer"}]
    credit_text = re.sub(r"[^a-z]", "", f"{credit.get('merchant_name') or ''} {credit.get('description') or ''}".lower())
    debit_text = f"{debit.get('merchant_name') or ''} {debit.get('description') or ''}"
    return (any("baltfr" + word[:6] in credit_text for word in bank_tokens)
            and bool(re.search(r"\b(?:transfer|xfer|xfr|ft|sto|standing order)\b", debit_text, re.I)))


def _too_generic_to_learn(key: str) -> bool:
    """Owner review fix 3 — a `canonical_merchant_key` must be a real
    merchant identity before it's allowed to become a learned pair. The one
    implementation lives in own_account_transfers (shared with the G442 judge)."""
    from app.services.own_account_transfers import too_generic_to_learn
    return too_generic_to_learn(key)


def _pair_leg(t: dict) -> dict:
    """Serialise one leg of a suggested transfer pair for the API response."""
    d = t.get("date")
    return {
        "id": str(t["_id"]),
        "account_id": t.get("account_id") or "",
        "date": d.isoformat() if hasattr(d, "isoformat") else d,
        "amount": t.get("amount"),
        "currency": t.get("currency"),
        "description": t.get("description"),
        "merchant_name": t.get("merchant_name"),
        # "Effective category" — custom_category always wins when present,
        # though candidates with a custom_category on either leg are excluded
        # from suggestion entirely (manual choices always win — see below).
        "category": t.get("custom_category") or t.get("category"),
    }


async def _transfer_pair_suggestions(uid: str) -> list[dict]:
    """Candidate cross-account transfer pairs the conservative sync-time
    matcher could not confirm: a credit + a debit that look like the two legs of one
    real transfer (same amount, the same calendar day, different accounts) but carry
    different descriptions.

    G447: the ONLY pair source is the shared builder
    (`own_account_transfers._same_amount_pairs`, the one the matcher and the
    model's candidates read), so the G443 pruning, the G447 timing rule and the
    card repayment routes apply here exactly as there. A pair the model judged
    not_transfer is never offered; one judged unclear is offered with its reason;
    one with no verdict yet is offered only through the G442 fallback evidence.

    Candidates come from `transactions_col` only — the same stable-_id
    caveat that applies to the miscategorised-dismiss machinery applies here
    (other providers' collections get delete-reinserted on sync, so a stored
    _id or pair_key would go stale).
    """
    kind_map = await get_category_kinds(uid)  # ONE read per request
    identity = await user_identity(uid)  # ONE read per request — evidence gate below

    prefs = await preferences_col.find_one({"user_id": uid}) or {}
    dismissed_pairs = set(prefs.get("dismissed_transfer_pairs") or [])
    dismissed_rows = set(prefs.get("dismissed_miscategorised") or [])
    dismissed_series = set(prefs.get("dismissed_miscategorised_series") or [])
    raw_snapshots = prefs.get("separate_transfer_pair_reviews") or []
    if isinstance(raw_snapshots, dict):
        pair_snapshots = [{"pair_key": key, **value} for key, value in raw_snapshots.items() if isinstance(value, dict)]
    elif isinstance(raw_snapshots, list):
        pair_snapshots = [value for value in raw_snapshots if isinstance(value, dict)]
    else:
        pair_snapshots = []
    snapshots_by_key: dict[str, list[dict]] = defaultdict(list)
    for snapshot in pair_snapshots:
        if isinstance(snapshot.get("pair_key"), str):
            snapshots_by_key[snapshot["pair_key"]].append(snapshot)
    # Once a candidate is deliberately split into individual questions, an
    # unchanged leg cannot be quietly reused by another same-amount pair.
    # The separate queue validates bank facts, so amended rows drop out and
    # may be matched again on their new facts.
    active_separate_ids = frozenset(item["id"] for item in await _separate_pair_review_items(uid))

    learned_docs = await confirmed_transfer_pairs_col.find(
        {"user_id": uid}, {"key_a": 1, "key_b": 1, "source": 1}
    ).to_list(None)
    from app.services.own_account_transfers import _learned_pair_keys, learned_match, history_series_signature, _user_answered_pair
    learned_pair_keys = _learned_pair_keys(learned_docs)  # G442: AI-learned pairs held under their own normaliser

    owned_accounts = {a["_id"]: a async for a in accounts_col.find(
        {"user_id": uid},
        {"currency": 1, "provider": 1, "type": 1, "subtype": 1, "account_type": 1, "name": 1,
         "display_name": 1, "account_number": 1, "sort_code": 1},
    )}

    # Manual choices win only when they mean "this leg is genuinely
    # spending" (owner device-testing fix 1a) — a custom SPEND-kind category
    # blocks the pair (the user explicitly said so, don't second-guess). A
    # custom MOVEMENT-kind category (Transfer/Savings/Debt/Investment/a
    # custom movement category) does NOT block: it agrees with the transfer
    # hypothesis and ANCHORS it, so the pair still surfaces to fix the OTHER
    # leg — confirm-transfer-pair below then leaves the movement-kind leg
    # completely untouched and writes only the other.
    txns = await transactions_col.find(
        {"user_id": uid, "transaction_type": {"$in": ["credit", "debit"]}, "is_pending": {"$ne": True}},
        {"account_id": 1, "amount": 1, "date": 1, "description": 1,
         "merchant_name": 1, "category": 1, "custom_category": 1,
         "transaction_type": 1, "currency": 1, "own_transfer_match": 1, "is_pending": 1,
         "bank_code": 1, "party_sort_code": 1, "party_number": 1,
         "first_seen": 1, "activity_date": 1,
         "linked_offline_account_id": 1, "linked_goal_id": 1},
    ).to_list(None)

    # G443: the same history window reconcile and the judge read, so nothing is asked
    # that they will never see.
    from app.services.own_account_transfers import HISTORY_DAYS
    _history_cutoff = datetime.utcnow() - timedelta(days=HISTORY_DAYS)  # naive-ok: Mongo booked dates are naive UTC
    txns = [t for t in txns if not isinstance(t.get("date"), datetime) or t["date"] >= _history_cutoff]
    txns = [{**t, "currency": t.get("currency") or owned_accounts[t["account_id"]].get("currency")}
            for t in txns if t.get("account_id") in owned_accounts]

    from app.services.own_account_transfers import resolve_transfer_evidence
    txns = resolve_transfer_evidence(
        txns, {name for name in kind_map if is_non_spend(kind_map, name)}, owned_account_ids=set(owned_accounts))
    movement_names = {name for name in kind_map if kind_of(kind_map, name) == MOVEMENT}

    def _effective_category(t: dict):
        return t.get("custom_category") or t.get("category")

    def _debit_needs_fixing(cat) -> bool:
        return cat == "Other" or is_spend(kind_map, cat)

    def _credit_needs_fixing(cat) -> bool:
        return cat in ("Income", "Other") or is_spend(kind_map, cat)

    from app.services.own_account_transfers import _confirmed_pairs, _same_amount_pairs, ai_verdict_for, pair_gap
    _, consumed = _confirmed_pairs(txns, owned_accounts, movement_names)

    candidates = []  # (date_diff, amount, credit, debit, pair_key)
    gap_by_pair: dict[str, float] = {}
    for c, d, issuer in _same_amount_pairs(
            txns, owned_accounts, movement_names, consumed=consumed, exclude_ids=active_separate_ids,
            learned=learned_pair_keys, name_tokens=identity.get("name_tokens") or [], identity=identity,
            blocks=lambda t: t.get("custom_category") is not None and is_spend(kind_map, t["custom_category"])):
        if issuer:
            continue  # a card repayment is filed by its own rule, never asked here
        gap_secs = (pair_gap(c, d) or timedelta(0)).total_seconds()  # G468: earliest known instants
        date_diff = int(gap_secs // 86400)
        # A prior "this is spending" dismissal also answers the same
        # transaction when it later becomes a pair candidate after sync.
        if (str(d["_id"]) in dismissed_rows or series_key(d) in dismissed_series):
            continue
        # Actionability (fix 1b) — at least one leg must still need
        # fixing: the debit's effective category is spend-kind or
        # Other, or the credit's effective category is Income, Other,
        # or spend-kind. Both legs already movement-kind -> genuinely
        # nothing to do -> skip.
        c_eff = _effective_category(c)
        d_eff = _effective_category(d)
        if not (_debit_needs_fixing(d_eff) or _credit_needs_fixing(c_eff)):
            continue
        # Evidence gate (owner review fix 2) — same amount + same day
        # is not enough on its own; reject a coincidence like a £50
        # client-income credit paired with an unrelated £50 ATM debit.
        if (c.get("bank_code") == "DD" or d.get("bank_code") == "DD") and not any(
                x.get("linked_offline_account_id") or x.get("linked_goal_id") or x.get("custom_category") for x in (c, d)):
            continue  # A194: a direct debit is never an own transfer
        # G447: a bank-labelled balance transfer is evidence, but never against the model's not_transfer.
        if not (_has_pair_evidence(c, d, identity, kind_of(kind_map, c_eff) == MOVEMENT)
                or (ai_verdict_for(identity, c, d) != "not_transfer" and _has_named_bank_transfer_reference(c, d, owned_accounts))):
            continue
        pair_key = ":".join(sorted([str(c["_id"]), str(d["_id"])]))
        if pair_key in dismissed_pairs:
            snapshots = snapshots_by_key.get(pair_key)
            # Legacy bare dismissals deliberately retain their permanent
            # behaviour. New snapshot-backed dismissals apply only while
            # both original bank records still match, so two amended
            # records can be reviewed as a fresh possible pair.
            if not snapshots or any(
                _same_separate_review_leg(c, snapshot.get("credit") or {})
                and _same_separate_review_leg(d, snapshot.get("debit") or {})
                for snapshot in snapshots
            ):
                continue
        # A learned description-pair auto-matches at the next sync — no
        # need to ask again.
        history_undone = history_series_signature(c, d) in (identity.get("ai_blocked") or frozenset())
        if learned_match(learned_pair_keys, c, d) and (not history_undone or _user_answered_pair(c, d, learned_pair_keys, movement_names)):
            continue
        gap_by_pair[pair_key] = gap_secs
        candidates.append((date_diff, c.get("amount") or 0, c, d, pair_key))

    # Greedy matching: nearest date-diff first (same-day beats 1-day), then
    # largest amount first, then pair_key as a final deterministic tiebreak
    # (owner review fix 5) — the Mongo find() above has no explicit sort, so
    # without this, two candidates tied on date-diff and amount could order
    # differently between requests depending on unspecified document order,
    # making the greedy match's outcome non-deterministic.
    candidates.sort(key=lambda x: (gap_by_pair.get(x[4], 0.0), -x[1], x[4]))  # G468: nearest instant first

    used_credits: set = set()
    used_debits: set = set()
    matched = []
    for date_diff, amount, c, d, pair_key in candidates:
        if c["_id"] in used_credits or d["_id"] in used_debits:
            continue
        used_credits.add(c["_id"])
        used_debits.add(d["_id"])
        matched.append((date_diff, c, d, pair_key))

    # G442: a recurring series is ONE question. Pairs sharing both accounts, the
    # amount and the normalised descriptions are grouped; the newest pair
    # represents the series and `series` lists every pair one answer covers.
    from app.services.own_account_transfers import series_signature
    ai_pairs = identity.get("ai_pairs") or {}
    grouped: dict[str, list] = {}
    for entry in matched:
        grouped.setdefault(series_signature(entry[1], entry[2]), []).append(entry)

    def _latest(entry):
        return max(entry[1]["date"], entry[2]["date"])

    suggestions = []
    for sig, members in grouped.items():
        members.sort(key=lambda e: (_latest(e), e[3]), reverse=True)
        date_diff, c, d, pair_key = members[0]
        verdict = ai_pairs.get(frozenset((str(c["_id"]), str(d["_id"])))) or {}
        suggestion = {
            "pair_key": pair_key,
            "date_diff_days": date_diff,
            "credit": _pair_leg(c),
            "debit": _pair_leg(d),
            "series": {
                "key": sig,
                "count": len(members),
                "first_date": min(_latest(e) for e in members).isoformat(),
                "pairs": [{"pair_key": e[3], "credit_id": str(e[1]["_id"]), "debit_id": str(e[2]["_id"])} for e in members],
            },
        }
        if verdict.get("verdict") == "unclear":
            # G443: an unclear item always shows a reason; none stored reads as the fallback line
            from app.services.own_account_transfers import UNCLEAR_FALLBACK_REASON
            suggestion["ai_reason"] = verdict.get("reason") or UNCLEAR_FALLBACK_REASON
        suggestions.append((_latest(members[0]), suggestion))

    # Newest first (G442), the largest amount breaking a tie.
    suggestions.sort(key=lambda x: (x[0], x[1]["credit"]["amount"] or 0), reverse=True)
    return [item for _, item in suggestions][:10]


@router.get("/transactions/transfer-pair-suggestions")
async def get_transfer_pair_suggestions(user: dict = Depends(current_user)):
    """Grouped candidate cross-account transfer pairs for the 'Review these
    transfers' sheet's own section, above the miscategorised groups."""
    uid = user["email"]
    cache_name = "transfer_pair_suggestions"
    cached = await response_cache.aget(cache_name, uid)
    if cached is not None:
        return cached
    v = await response_cache.snapshot(uid)
    items = await _transfer_pair_suggestions(uid)
    result = {"items": items}
    await response_cache.aput(cache_name, uid, result, version=v)
    return result


@router.post("/transactions/confirm-transfer-pair")
async def confirm_transfer_pair(body: dict, user: dict = Depends(current_user)):
    """Confirm a suggested pair as one real transfer: categorise both legs
    from the two account types (G456, services/account_kinds.py's
    `own_transfer_leg_categories`, the same function the matcher uses), then learn the
    description pair so future occurrences auto-match at the next sync."""
    uid = user["email"]
    credit_id = body.get("credit_id")
    debit_id = body.get("debit_id")
    if not credit_id or not debit_id:
        raise HTTPException(400, "Provide 'credit_id' and 'debit_id'")

    # `transactions_col` stores `_id` as the provider's own STRING id (e.g.
    # "trn_JkdbofZuJjsJMymXsGSXaufHFWgj" or a bare hex string) — never a Mongo
    # ObjectId. Look up by the raw string, exactly like every other
    # transactions endpoint (see resolve_movement in transactions.py). An
    # earlier version of this endpoint ran credit_id/debit_id through
    # ObjectId(v) first and 400'd "Invalid transaction id" whenever that
    # conversion failed — which was every real transaction, so confirm never
    # worked on live data. Do not reintroduce ObjectId here.
    credit_txn = await transactions_col.find_one({"_id": credit_id, "user_id": uid})
    debit_txn = await transactions_col.find_one({"_id": debit_id, "user_id": uid})
    if not credit_txn or not debit_txn:
        raise HTTPException(404, "Transaction not found")
    if credit_txn.get("transaction_type") != "credit" or debit_txn.get("transaction_type") != "debit":
        raise HTTPException(400, "credit_id must be a credit and debit_id must be a debit")
    if credit_txn.get("is_pending") or debit_txn.get("is_pending"):
        raise HTTPException(400, "Wait for both payments to finish processing")
    accts = {a["_id"]: a async for a in accounts_col.find({"user_id": uid})}
    if credit_txn.get("account_id") not in accts or debit_txn.get("account_id") not in accts:
        raise HTTPException(400, "Both payments must be on your connected accounts")
    from app.services.own_account_transfers import _pair_key
    c_money = _pair_key({**credit_txn, "currency": credit_txn.get("currency") or accts[credit_txn["account_id"]].get("currency")})
    d_money = _pair_key({**debit_txn, "currency": debit_txn.get("currency") or accts[debit_txn["account_id"]].get("currency")})
    if c_money is None or c_money != d_money:
        raise HTTPException(400, "The payments must have the same amount and currency")
    # Defence in depth (owner review fix 3) — the suggestion endpoint already
    # enforces these, but confirm must not just trust the client; a caller
    # could hit this endpoint directly with any two ids.
    if credit_txn.get("account_id") == debit_txn.get("account_id"):
        raise HTTPException(400, "credit_id and debit_id must be on different accounts")

    def _day(dt):
        return dt.date() if hasattr(dt, "date") else dt

    c_date, d_date = credit_txn.get("date"), debit_txn.get("date")
    # Match the review window, including a weekend posting delay.
    if c_date is None or d_date is None or abs((_day(c_date) - _day(d_date)).days) > 5:
        raise HTTPException(400, "credit_id and debit_id must be within 5 days of each other")

    # Owner device-testing fix 1 — a leg's custom_category only blocks
    # confirm when it's a SPEND-kind category (the user explicitly said
    # that leg is spending, don't second-guess). A custom MOVEMENT-kind
    # category (Transfer/Savings/Debt/Investment/a custom movement
    # category) is fine: that leg is left COMPLETELY untouched below (it
    # already agrees with the transfer hypothesis) and only the other leg
    # gets written.
    kind_map = await get_category_kinds(uid)

    def _blocks_confirm(cc) -> bool:
        return cc is not None and is_spend(kind_map, cc)

    if _blocks_confirm(credit_txn.get("custom_category")) or _blocks_confirm(debit_txn.get("custom_category")):
        raise HTTPException(400, "One of these transactions is confirmed as spending")

    credit_locked = kind_of(kind_map, credit_txn.get("custom_category")) == MOVEMENT
    debit_locked = kind_of(kind_map, debit_txn.get("custom_category")) == MOVEMENT

    # G456 (Kevin 2026-11-11): each leg's category comes from the two ACCOUNT
    # TYPES through the one shared function (services/account_kinds.py):
    # current -> savings is Savings on the paying leg, current -> card is Debt,
    # every other direction (savings -> current, card -> current, current ->
    # current, savings -> savings, unknown types) is Transfer on both legs.
    # Computed regardless of lock state; only the WRITE below is conditional.
    from app.services.account_kinds import own_transfer_leg_categories
    debit_category, credit_category = own_transfer_leg_categories(
        accts.get(str(debit_txn.get("account_id"))), accts.get(str(credit_txn.get("account_id"))))

    # Write to the AUTO layer (`category`), NOT `custom_category` —
    # deliberate. Pass 2.5 propagates a *manual* override to every future row
    # sharing the same canonical_merchant_key; a custom "Transfer" stamped on
    # a generic rail description (e.g. "FINEXER") would contaminate every
    # future row carrying that description, regardless of real counterparty.
    # The learned description-PAIR below (not a blanket description->category
    # rule) is what makes the match durable across syncs instead. A locked
    # (custom MOVEMENT-kind) leg is skipped entirely — it's the ANCHOR, not
    # something to rewrite.
    from app.services.own_account_transfers import build_match_metadata
    credit_after = {**credit_txn, "currency": c_money[0]}
    debit_after = {**debit_txn, "currency": d_money[0]}
    for row, locked in ((credit_after, credit_locked), (debit_after, debit_locked)):
        if not locked:
            # Explicit confirmation can correct a previous Income choice.
            # Keep its former meaning available if the bank evidence changes.
            row["category"] = row.get("custom_category") or row.get("category")
            row["custom_category"] = None
    changed: list[str] = []
    if not credit_locked:
        await transactions_col.update_one(
            {"_id": credit_id, "user_id": uid, "custom_category": credit_txn.get("custom_category")},
            {"$set": {"category": credit_category, "custom_category": None,
                      "own_transfer_match": build_match_metadata(credit_after, debit_after, credit_category, confirmed=True)}},
        )
        changed.append("credit")
    if not debit_locked:
        await transactions_col.update_one(
            {"_id": debit_id, "user_id": uid, "custom_category": debit_txn.get("custom_category")},
            {"$set": {"category": debit_category, "custom_category": None,
                      "own_transfer_match": build_match_metadata(debit_after, credit_after, debit_category, confirmed=True)}},
        )
        changed.append("debit")

    key_a = canonical_merchant_key(credit_txn.get("merchant_name") or "", credit_txn.get("description") or "")
    key_b = canonical_merchant_key(debit_txn.get("merchant_name") or "", debit_txn.get("description") or "")

    learned = False
    from app.services.own_account_transfers import learnable_pair_keys
    if learnable_pair_keys(key_a, key_b):  # G468: one short but specific key is allowed, see learnable_pair_keys
        ka, kb = sorted((key_a, key_b))
        await confirmed_transfer_pairs_col.update_one(
            {"user_id": uid, "key_a": ka, "key_b": kb},
            {"$setOnInsert": {"user_id": uid, "key_a": ka, "key_b": kb, "created_at": datetime.utcnow()},  # naive-ok: persisted audit stamp, as before
             "$set": {"updated_at": datetime.utcnow()},  # naive-ok: revision stamp for guarded whole-series unlearning
             "$unset": {"source": ""}},  # G442: the user's answer outranks a pair the model learned
            upsert=True,
        )
        learned = True

    # G442: the user's answer also replaces a pair the MODEL learned for these
    # two legs, which is stored under the model's own keys (a date plus hhmm in
    # an FP reference makes them differ from the plain keys above). Removing it
    # keeps later months out of the "Filed automatically" list; the rows below
    # are stamped as the user's confirmation, never as the model's.
    from app.services.own_account_transfers import ai_pair_keys
    ai_a, ai_b = ai_pair_keys(credit_txn, debit_txn)
    await confirmed_transfer_pairs_col.delete_many({"user_id": uid, "key_a": ai_a, "key_b": ai_b, "source": {"$in": ["ai", "series"]}})

    # A successful decision must be visible to the very next read, including
    # another API process or the shared response cache.
    from app.services import transfer_review_store
    await transfer_review_store.mark_stale(uid)
    await response_cache.ainvalidate(uid)
    from app.services import transfer_review_store as _review_store  # G447 (H145): rebuild the stored list now, off this request
    _review_store.refresh_soon(uid)

    if changed:
        from app.services.derived_caches import defer_transfer_review_recompute, mark_stale
        if body.get("defer_recompute") is True:
            await defer_transfer_review_recompute(uid)
        else:
            await mark_stale(uid, reason="own_account_transfer_confirmed")
            asyncio.create_task(compute_and_cache_cashflow(uid, clear_ai_cache=False))

    # credit_category/debit_category reflect the FINAL effective category —
    # the computed target for a leg we wrote, or the pre-existing (locked)
    # custom_category for one we left alone — so the caller always sees the
    # true resulting state regardless of which leg(s) actually changed.
    final_credit_category = credit_txn.get("custom_category") if credit_locked else credit_category
    final_debit_category = debit_txn.get("custom_category") if debit_locked else debit_category

    return {
        "ok": True,
        "credit_category": final_credit_category,
        "debit_category": final_debit_category,
        "changed": changed,
        "learned": learned,
    }


@router.get("/transactions/ai-filed-transfers")
async def get_ai_filed_transfers(user: dict = Depends(current_user)):
    """G442: the transfer series Sorted filed on its own from a model verdict,
    for the review sheet's "Filed automatically" list. Stored state only."""
    from app.services.own_transfer_judge import list_auto_filed
    return {"items": await list_auto_filed(user["email"])}


@router.post("/transactions/undo-ai-transfer")
async def undo_ai_transfer(body: dict, user: dict = Depends(current_user)):
    """G442: undo one auto-filed series. Unlearns the pair, overrides the
    verdict for good and returns the rows to their prior state; the review or
    Spend then handles them by the ordinary rules. Same deferred recompute as
    every other answer in the review (G387)."""
    uid = user["email"]
    series_key = body.get("series_key")
    if not series_key or not isinstance(series_key, str):
        raise HTTPException(400, "Provide 'series_key'")
    from app.services.own_transfer_judge import undo_series
    result = await undo_series(uid, series_key)
    if not result.get("undone"):
        raise HTTPException(404, "That transfer series is no longer filed automatically")
    from app.services import transfer_review_store
    await transfer_review_store.mark_stale(uid)
    await response_cache.ainvalidate(uid)
    from app.services import transfer_review_store as _review_store  # G447 (H145): rebuild the stored list now, off this request
    _review_store.refresh_soon(uid)
    from app.services.derived_caches import defer_transfer_review_recompute, mark_stale
    if body.get("defer_recompute") is True:
        await defer_transfer_review_recompute(uid)
    else:
        await mark_stale(uid, reason="own_account_transfer_undone")
        asyncio.create_task(compute_and_cache_cashflow(uid, clear_ai_cache=False))
    return {"ok": True, "undone": result["undone"]}


@router.post("/transactions/dismiss-transfer-pair")
async def dismiss_transfer_pair(body: dict, user: dict = Depends(current_user)):
    """Dismiss a suggested transfer pair — permanent, per-instance (keyed on
    the pair of stable transaction _ids). A different month's pair sharing
    the same descriptions can still be suggested; dismissal doesn't teach the
    engine anything about that description pair."""
    uid = user["email"]
    pair_key = body.get("pair_key")
    if not pair_key:
        raise HTTPException(400, "Provide 'pair_key'")
    pair_ids = str(pair_key).split(":")
    if len(pair_ids) != 2 or not all(pair_ids):
        raise HTTPException(400, "pair_key must identify two payments")
    rows = await transactions_col.find(
        {"user_id": uid, "_id": {"$in": pair_ids}},
        {"account_id": 1, "amount": 1, "currency": 1, "date": 1,
         "transaction_type": 1, "is_pending": 1, "merchant_name": 1, "description": 1},
    ).to_list(None)
    if len(rows) != 2:
        raise HTTPException(404, "Transfer pair not found")
    credit = next((row for row in rows if row.get("transaction_type") == "credit"), None)
    debit = next((row for row in rows if row.get("transaction_type") == "debit"), None)
    if not credit or not debit or credit.get("is_pending") or debit.get("is_pending"):
        raise HTTPException(400, "Transfer pair is no longer available")
    if credit.get("account_id") == debit.get("account_id") or credit.get("amount") != debit.get("amount"):
        raise HTTPException(400, "Transfer pair is no longer available")
    account_ids = {credit.get("account_id"), debit.get("account_id")} - {None}
    accounts = {a["_id"]: a async for a in accounts_col.find(
        {"user_id": uid, "_id": {"$in": list(account_ids)}}, {"currency": 1},
    )}
    if credit.get("account_id") not in accounts or debit.get("account_id") not in accounts:
        raise HTTPException(400, "Transfer pair is no longer available")
    credit = {**credit, "currency": credit.get("currency") or accounts[credit["account_id"]].get("currency")}
    debit = {**debit, "currency": debit.get("currency") or accounts[debit["account_id"]].get("currency")}
    credit_date, debit_date = credit.get("date"), debit.get("date")
    def _day(value):
        if hasattr(value, "date"):
            return value.date()
        if isinstance(value, str):
            return _date.fromisoformat(value[:10])
        return None
    try:
        date_distance = abs((_day(credit_date) - _day(debit_date)).days)
    except (TypeError, ValueError):
        date_distance = None
    if not credit_date or not debit_date or date_distance is None or date_distance > 5:
        raise HTTPException(400, "Transfer pair is no longer available")
    # Avoid writing a snapshot for arbitrary IDs posted directly to this
    # endpoint.  Currency equality is sourced from the transaction itself;
    # providers commonly carry it there, but absence is treated as unknown
    # rather than a reason to infer a pairing.
    if str(credit.get("currency") or "").upper() != str(debit.get("currency") or "").upper():
        raise HTTPException(400, "Transfer pair is no longer available")
    snapshot = {"pair_key": pair_key, **_separate_review_snapshot(credit, debit)}
    await preferences_col.update_one(
        {"user_id": uid},
        {"$addToSet": {"dismissed_transfer_pairs": pair_key,
                         "separate_transfer_pair_reviews": snapshot},
         "$set": {"user_id": uid}},
        upsert=True,
    )
    # Await the shared version bump before the UI reloads its review queue.
    await response_cache.ainvalidate(uid)
    from app.services import transfer_review_store as _review_store  # G447 (H145): rebuild the stored list now, off this request
    _review_store.refresh_soon(uid)
    return {"ok": True}

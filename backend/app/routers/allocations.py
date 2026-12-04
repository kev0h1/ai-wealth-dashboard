"""Allocations — simple per-pay-period envelopes.

Owner decision, 2026-08-29 (verbatim): "it's merely an allocation, we don't
need to compute anything, just create an allocation, it deducts from what's
available and have specific transaction fill it, it should be a per period
concept." Deliberately simple — no detection, no projection, no cleverness.

Owner correction, 2026-08-29 (verbatim): "this is very specific, I was
thinking we could do it off the transaction because there could be a lot of
transactions coming into that account." v1 filled from ANY credit landing in
the chosen account; a busy account's unrelated credits would pollute the
envelope. v2 filled from a specific TRANSACTION SERIES instead.

Owner correction, 2026-08-29 (verbatim, second round): "an allocation isn't
necessarily every month, it can be just once." v3 added `recurrence`:
"every_period" behaves as above, forever. "once" applies ONLY to the pay
period in which it was created — `created_period_start`/`created_period_end`
are persisted at creation time (the boundary is FIXED, never re-derived from
today's date or a since-changed pay-period config). While today falls inside
that fixed window a "once" allocation fills and reserves exactly like
"every_period"; once today is past `created_period_end` it is `completed` —
it reserves NOTHING (never blocks safe-to-spend again) and is EXCLUDED from
the one-active-allocation rule (a completed once-off does not block a new
allocation reusing its rule), but the record is kept, never deleted, so
history stays honest and the card can show "done".

Owner decision, 2026-08-29 (verbatim, on matching): "the same rule we have
for the offline account is what we should reuse here, can be exact match or
contains, and the effective date can be selected or choose the start of the
payment period." v4 replaces series-key fill matching (matching a
transaction's whole recurrence series via `series_key()`) with the SAME
description-rule mechanism `manual_account_rules.py` uses for offline
accounts: `match_type` ("description_equals" | "description_contains") +
`match_value`. Category-type rules are deliberately NOT offered here — an
envelope fills from a specific payment, not a whole spend category. The
equals/contains comparison itself is extracted into
`app/services/description_match.py` and imported by both this module and
manual_account_rules.py, so the two rule systems cannot drift apart.

`effective_from` (v4): the date from which fill-matching starts counting,
defaulting to the CURRENT pay period's start at creation (i.e. by default,
behaviour is unchanged — every credit in the period counts). Setting it to a
later date mid-period excludes earlier credits in that same period. Setting
it to a future date is allowed — the allocation is then `pending` until the
period containing `effective_from` arrives: `remaining` is 0 and nothing is
reserved (exactly like a `completed` once-off reserves nothing, but for the
opposite reason — this one hasn't started yet, not finished). For "once"
allocations the fixed fill window becomes
`[max(created_period_start, effective_from), created_period_end]`.

An Allocation is a user-declared envelope: {name, amount per period, fill
account, fill rule}. Each pay period it starts empty; CREDIT transactions
landing in `fill_account_id` during the CURRENT pay period, on/after
`effective_from`, matching the rule (`match_type`/`match_value`), fill it.
Only the UNFILLED REMAINDER (max(0, amount_per_period - filled_this_period))
ever reduces "what's available" anywhere. Filled money has already left the
balance pool (it is sitting, spent, in the fill account) — subtracting the
full amount on top of an already-reduced balance would double-count it. This
is the double-count guard and it is the reason `remaining`, never
`amount_per_period`, is what every integration point below subtracts.

Storage (allocations_col): {_id, user_id, name (str<=40), amount_per_period
(float, >0), fill_account_id (str — one of the user's own accounts),
match_type ("description_equals" | "description_contains"), match_value
(str<=120), fill_display_name (str — cleaned label for the UI, e.g. "Saving
Challenge (2026)", defaults to match_value when not separately given),
effective_from (UTC datetime, date-only precision — the fixed date fills
start counting from), recurrence ("every_period" | "once"),
created_period_start / created_period_end (UTC datetime, ONLY set when
recurrence == "once" — the fixed boundary of the one period this allocation
ever applies to), active (bool), created_at (UTC datetime)}.

The allocations collection was emptied ahead of the v4 change (schema
changed freely, no migration needed).

Real first use: the owner drips daily into a Monzo savings pot ("Saving
Challenge (2026)", ~£9/day, one clean transaction description).

G461: source-reserved manual set-asides can also have a nested fill_rule.
That explicit rule matches outgoing debits from the paying account, while
legacy incoming-credit rules keep their original meaning. Category evidence
remains informational. Existing goal and incoming-payment claims take
priority; source-payment set-asides arbitrate each debit once. Unknown
matching evidence retains the reserve.
"""
import logging
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.auth import current_user
from app.core import timeutil
from app.db.collections import (
    accounts_col,
    allocations_col,
    commitments_col,
    manual_accounts_col,
    preferences_col,
    transactions_col,
    yapily_accounts_col,
    yapily_transactions_col,
)
from app.services import goal_contribution, response_cache, plan_tracking
from app.services.categories import clean_name
from app.services.categorisation import series_key
from app.services.description_match import matches_contains, matches_equals
from app.services.pay_period import get_pay_period_for_date
from app.services.account_kinds import is_credit_card_account
from app.services.account_plan_sources import (
    account_label,
    chosen_source,
    eligible_source_account_map,
    owned_plan_balance,
    owned_account_map,
    resolve_goal_source,
    source_link_snapshot,
    validate_source_account,
)
from app.services.plan_fulfilment import claims_debit, rule_matches as _plan_rule_matches, validate_fill_rule

logger = logging.getLogger(__name__)

router = APIRouter(tags=["allocations"])

_MAX_NAME = 40
_MAX_AMOUNT = 1_000_000
_MAX_DISPLAY_NAME = 60
_MAX_MATCH_VALUE = 120
_FILL_CANDIDATES_WINDOW_DAYS = 90
_MATCH_TYPES = {"description_equals", "description_contains"}
_TRACKING_MODES = {"existing_payment", "manual"}


# ── Helpers ────────────────────────────────────────────────────────────────

def _try_oid(v: str):
    try:
        return ObjectId(v)
    except (InvalidId, TypeError):
        return v


async def _account_owned(uid: str, account_id: str) -> bool:
    """True if `account_id` is one of `uid`'s own accounts (connected via
    TrueLayer/Finexer/Yapily, or a manual offline account) — same account
    universe commitments.py's funding pots draw from (see
    commitments._pot_kind), plus an explicit user_id ownership check."""
    oid = _try_oid(account_id)
    ids = {oid, account_id} if oid != account_id else {account_id}
    for col in (accounts_col, yapily_accounts_col, manual_accounts_col):
        for _id in ids:
            if await col.find_one({"_id": _id, "user_id": uid}, {"_id": 1}):
                return True
    return False


async def _pay_cfg(uid: str) -> dict:
    prefs = await preferences_col.find_one({"user_id": uid}) or {}
    return prefs.get("pay_period_config", {"type": "calendar_month"})


def _validate_name(raw) -> str:
    name = str(raw or "").strip()
    if not name or len(name) > _MAX_NAME:
        raise HTTPException(400, f"name must be 1-{_MAX_NAME} characters")
    return name


def _validate_amount(raw) -> float:
    try:
        amount = float(raw)
    except (TypeError, ValueError):
        raise HTTPException(400, "amount_per_period must be a number")
    if not (0 < amount <= _MAX_AMOUNT):
        raise HTTPException(400, f"amount_per_period must be between 0 and {_MAX_AMOUNT}")
    return round(amount, 2)


def _validate_match_type(raw) -> str:
    val = str(raw or "").strip()
    if val not in _MATCH_TYPES:
        raise HTTPException(400, "match_type must be 'description_equals' or 'description_contains'")
    return val


def _validate_match_value(raw) -> str:
    val = str(raw or "").strip()
    if not val:
        raise HTTPException(400, "match_value required")
    return val[:_MAX_MATCH_VALUE]


def _validate_display_name(raw, fallback: str) -> str:
    """`fill_display_name` = the cleaned match_value unless a display name is
    separately given (owner spec: "fill_display_name = match_value (cleaned)
    unless separately provided")."""
    source = str(raw or "").strip() or fallback
    name = clean_name(source)
    if not name:
        raise HTTPException(400, "fill_display_name required")
    return name[:_MAX_DISPLAY_NAME]


def _validate_effective_from(raw, default: date) -> date:
    """A plain date. Absent/empty defaults to `default` (the current pay
    period's start at creation — see module docstring). Future dates are
    allowed (the allocation becomes `pending` until its period arrives)."""
    if raw is None or str(raw).strip() == "":
        return default
    s = str(raw).strip()
    try:
        if len(s) > 10:
            return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
        return date.fromisoformat(s)
    except ValueError:
        raise HTTPException(400, "Invalid effective_from")


_RECURRENCES = {"every_period", "once"}


def _validate_recurrence(raw) -> str:
    val = str(raw or "").strip().lower()
    if val not in _RECURRENCES:
        raise HTTPException(400, "recurrence must be 'every_period' or 'once'")
    return val


def _tracking_mode(raw) -> str:
    """An absent legacy key is the original payment-tracked allocation."""
    mode = "existing_payment" if raw is None else str(raw).strip()
    if mode not in _TRACKING_MODES:
        raise HTTPException(400, "tracking_mode must be existing_payment or manual")
    return mode


async def _category_tracking(raw, uid: str, source_id: str, accounts: dict) -> dict | None:
    tracking = await plan_tracking.validate_tracking(raw, uid, account_map=accounts)
    if tracking:
        destinations = tracking.get("destination_account_ids") or []
        if len(destinations) > 1:
            raise HTTPException(400, "Choose one receiving account.")
        validate_source_account(source_id, accounts, set(destinations))
    return tracking


def _manual_destination(raw, source_id: str, accounts: dict) -> str | None:
    """Optional intended route, not a payment rule or proof of a transfer."""
    if raw in (None, ""):
        return None
    if not isinstance(raw, str) or raw not in accounts:
        raise HTTPException(404, "Account not found")
    account = accounts[raw]
    currency = account.get("currency") or ("GBP" if account.get("_account_plan_manual") else "")
    if str(currency).upper() != "GBP" or is_credit_card_account(account):
        raise HTTPException(422, "Choose a GBP savings or bank account.")
    validate_source_account(source_id, accounts, {raw})
    return raw


def _is_completed(doc: dict) -> bool:
    """A "once" allocation is completed once today is past the fixed
    `created_period_end` boundary set at creation — it then reserves
    nothing and no longer counts as a claimant of its rule. "every_period"
    allocations are never completed."""
    if doc.get("recurrence", "every_period") != "once":
        return False
    end = doc.get("created_period_end")
    if end is None:
        return False
    if isinstance(end, datetime):
        end = end.date()
    return timeutil.user_today() > end


def _as_date(value, default: date) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return default


def _txn_display_name(t: dict) -> str:
    """Human label for a transaction — merchant_name when present, else the
    raw description, whitespace-cleaned only (no aggressive stripping: the
    owner's real payment label is already clean and should survive
    unchanged)."""
    return clean_name((t.get("merchant_name") or "").strip() or (t.get("description") or ""))


def _rule_matches(match_type: str, match_value: str, txn: dict) -> bool:
    """Reuses the SAME equals/contains semantics as the offline-account
    mirror rules (manual_account_rules.py), via app/services/description_match
    — the shared helper both modules import so the two rule systems cannot
    drift apart. Category rules are not offered here (see module docstring)."""
    if match_type == "description_equals":
        return matches_equals(txn.get("description"), match_value)
    if match_type == "description_contains":
        return matches_contains(match_value, txn.get("description"), txn.get("merchant_name"))
    return False


async def matching_fills_this_period(
    uid: str, account_id: str, match_type: str, match_value: str, start: date, end: date
) -> list[dict]:
    """The individual credit transactions landing on `account_id` within
    [start, end] inclusive AND matching the (match_type, match_value) rule
    (the same description-rule mechanism the offline accounts use), across
    both txn collections, user-scoped — the raw docs `filled_this_period`
    sums. Split out so a second consumer (companion.py's direct fill-leg
    pairing fallback, part of the envelope-source-reservation fix,
    2026-08-31) can pair against the ACTUAL transactions rather than just
    their total, without re-deriving this query or the rule-matching logic.

    An inverted window (start > end — e.g. a `pending` allocation whose
    effective_from falls after the period being evaluated) has no valid
    dates and always returns []; short-circuited here rather than relying
    on an empty Mongo range to do the right thing.
    """
    if start > end:
        return []
    start_dt = datetime(start.year, start.month, start.day)
    end_dt = datetime(end.year, end.month, end.day, 23, 59, 59)
    q = {
        "user_id": uid,
        "account_id": account_id,
        "transaction_type": "credit",
        "date": {"$gte": start_dt, "$lte": end_dt},
    }
    proj = {"amount": 1, "merchant_name": 1, "description": 1, "date": 1}
    out: list[dict] = []
    for col in (transactions_col, yapily_transactions_col):
        for t in await col.find(q, proj).to_list(None):
            if not _rule_matches(match_type, match_value, t):
                continue
            out.append(t)
    return out


async def filled_this_period(
    uid: str, account_id: str, match_type: str, match_value: str, start: date, end: date
) -> float:
    """Sum of credit transactions landing on `account_id` within
    [start, end] inclusive AND matching the (match_type, match_value) rule
    — see `matching_fills_this_period`, which this now just sums."""
    fills = await matching_fills_this_period(uid, account_id, match_type, match_value, start, end)
    return round(sum(abs(float(t.get("amount", 0) or 0)) for t in fills), 2)


async def matching_source_debits_this_period(
    uid: str, source_account_id: str, rule: dict, start: date, end: date,
) -> list[dict]:
    """Manual plan payment tracking: matching debits from the selected source.

    This deliberately has a different direction from the legacy allocation
    matcher above. A manual plan reserves money at its paying account, so an
    outgoing payment is the evidence that releases that reserve. Invalid
    stored rules fail closed rather than turning an unreadable plan into a
    broad transaction matcher.
    """
    try:
        checked = validate_fill_rule(rule)
    except HTTPException:
        return []
    end = min(end, timeutil.user_today())
    if not checked or not source_account_id or start > end:
        return []
    start_dt = datetime(start.year, start.month, start.day)
    end_dt = datetime(end.year, end.month, end.day, 23, 59, 59)
    query = {
        "user_id": uid, "account_id": source_account_id,
        "transaction_type": "debit", "date": {"$gte": start_dt, "$lte": end_dt},
    }
    projection = {"amount": 1, "merchant_name": 1, "description": 1, "date": 1, "transaction_id": 1}
    matches: list[dict] = []
    seen: set[str] = set()
    for col in (transactions_col, yapily_transactions_col):
        for txn in await col.find(query, projection).to_list(None):
            identity = str(txn.get("transaction_id") or txn.get("_id") or "")
            if (identity and identity in seen) or not _plan_rule_matches(checked, txn):
                continue
            if identity:
                seen.add(identity)
            matches.append(txn)
    return matches


async def source_debits_this_period(
    uid: str, source_account_id: str, rule: dict, start: date, end: date,
    *, doc: dict | None = None, expected_pence: int = 0, rivals: list[dict] | None = None,
) -> float:
    debits = await matching_source_debits_this_period(uid, source_account_id, rule, start, end)
    if rivals and doc is not None:
        me = {"doc": doc, "rule": validate_fill_rule(rule), "expected_pence": expected_pence}
        claimed = []
        for debit in debits:
            day = _as_date(debit.get("date"), date.min)
            live = [r for r in rivals if r.get("start", start) <= day <= r.get("end", end)]
            if any(r.get("goal_priority") and _plan_rule_matches(r["rule"], debit) for r in live):
                continue
            # An existing incoming-payment plan already owns its matched
            # transfer. Do not release a second reserve from its debit leg.
            if any(
                abs(abs(float(credit.get("amount") or 0)) - abs(float(debit.get("amount") or 0))) < .005
                and abs((_as_date(credit.get("date"), date.min) - day).days) <= 1
                for r in live for credit in r.get("legacy_credits", [])
            ):
                continue
            allocation_rivals = [r for r in live if not r.get("goal_priority") and "legacy_credits" not in r]
            if claims_debit(me, allocation_rivals, debit, expected_pence):
                claimed.append(debit)
        debits = claimed
    return round(sum(abs(float(t.get("amount", 0) or 0)) for t in debits), 2)


def _allocation_period_amount(doc: dict, period_end: date) -> int:
    """The authority for a manual allocation's current-period total, in pence."""
    contribution = _period_contribution_pence(doc, period_end)
    if contribution is not None:
        return contribution
    override = _period_override_pence(doc, period_end)
    amount = int(round(float(doc.get("amount_per_period") or 0) * 100))
    return amount if override is None else min(amount, override)


def _source_rule_is_live(doc: dict, start: date, end: date) -> bool:
    if doc.get("active", True) is not True or _tracking_mode(doc.get("tracking_mode")) != "manual":
        return False
    if not doc.get("source_account_id") or not doc.get("fill_rule"):
        return False
    if doc.get("recurrence") == "once":
        once_start = _as_date(doc.get("created_period_start"), start)
        once_end = _as_date(doc.get("created_period_end"), end)
        if end < once_start or start > once_end:
            return False
    return _as_date(doc.get("effective_from"), start) <= end


async def _source_debit_rivals(uid: str, doc: dict, start: date, end: date) -> list[dict] | None:
    """Conservative shared-debit arbitration for new source-rule allocations.

    Goals keep priority. A goal whose source is missing is also a blocker: a
    stale source lookup must leave the allocation reserved, never let it take
    a debit the goal may own. Between allocations we retain the established
    exact-amount then created-order policy from ``claims_debit``.
    """
    try:
        source = str(doc.get("source_account_id") or "")
        allocation_docs = await allocations_col.find({"user_id": uid, "active": True}).to_list(None)
        rivals: list[dict] = []
        for other in allocation_docs:
            if other.get("_id") == doc.get("_id"):
                continue
            if _tracking_mode(other.get("tracking_mode")) == "existing_payment":
                if other.get("source_account_id") not in (None, source):
                    continue
                legacy_start = max(start, _as_date(other.get("effective_from"), start))
                legacy_end = min(end, timeutil.user_today())
                if other.get("recurrence") == "once":
                    legacy_start = max(legacy_start, _as_date(other.get("created_period_start"), start))
                    legacy_end = min(legacy_end, _as_date(other.get("created_period_end"), end))
                if legacy_start <= legacy_end and other.get("fill_account_id"):
                    credits = await matching_fills_this_period(uid, other["fill_account_id"], other.get("match_type"), other.get("match_value", ""), legacy_start, legacy_end)
                    if credits:
                        rivals.append({"doc": other, "legacy_credits": credits})
                continue
            if str(other.get("source_account_id") or "") != source:
                continue
            if not _source_rule_is_live(other, start, end):
                continue
            rule = validate_fill_rule(other.get("fill_rule"))
            if rule:
                claim_start = max(start, _as_date(other.get("effective_from"), start))
                claim_end = end
                period_end = end
                if other.get("recurrence") == "once":
                    claim_start = max(claim_start, _as_date(other.get("created_period_start"), start))
                    claim_end = min(claim_end, _as_date(other.get("created_period_end"), end))
                    period_end = _as_date(other.get("created_period_end"), end)
                rivals.append({"doc": other, "rule": rule, "start": claim_start, "end": claim_end, "expected_pence": _allocation_period_amount(other, period_end)})
        # Goal priority is implemented by a synthetic exact rival for every
        # matching debit. Explicit same-source goals qualify; unknown sources
        # deliberately qualify as a fail-closed fallback.
        goals = await commitments_col.find({"user_id": uid, "status": {"$in": ["active", None]}}).to_list(None)
        for goal in goals:
            if goal.get("paused") is True or not goal.get("fill_rule"):
                continue
            goal_source = goal.get("source_account_id")
            if goal_source not in (None, source):
                continue
            rule = validate_fill_rule(goal.get("fill_rule"))
            if rule:
                rivals.append({"doc": goal, "rule": rule, "expected_pence": 0, "goal_priority": True})
        return rivals
    except Exception:
        logger.exception("allocations: source payment rival lookup failed")
        return None


def _period_override_pence(doc: dict, period_end: date) -> int | None:
    """G217: the per-period override for THIS pay period, in pence, or None.

    `period_overrides` is `{period_end_iso: amount_pence}` and is read only for
    the period being evaluated, so a reduction lapses by itself when the next
    period starts and `amount_per_period` (the recurring amount) never moves.
    """
    raw = (doc.get("period_overrides") or {}).get(period_end.isoformat())
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw < 0:
        return None
    return int(raw)


def _period_contribution_pence(doc: dict, period_end: date) -> int | None:
    """G318's intended total for this period, when one was explicitly saved.

    This deliberately sits alongside the older reduction-only override. The
    contribution is authoritative for its live period and can be above the
    recurring amount; the legacy override remains readable history and takes
    effect again once this contribution lapses.
    """
    entry = goal_contribution.live_entry(
        doc.get("period_contributions"), period_end.isoformat(),
    )
    return entry["contribution_pence"] if entry is not None else None


async def _serialise(doc: dict, start: date, end: date) -> dict:
    amount = float(doc.get("amount_per_period") or 0)
    recurrence = doc.get("recurrence", "every_period")
    tracking_mode = _tracking_mode(doc.get("tracking_mode"))

    # "once" allocations use their OWN fixed boundary (persisted at create
    # time), never the caller's current-period start/end — that's the whole
    # point of the fixed boundary (see module docstring). "every_period"
    # allocations use whatever period the caller is asking about (today's,
    # normally).
    if recurrence == "once":
        c_start = doc.get("created_period_start")
        c_end = doc.get("created_period_end")
        eff_start = c_start.date() if isinstance(c_start, datetime) else (c_start or start)
        eff_end = c_end.date() if isinstance(c_end, datetime) else (c_end or end)
    else:
        eff_start, eff_end = start, end

    completed = _is_completed(doc)

    # effective_from is a FIXED date chosen at creation (defaults to that
    # period's start — see module docstring), independent of which period
    # is being evaluated. Docs written before this field existed (defensive
    # default) behave exactly as if effective_from == eff_start, i.e. the
    # pre-effective_from behaviour, unchanged.
    effective_from = _as_date(doc.get("effective_from"), eff_start)
    window_start = max(eff_start, effective_from)
    window_end = eff_end

    # Pending: the period being evaluated ends before effective_from even
    # begins — the reserve hasn't started yet. Completed takes priority (a
    # finished once-off is never "pending", it's just done).
    pending = (not completed) and effective_from > eff_end

    # `filled_this_period` is always computed truthfully, completed or not —
    # only `remaining` is forced to 0 for completed/pending allocations (the
    # double-count guard: see module docstring).
    if tracking_mode == "manual":
        if doc.get("fill_rule"):
            # Rival reads must fail closed. Releasing a reserve on incomplete
            # arbitration would make the next safe-to-spend figure unsafe.
            rivals = await _source_debit_rivals(doc["user_id"], doc, window_start, window_end)
            if rivals is None:
                filled = 0.0
            else:
                expected = _allocation_period_amount(doc, eff_end)
                try:
                    filled = await source_debits_this_period(
                        doc["user_id"], str(doc.get("source_account_id") or ""),
                        doc.get("fill_rule"), window_start, window_end,
                        doc=doc, expected_pence=expected, rivals=rivals,
                    )
                except Exception:
                    logger.exception("allocations: source payment lookup failed")
                    filled = 0.0
        else:
            filled = 0.0
    else:
        filled = await filled_this_period(
            doc["user_id"], doc["fill_account_id"],
            doc.get("match_type"), doc.get("match_value", ""),
            window_start, window_end,
        )
    contribution_pence = _period_contribution_pence(doc, eff_end)
    override_pence = _period_override_pence(doc, eff_end)
    # A reduction only: if the recurring amount was lowered below an older
    # this-period override, the lower recurring amount wins.
    legacy_period_amount = (
        amount if override_pence is None else min(round(override_pence / 100, 2), amount)
    )
    period_amount = contribution_pence / 100 if contribution_pence is not None else legacy_period_amount
    remaining = 0.0 if (completed or pending) else round(max(0.0, period_amount - filled), 2)
    current_contribution = None
    if contribution_pence is not None and not completed and not pending:
        current_contribution = {
            "period_start": eff_start.isoformat(),
            "period_end": eff_end.isoformat(),
            "requested_contribution": contribution_pence / 100,
            "contribution": contribution_pence / 100,
            "reserved": remaining,
            "matched_this_period": round(filled, 2),
            "next_contribution": amount,
            "unchanged": True,
        }
    return {
        "id":                  str(doc["_id"]),
        "name":                doc.get("name"),
        "amount_per_period":   amount,
        "tracking_mode":       tracking_mode,
        **({"category_tracking": doc["category_tracking"]} if doc.get("category_tracking") else {}),
        **({"destination_account_id": doc["destination_account_id"]} if doc.get("destination_account_id") else {}),
        # G217: what THIS pay period asks for. Equals amount_per_period unless
        # the user reduced this period only (period_override, in pounds).
        "period_amount":       period_amount,
        "period_override":     None if override_pence is None else legacy_period_amount,
        "current_period_contribution": current_contribution,
        "fill_account_id":     doc.get("fill_account_id"),
        "source_account_id":   doc.get("source_account_id"),
        **({"fill_rule": doc["fill_rule"]} if tracking_mode == "manual" and "fill_rule" in doc else {}),
        # G350: whether the field is stored at all, so a deliberate null
        # ("Not set") is told apart from a legacy plan that never had one.
        "source_set":          "source_account_id" in doc,
        "match_type":          doc.get("match_type"),
        "match_value":         doc.get("match_value"),
        "fill_display_name":   doc.get("fill_display_name"),
        "effective_from":      effective_from.isoformat(),
        "recurrence":          recurrence,
        "completed":           completed,
        "pending":             pending,
        "active":              bool(doc.get("active", True)),
        "filled_this_period":  filled,
        "remaining":           remaining,
        "period_start":        eff_start.isoformat(),
        "period_end":          eff_end.isoformat(),
        # Penny Agent Mode v1 origin badge (owner decision, 2026-08-30):
        # "penny" when this allocation was created via a Penny proposal
        # (app.routers.can_i's execute_proposal stamps it right after
        # POST /allocations returns), absent/None for an ordinary
        # AllocationSheet save.
        "created_via":         doc.get("created_via"),
    }


async def _list_enriched(uid: str, *, active_only: bool) -> list[dict]:
    q = {"user_id": uid, "active": True} if active_only else {"user_id": uid}
    docs = await allocations_col.find(q).to_list(None)
    if not docs:
        return []
    cfg = await _pay_cfg(uid)
    start, end = get_pay_period_for_date(timeutil.user_today(), cfg)
    return [await _serialise(doc, start, end) for doc in docs]


async def list_active_allocations(uid: str) -> list[dict]:
    """Enriched active allocations — attached live to GET /cashflow (see
    analytics.get_cashflow) so a mid-period fill or a newly created
    allocation is reflected on the next request without a cache rebuild."""
    return await _list_enriched(uid, active_only=True)


async def total_reserved_remaining(uid: str) -> tuple[float, int]:
    """(sum of `remaining` across ACTIVE allocations this pay period, count).

    Called by analytics.compute_safe_to_spend to reserve unfilled envelope
    money before the verdict is derived — see the double-count guard note
    in this module's docstring for why `remaining`, not `amount_per_period`,
    is what gets subtracted.
    """
    items = await list_active_allocations(uid)
    if not items:
        return 0.0, 0
    return round(sum(i["remaining"] for i in items), 2), len(items)


async def _get_owned(uid: str, allocation_id: str) -> dict:
    try:
        oid = ObjectId(allocation_id)
    except (InvalidId, TypeError):
        raise HTTPException(404, "Allocation not found")
    doc = await allocations_col.find_one({"_id": oid, "user_id": uid})
    if not doc:
        raise HTTPException(404, "Allocation not found")
    return doc


def _contribution_snapshot(doc: dict) -> dict:
    """Every financial input to an allocation contribution, for write CAS."""
    fields = (
        "amount_per_period", "active", "recurrence", "effective_from",
        "created_period_start", "created_period_end", "tracking_mode",
        "fill_account_id", "match_type", "match_value", "source_account_id",
        "source_unset", "category_tracking", "destination_account_id",
        "fill_rule",
        "period_overrides", "period_contributions",
    )
    return source_link_snapshot(doc, *fields)


async def _contribution_preview(doc: dict, uid: str, contribution_pence: int) -> tuple[dict, dict, date, date, dict]:
    """Build the current-period contribution preview from the canonical read."""
    if doc.get("active", True) is not True or doc.get("recurrence", "every_period") != "every_period":
        raise HTTPException(409, "This set-aside cannot take a contribution this period")
    cfg = await _pay_cfg(uid)
    start, end = get_pay_period_for_date(timeutil.user_today(), cfg)
    serial = await _serialise(doc, start, end)
    effective_from = date.fromisoformat(serial["effective_from"])
    if serial["completed"] or serial["pending"] or effective_from > timeutil.user_today():
        raise HTTPException(409, "This set-aside is not active for this period")
    matched_pence = int(round(float(serial["filled_this_period"]) * 100))
    requested = contribution_pence / 100
    contribution = requested
    reserved = round(max(0, contribution - matched_pence / 100), 2)
    preview = {
        "period_start": serial["period_start"],
        "period_end": serial["period_end"],
        "requested_contribution": requested,
        "contribution": contribution,
        "reserved": reserved,
        "matched_this_period": matched_pence / 100,
        "next_contribution": float(doc.get("amount_per_period") or 0),
        # The initial recurring total is already canonical too. Do not create
        # empty contribution history merely because someone confirms it.
        "unchanged": int(round(float(serial["period_amount"]) * 100)) == contribution_pence,
    }
    preview["preview_token"] = goal_contribution.preview_token(doc, cfg, preview)
    return preview, serial, start, end, cfg


async def _conflicts(uid: str, fill_account_id: str, match_type: str, match_value: str, *, exclude_id=None) -> bool:
    """True if an ACTIVE, NOT-YET-COMPLETED allocation already claims this
    (account, match_type, match_value) rule. One envelope per rule keeps the
    maths legible (owner decision) — two envelopes fed by different rules on
    the same busy account are legitimate. A COMPLETED "once" allocation is
    retired and does NOT block a new allocation reusing its rule — fetch
    full docs (not just an existence check) so completion can be evaluated
    per-candidate."""
    q: dict = {
        "user_id": uid,
        "fill_account_id": fill_account_id,
        "match_type": match_type,
        "match_value": match_value,
        "active": True,
    }
    if exclude_id is not None:
        q["_id"] = {"$ne": exclude_id}
    candidates = await allocations_col.find(q).to_list(None)
    return any(not _is_completed(d) for d in candidates)


# ── Endpoints ────────────────────────────────────────────────────────────────

@router.get("/allocations")
async def list_allocations(user: dict = Depends(current_user)):
    uid = user["email"]
    items = await _list_enriched(uid, active_only=False)
    items.sort(key=lambda i: (0 if i["active"] else 1, (i["name"] or "").lower()))
    return {"items": items}


@router.get("/account-plans")
async def list_account_plans(user: dict = Depends(current_user)):
    """Compact, read-only account-plan rows for the upcoming-money surface.

    This intentionally avoids commitments.list_commitments and cashflow: both
    calculate broader feasibility views and would make this simple plan read
    recursive and unnecessarily expensive.
    """
    from app.routers import commitments
    from app.services.companion import _direct_fill_leg_source

    uid = user["email"]
    account_map = await owned_account_map(uid)
    cfg = await _pay_cfg(uid)
    start, end = get_pay_period_for_date(timeutil.user_today(), cfg)
    allocation_docs = await allocations_col.find({"user_id": uid}).to_list(None)
    items: list[dict] = []

    for doc in allocation_docs:
        serial = await _serialise(doc, start, end)
        if _tracking_mode(doc.get("tracking_mode")) == "manual":
            destination_id = doc.get("destination_account_id") or next(iter((doc.get("category_tracking") or {}).get("destination_account_ids") or []), None)
            destination_ids = {destination_id} if destination_id in account_map else set()
            source_id, basis = chosen_source(doc, account_map, destination_ids)
            items.append({
                "id": f"allocation:{doc['_id']}",
                "record_id": str(doc["_id"]),
                "kind": "allocation",
                "name": doc.get("name"),
                "destination": account_label(account_map[destination_id]) if destination_ids else "Kept in paying account",
                "destination_account_ids": sorted(destination_ids),
                "source_account_id": source_id,
                "source_basis": basis,
                "inferred": False,
                "source_account_name": account_label(account_map.get(source_id)) if source_id else None,
                "period_amount": serial.get("period_amount", serial["amount_per_period"]),
                "filled_amount": serial["filled_this_period"],
                "remaining": serial["remaining"],
                "active": bool(serial["active"]) and not serial["completed"] and not serial["pending"],
            })
            continue
        destination_id = str(doc.get("fill_account_id") or "")
        source_id, basis = chosen_source(doc, account_map, {destination_id})
        if basis == "legacy":
            try:
                fill_start = date.fromisoformat(serial["period_start"])
                fill_end = date.fromisoformat(serial["period_end"])
                fill_start = max(fill_start, _as_date(doc.get("effective_from"), fill_start))
                inferred = await _direct_fill_leg_source(
                    uid, destination_id, doc.get("match_type"),
                    doc.get("match_value", ""), fill_start, fill_end,
                    eligible_source_account_map(account_map, {destination_id}),
                )
                if inferred:
                    try:
                        source_id = validate_source_account(
                            inferred, account_map, {destination_id},
                        )
                        basis = "recent-transfers" if source_id else "unknown"
                    except HTTPException:
                        basis = "unknown"
            except Exception:
                # One ambiguous or malformed historical fill must not hide
                # the rest of the account-plan list.
                logger.exception("Could not infer allocation plan source %s", doc.get("_id"))
                basis = "unknown"
            if basis == "legacy":
                basis = "unknown"
        items.append({
            "id": f"allocation:{doc['_id']}",
            "record_id": str(doc["_id"]),
            "kind": "allocation",
            "name": doc.get("name"),
            "destination": account_label(account_map.get(destination_id), serial.get("fill_display_name") or ""),
            "destination_account_ids": [destination_id] if destination_id else [],
            "source_account_id": source_id,
            "source_basis": basis,
            "inferred": basis == "recent-transfers",
            "source_account_name": account_label(account_map.get(source_id)) if source_id else None,
            "period_amount": serial.get("period_amount", serial["amount_per_period"]),
            "filled_amount": serial["filled_this_period"],
            "remaining": serial["remaining"],
            "active": bool(serial["active"]) and not serial["completed"] and not serial["pending"],
        })

    goal_docs = await commitments_col.find(
        {
            "user_id": uid,
            "$or": [
                {"status": "active"},
                {"status": {"$exists": False}},
            ],
        }
    ).to_list(None)
    # Goal maths failures are deliberately request failures. An invented
    # amount would be worse than letting the UI say this plan is unavailable.
    # Supplying every referenced id prevents the ledger from looking up an
    # old/unowned pot by id. Unknown or unreadable historical pots fail the
    # read rather than being silently treated as zero.
    balances = {}
    for doc in goal_docs:
        for pot in commitments._doc_pots(doc):
            aid = str(pot["account_id"])
            account = account_map.get(aid)
            if account is None:
                raise HTTPException(503, "Account plan unavailable")
            balance = owned_plan_balance(account)
            if balance is None:
                raise HTTPException(503, "Account plan unavailable")
            balances[aid] = balance
    ledger = await commitments.compute_pot_ledger(uid, docs=goal_docs, balances=balances)
    today = timeutil.user_today()
    from app.services.account_plan_sources import needs_inference
    from app.services.companion import infer_plan_sources_batch
    wanted = {
        str(d["_id"]): sorted({str(p["account_id"]) for p in commitments._doc_pots(d)})
        for d in goal_docs
        if needs_inference(d, {str(p["account_id"]) for p in commitments._doc_pots(d)})
    }
    prefetched: dict = {}
    if wanted:
        try:
            prefetched = await infer_plan_sources_batch(uid, wanted, account_map)
        except Exception:
            logger.exception("Could not infer goal plan sources")
    for doc in goal_docs:
        pots = commitments._doc_pots(doc)
        destination_ids = [str(p["account_id"]) for p in pots]
        # G230: goals infer their paying account from recent transfers into
        # the sink pot(s), like set-asides; an explicit "Not set" stays pooled.
        source_id, inferred = await resolve_goal_source(
            uid, doc, account_map, set(destination_ids), prefetched=prefetched,
        )
        basis = "recent-transfers" if inferred else ("chosen" if source_id else "unknown")
        slice_info = await commitments._pot_progress_and_slice(doc, cfg, ledger, today)
        labels = [account_label(account_map.get(aid), "Funding account") for aid in destination_ids]
        if doc.get("plan_kind") == "card_repayment":
            # G475: the repayment goes to the card, never to a savings pot.
            labels = [account_label(account_map.get(str(doc.get("card_account_id"))), "Card")]
        items.append({
            "id": f"goal:{doc['_id']}",
            "record_id": str(doc["_id"]),
            "kind": "goal",
            # G475: a card repayment plan keeps the plan machinery of a goal
            # (source, reserve, tracking) but is not a goal in the words and icon.
            **({"plan_kind": "card_repayment", "card_account_id": str(doc.get("card_account_id") or "")}
               if doc.get("plan_kind") == "card_repayment" else {}),
            "name": doc.get("name"),
            "destination": ", ".join(labels) if labels else "No funding pot",
            "destination_account_ids": destination_ids,
            "source_account_id": source_id,
            "source_basis": basis,
            "inferred": inferred,
            "source_account_name": account_label(account_map.get(source_id)) if source_id else None,
            # G256: with a fill rule, the period amount is the slice due, the
            # filled amount what the matched outgoing transfer(s) covered and
            # the remainder what is still reserved. Without one: as before.
            # Manual intent can exceed the remaining target. The gross raw
            # expectation stays stable for debit ownership, while the display
            # total reconciles matched money plus the capped goal reservation.
            # G465: for a scheduled goal `fulfilment.expected_pence` is capped
            # at paid this period + remaining to goal, so planned = matched +
            # reserved near the end of a goal (the reserve itself is computed
            # from the uncapped schedule amount in commitments.py).
            "period_amount": (slice_info["current_period_contribution"]["contribution"]
                              if slice_info.get("current_period_contribution") else
                              slice_info["fulfilment"]["expected_pence"] / 100
                              if slice_info.get("fulfilment") else slice_info["per_period_slice"]),
            "filled_amount": (slice_info["fulfilment"]["matched_pence"] / 100
                              if slice_info.get("fulfilment") else None),
            "remaining": slice_info["per_period_slice"],
            "fulfilment": slice_info.get("fulfilment"),
            **commitments._paid_fields(slice_info.get("fulfilment")),
            "active": doc.get("status", "active") == "active",
        })
    return {"items": items}


@router.get("/allocations/fill-candidates")
async def fill_candidates(account_id: str = Query(...), user: dict = Depends(current_user)):
    """Recent (90d) CREDIT transaction series on `account_id`, grouped by
    `series_key()`, most-recent-first — powers the "which payment fills it?"
    picker step in AllocationSheet. The frontend turns a picked candidate
    into a `description_contains` rule (its `display_name`, cleaned, becomes
    `match_value`). User-scoped, own accounts only."""
    uid = user["email"]
    account_id = str(account_id or "").strip()
    if not account_id:
        raise HTTPException(400, "account_id required")
    if not await _account_owned(uid, account_id):
        raise HTTPException(400, "account not found")

    cutoff = datetime.now() - timedelta(days=_FILL_CANDIDATES_WINDOW_DAYS)
    q = {
        "user_id": uid,
        "account_id": account_id,
        "transaction_type": "credit",
        "date": {"$gte": cutoff},
    }
    proj = {"amount": 1, "merchant_name": 1, "description": 1, "date": 1}
    txns = []
    for col in (transactions_col, yapily_transactions_col):
        txns += await col.find(q, proj).to_list(None)

    groups: dict[str, list[dict]] = defaultdict(list)
    for t in txns:
        groups[series_key(t)].append(t)

    candidates = []
    for key, members in groups.items():
        members.sort(key=lambda t: t["date"], reverse=True)
        latest = members[0]
        candidates.append({
            "series_key":        key,
            "display_name":      _txn_display_name(latest) or key,
            "merchant_label":    clean_name((latest.get("merchant_name") or "").strip()) or None,  # F41: cleaned merchant name only (MCP)
            "last_amount":       round(abs(float(latest.get("amount", 0) or 0)), 2),
            "last_date":         (latest["date"].date() if isinstance(latest["date"], datetime) else latest["date"]).isoformat(),
            "occurrences_90d":   len(members),
        })
    candidates.sort(key=lambda c: c["last_date"], reverse=True)
    return {"items": candidates}


@router.post("/allocations")
async def create_allocation(body: dict, user: dict = Depends(current_user)):
    uid = user["email"]
    name = _validate_name(body.get("name"))
    amount = _validate_amount(body.get("amount_per_period"))
    tracking_mode = _tracking_mode(body.get("tracking_mode"))
    if tracking_mode != "manual" and body.get("fill_rule") is not None:
        raise HTTPException(400, "Source payment tracking requires a manual set-aside.")
    if tracking_mode != "manual" and body.get("category_tracking"):
        raise HTTPException(400, "Choose payment tracking or category tracking, not both.")
    if body.get("category_tracking") and body.get("fill_rule"):
        raise HTTPException(400, "Choose payment tracking or category tracking, not both.")
    recurrence = _validate_recurrence(body.get("recurrence"))
    cfg = await _pay_cfg(uid)
    start, end = get_pay_period_for_date(timeutil.user_today(), cfg)
    effective_from = _validate_effective_from(body.get("effective_from"), start)
    if tracking_mode == "manual":
        sources = await owned_account_map(uid)
        source_id = validate_source_account(body.get("source_account_id"), sources, set())
        if source_id is None:
            raise HTTPException(400, "source_account_id required for manual tracking")
        tracking = await _category_tracking(body.get("category_tracking"), uid, source_id, sources)
        # Presence is significant: null clears/omits tracking, while a blank
        # object is an invalid rule and must not quietly become Not tracking.
        rule = validate_fill_rule(body.get("fill_rule")) if "fill_rule" in body else None
        tracking_destination = next(iter((tracking or {}).get("destination_account_ids") or []), None)
        destination = _manual_destination(body.get("destination_account_id", tracking_destination), source_id, sources)
        if tracking and set(tracking.get("destination_account_ids") or []) != ({destination} if destination else set()):
            raise HTTPException(400, "Category tracking must use the selected receiving account.")
        doc = {
            "user_id": uid, "name": name, "amount_per_period": amount,
            "tracking_mode": "manual", "fill_account_id": "",
            "match_type": "description_contains", "match_value": "", "fill_display_name": "",
            "source_account_id": source_id,
            "effective_from": datetime(effective_from.year, effective_from.month, effective_from.day),
            "recurrence": recurrence, "active": True, "created_at": datetime.now(timezone.utc),  # naive-ok: persisted UTC audit timestamp, not a calendar reading
            **({"category_tracking": tracking} if tracking else {}),
            **({"fill_rule": rule} if rule else {}),
            **({"destination_account_id": destination} if destination else {}),
        }
        if recurrence == "once":
            doc["created_period_start"] = datetime(start.year, start.month, start.day)
            doc["created_period_end"] = datetime(end.year, end.month, end.day, 23, 59, 59)
        result = await allocations_col.insert_one(doc)
        doc["_id"] = result.inserted_id
        await response_cache.ainvalidate(uid)
        return await _serialise(doc, start, end)

    fill_account_id = str(body.get("fill_account_id") or "").strip()
    if not fill_account_id:
        raise HTTPException(400, "fill_account_id required")
    match_type = _validate_match_type(body.get("match_type"))
    match_value = _validate_match_value(body.get("match_value"))
    fill_display_name = _validate_display_name(body.get("fill_display_name"), match_value)
    if not await _account_owned(uid, fill_account_id):
        raise HTTPException(400, "fill account not found")
    if await _conflicts(uid, fill_account_id, match_type, match_value):
        raise HTTPException(400, "an active allocation already fills from this payment")

    doc = {
        "user_id":            uid,
        "name":               name,
        "amount_per_period":  amount,
        "tracking_mode":      "existing_payment",
        "fill_account_id":    fill_account_id,
        "match_type":         match_type,
        "match_value":        match_value,
        "fill_display_name":  fill_display_name,
        "effective_from":     datetime(effective_from.year, effective_from.month, effective_from.day),
        "recurrence":         recurrence,
        "active":             True,
        # New plans persist null on omission: this is an intentional opt-out
        # from inferred source suggestions. Only pre-G176 docs lack the key.
        "source_account_id":   None,
        "created_at":         datetime.now(timezone.utc),
    }
    if "source_account_id" in body:
        sources = await owned_account_map(uid)
        doc["source_account_id"] = validate_source_account(
            body.get("source_account_id"), sources, {fill_account_id},
        )
    if recurrence == "once":
        # The fixed boundary — see module docstring. Persisted once, at
        # creation, and never re-derived.
        doc["created_period_start"] = datetime(start.year, start.month, start.day)
        doc["created_period_end"]   = datetime(end.year, end.month, end.day, 23, 59, 59)

    result = await allocations_col.insert_one(doc)
    doc["_id"] = result.inserted_id

    await response_cache.ainvalidate(uid)  # subsequent reads must see the write
    return await _serialise(doc, start, end)


@router.patch("/allocations/{allocation_id}")
async def update_allocation(
    allocation_id: str, body: dict, user: dict = Depends(current_user)
):
    uid = user["email"]
    doc = await _get_owned(uid, allocation_id)
    current_mode = _tracking_mode(doc.get("tracking_mode"))
    target_mode = _tracking_mode(body.get("tracking_mode", current_mode))
    if target_mode != "manual" and body.get("fill_rule") is not None:
        raise HTTPException(400, "Source payment tracking requires a manual set-aside.")
    if target_mode != "manual" and body.get("category_tracking"):
        raise HTTPException(400, "Choose payment tracking or category tracking, not both.")
    if body.get("category_tracking") and body.get("fill_rule"):
        raise HTTPException(400, "Choose payment tracking or category tracking, not both.")
    update_filter = {"_id": doc["_id"], "user_id": uid}
    if target_mode == "manual" or "source_account_id" in body or "fill_account_id" in body or "category_tracking" in body or "fill_rule" in body or "destination_account_id" in body:
        update_filter.update(source_link_snapshot(doc, "source_account_id", "fill_account_id", "category_tracking", "destination_account_id", "fill_rule"))

    updates: dict = {}
    if "name" in body:
        updates["name"] = _validate_name(body.get("name"))
    if "amount_per_period" in body:
        updates["amount_per_period"] = _validate_amount(body.get("amount_per_period"))
    if target_mode == "manual":
        # A source-only reserve cannot retain a stale payment rule or a fake
        # destination. Revalidate its source on every manual-mode write.
        sources = await owned_account_map(uid)
        source_id = validate_source_account(
            body.get("source_account_id", doc.get("source_account_id")), sources, set(),
        )
        if source_id is None:
            raise HTTPException(400, "source_account_id required for manual tracking")
        route_changed = (
            source_id != doc.get("source_account_id")
            or ("destination_account_id" in body and body.get("destination_account_id") != doc.get("destination_account_id"))
        )
        if "destination_account_id" in body or doc.get("destination_account_id"):
            updates["destination_account_id"] = _manual_destination(body.get("destination_account_id", doc.get("destination_account_id")), source_id, sources)
        updates.update({
            "tracking_mode": "manual", "fill_account_id": "",
            "match_type": "description_contains", "match_value": "", "fill_display_name": "",
            "source_account_id": source_id,
        })
        if "category_tracking" in body:
            updates["category_tracking"] = await _category_tracking(body["category_tracking"], uid, source_id, sources)
            # Category evidence and an exact payment rule must never both
            # release the same source reserve. A category selection is an
            # explicit replacement for the prior payment selection.
            if "fill_rule" not in body:
                updates["fill_rule"] = None
        elif route_changed:
            updates["category_tracking"] = None
        if "fill_rule" in body:
            rule = validate_fill_rule(body.get("fill_rule"))
            if rule and updates.get("category_tracking", doc.get("category_tracking")):
                raise HTTPException(400, "Choose payment tracking or category tracking, not both.")
            updates["fill_rule"] = rule
        elif route_changed:
            updates["fill_rule"] = None
        effective_tracking = updates.get("category_tracking", doc.get("category_tracking"))
        effective_destination = updates.get("destination_account_id", doc.get("destination_account_id"))
        if effective_tracking and "category_tracking" in body:
            tracked_destinations = effective_tracking.get("destination_account_ids") or []
            if "destination_account_id" not in body and not effective_destination:
                effective_destination = next(iter(tracked_destinations), None)
                if effective_destination:
                    updates["destination_account_id"] = _manual_destination(effective_destination, source_id, sources)
            if set(tracked_destinations) != ({effective_destination} if effective_destination else set()):
                raise HTTPException(400, "Category tracking must use the selected receiving account.")
    elif "tracking_mode" in body:
        updates["tracking_mode"] = "existing_payment"
        updates["category_tracking"] = None
        updates["fill_rule"] = None
        if doc.get("destination_account_id"):
            updates["destination_account_id"] = None
    if target_mode == "existing_payment" and "fill_account_id" in body:
        fid = str(body.get("fill_account_id") or "").strip()
        if not fid:
            raise HTTPException(400, "fill_account_id required")
        if not await _account_owned(uid, fid):
            raise HTTPException(400, "fill account not found")
        updates["fill_account_id"] = fid
    if target_mode == "existing_payment" and "source_account_id" in body:
        sources = await owned_account_map(uid)
        destination = str(updates.get("fill_account_id", doc.get("fill_account_id")) or "")
        updates["source_account_id"] = validate_source_account(
            body.get("source_account_id"), sources, {destination},
        )
    elif target_mode == "existing_payment" and "fill_account_id" in updates and doc.get("source_account_id") == updates["fill_account_id"]:
        # Keep the persisted invariant when a destination is re-linked.
        updates["source_account_id"] = None
    if target_mode == "existing_payment" and "match_type" in body:
        updates["match_type"] = _validate_match_type(body.get("match_type"))
    if target_mode == "existing_payment" and "match_value" in body:
        updates["match_value"] = _validate_match_value(body.get("match_value"))
    if target_mode == "existing_payment" and "fill_display_name" in body:
        fallback = updates.get("match_value", doc.get("match_value", ""))
        updates["fill_display_name"] = _validate_display_name(body.get("fill_display_name"), fallback)
    if "effective_from" in body:
        cfg = await _pay_cfg(uid)
        cur_start, _cur_end = get_pay_period_for_date(timeutil.user_today(), cfg)
        ef = _validate_effective_from(body.get("effective_from"), cur_start)
        updates["effective_from"] = datetime(ef.year, ef.month, ef.day)
    if "active" in body:
        updates["active"] = bool(body.get("active"))
    if "recurrence" in body:
        new_recurrence = _validate_recurrence(body.get("recurrence"))
        updates["recurrence"] = new_recurrence
        prev_recurrence = doc.get("recurrence", "every_period")
        # Switching every_period -> once (allowed): fix the boundary to the
        # CURRENT pay period, exactly as create_allocation would. Switching
        # once -> every_period (also allowed, e.g. reviving a completed
        # once-off into a recurring one) needs no boundary — every_period
        # ignores created_period_start/end entirely (see _serialise).
        if new_recurrence == "once" and prev_recurrence != "once":
            cfg = await _pay_cfg(uid)
            start, end = get_pay_period_for_date(timeutil.user_today(), cfg)
            updates["created_period_start"] = datetime(start.year, start.month, start.day)
            updates["created_period_end"]   = datetime(end.year, end.month, end.day, 23, 59, 59)

    if not updates:
        raise HTTPException(400, "no recognised fields to update")

    # A changed recurring amount starts a fresh ordinary contribution for this
    # period. Do it atomically with the edit so an old manual total cannot be
    # mistaken for the new cadence; an unchanged edit leaves the intent alone.
    contribution_unset: dict[str, str] = {}
    contribution_schedule_changed = (
        ("amount_per_period" in updates and updates["amount_per_period"] != float(doc.get("amount_per_period") or 0))
        or ("recurrence" in updates and updates["recurrence"] != doc.get("recurrence", "every_period"))
        or ("effective_from" in updates and updates["effective_from"] != doc.get("effective_from"))
    )
    if contribution_schedule_changed:
        cfg = await _pay_cfg(uid)
        _start, live_end = get_pay_period_for_date(timeutil.user_today(), cfg)
        live_key = live_end.isoformat()
        # Guard the absent case too: a contribution saved after this edit
        # started must make the amount edit retry, rather than survive unseen.
        update_filter.update(_contribution_snapshot(doc))
        if _period_contribution_pence(doc, live_end) is not None:
            contribution_unset[f"period_contributions.{live_key}"] = ""
            # A manual choice superseded this older coaching reduction. Do
            # not revive that hidden amount when ending the manual choice.
            if _period_override_pence(doc, live_end) is not None:
                contribution_unset[f"period_overrides.{live_key}"] = ""

    if target_mode == "existing_payment":
        # A manual record deliberately has blank payment-tracking fields.
        # Switching back therefore requires a complete valid rule in this
        # request rather than allowing a stale or fabricated matcher.
        eff_fill = updates.get("fill_account_id", doc.get("fill_account_id"))
        eff_type = updates.get("match_type", doc.get("match_type"))
        eff_value = updates.get("match_value", doc.get("match_value"))
        if not eff_fill:
            raise HTTPException(400, "fill_account_id required for existing_payment tracking")
        if not await _account_owned(uid, eff_fill):
            raise HTTPException(400, "fill account not found")
        _validate_match_type(eff_type)
        _validate_match_value(eff_value)

    # Re-check the one-active-allocation-per-rule rule whenever the
    # effective (fill_account_id, match_type, match_value, active,
    # recurrence) tuple changes — covers re-linking to a rule another active
    # allocation already claims, reactivating onto one that gained a
    # claimant meanwhile, and reviving a completed once-off into a
    # perpetual every_period allocation that could now collide with a
    # sibling on the same rule.
    eff_fill        = updates.get("fill_account_id", doc.get("fill_account_id"))
    eff_match_type  = updates.get("match_type", doc.get("match_type"))
    eff_match_value = updates.get("match_value", doc.get("match_value"))
    eff_active      = updates.get("active", doc.get("active", True))
    if target_mode == "existing_payment" and eff_active and (
        "fill_account_id" in updates or "match_type" in updates or "match_value" in updates
        or "active" in updates or "recurrence" in updates
    ):
        if await _conflicts(uid, eff_fill, eff_match_type, eff_match_value, exclude_id=doc["_id"]):
            raise HTTPException(400, "an active allocation already fills from this payment")

    update = {"$set": updates}
    if contribution_unset:
        update["$unset"] = contribution_unset
    result = await allocations_col.update_one(update_filter, update)
    if result.matched_count == 0:
        raise HTTPException(409, "Allocation changed while you were editing. Refresh and try again.")
    doc.update(updates)
    for path in contribution_unset:
        history, live_key = path.split(".", 1)
        doc[history] = {
            key: value for key, value in (doc.get(history) or {}).items()
            if key != live_key
        }

    await response_cache.ainvalidate(uid)
    cfg = await _pay_cfg(uid)
    start, end = get_pay_period_for_date(timeutil.user_today(), cfg)
    return await _serialise(doc, start, end)


def _validate_contribution_pence(raw) -> int:
    try:
        return goal_contribution.validate_pence(raw)
    except ValueError:
        raise HTTPException(422, goal_contribution.INVALID_AMOUNT)


@router.get("/allocations/{allocation_id}/contribution-preview")
async def preview_allocation_contribution(
    allocation_id: str,
    contribution_pence: int = Query(...),
    user: dict = Depends(current_user),
):
    """Show exactly what an intended current-period set-aside reserves.

    This does not move money, mark a payment filled, or alter the recurring
    amount. It is a required confirmation step before the corresponding PUT.
    """
    uid = user["email"]
    doc = await _get_owned(uid, allocation_id)
    pence = _validate_contribution_pence(contribution_pence)
    preview, _serial, _start, _end, _cfg = await _contribution_preview(doc, uid, pence)
    return preview


@router.put("/allocations/{allocation_id}/contribution")
async def set_allocation_contribution(
    allocation_id: str, body: dict, user: dict = Depends(current_user),
):
    """Save an intended total for the live pay period after preview review."""
    uid = user["email"]
    pence = _validate_contribution_pence(body.get("contribution_pence"))
    doc = await _get_owned(uid, allocation_id)
    preview, serial, start, end, cfg = await _contribution_preview(doc, uid, pence)
    if body.get("period_end") != preview["period_end"] or body.get("preview_token") != preview["preview_token"]:
        raise HTTPException(409, "Allocation changed while you were editing. Refresh and try again.")

    # A repeated confirmation of the already-saved total is deliberately a
    # read: keep history/cache untouched and return the current canonical row.
    if preview["unchanged"]:
        return serial

    # The user can change their pay cadence while reviewing. Re-read both the
    # full config and today's period immediately before the write so an intent
    # cannot be attached to a period that is no longer live.
    write_cfg = await _pay_cfg(uid)
    write_start, write_end = get_pay_period_for_date(timeutil.user_today(), write_cfg)
    if write_cfg != cfg or (write_start, write_end) != (start, end):
        raise HTTPException(409, "Allocation changed while you were editing. Refresh and try again.")

    live_key = end.isoformat()
    update_filter = {"_id": doc["_id"], "user_id": uid}
    update_filter.update(_contribution_snapshot(doc))
    set_doc = {f"period_contributions.{live_key}": {"contribution_pence": pence}}
    stale = {
        f"period_contributions.{key}": ""
        for key in (doc.get("period_contributions") or {}) if key < live_key
    }
    update: dict = {"$set": set_doc}
    if stale:
        update["$unset"] = stale
    result = await allocations_col.update_one(update_filter, update)
    if result.matched_count == 0:
        raise HTTPException(409, "Allocation changed while you were editing. Refresh and try again.")
    contributions = {
        key: value for key, value in (doc.get("period_contributions") or {}).items()
        if key >= live_key
    }
    contributions[live_key] = {"contribution_pence": pence}
    doc["period_contributions"] = contributions
    await response_cache.ainvalidate(uid)
    return await _serialise(doc, start, end)


def _validate_period_amount(raw, recurring: float) -> float:
    """A one-period amount may be 0 (skip this period) but never above the
    allocation's recurring amount: this is a reduction, not a top-up (422)."""
    try:
        amount = float(raw)
    except (TypeError, ValueError):
        raise HTTPException(400, "amount must be a number")
    if not (0 <= amount <= _MAX_AMOUNT) or amount != amount:
        raise HTTPException(400, f"amount must be between 0 and {_MAX_AMOUNT}")
    amount = round(amount, 2)
    if amount > round(float(recurring or 0), 2):
        raise HTTPException(422, "A one-period amount cannot be more than the recurring amount")
    return amount


@router.put("/allocations/{allocation_id}/period-override")
async def set_period_override(allocation_id: str, body: dict, user: dict = Depends(current_user)):
    """G217: change what this allocation asks for in the CURRENT pay period only.

    Stores `period_overrides[period_end] = pence`. Every reader (the reserve in
    Safe to Spend, `remaining`, the account sheet, the cover plan) already goes
    through `_serialise`, so they all follow. The recurring `amount_per_period`
    is untouched and the override lapses when the next period starts.
    """
    uid = user["email"]
    doc = await _get_owned(uid, allocation_id)
    amount = _validate_period_amount(body.get("amount"), doc.get("amount_per_period"))
    cfg = await _pay_cfg(uid)
    start, end = get_pay_period_for_date(timeutil.user_today(), cfg)
    serial = await _serialise(doc, start, end)
    period_end = date.fromisoformat(serial["period_end"])
    if _period_contribution_pence(doc, period_end) is not None:
        raise HTTPException(409, "Change this period from your plan")
    # Write only the live key and prune stale (earlier-period) keys; never
    # replace the whole map from a possibly stale read.
    live_key = period_end.isoformat()
    update: dict = {"$set": {f"period_overrides.{live_key}": int(round(amount * 100))}}
    stale = {f"period_overrides.{k}": "" for k in (doc.get("period_overrides") or {}) if k < live_key}
    if stale:
        update["$unset"] = stale
    update_filter = {"_id": doc["_id"], "user_id": uid}
    update_filter.update(_contribution_snapshot(doc))
    result = await allocations_col.update_one(update_filter, update)
    if result.matched_count == 0:
        raise HTTPException(409, "Allocation changed while you were editing. Refresh and try again.")
    overrides = dict(doc.get("period_overrides") or {})
    overrides = {k: v for k, v in overrides.items() if k >= live_key}
    overrides[live_key] = int(round(amount * 100))
    doc["period_overrides"] = overrides
    await response_cache.ainvalidate(uid)
    return await _serialise(doc, start, end)


@router.delete("/allocations/{allocation_id}/period-override")
async def clear_period_override(allocation_id: str, user: dict = Depends(current_user)):
    uid = user["email"]
    doc = await _get_owned(uid, allocation_id)
    cfg = await _pay_cfg(uid)
    start, end = get_pay_period_for_date(timeutil.user_today(), cfg)
    serial = await _serialise(doc, start, end)
    live_key = serial["period_end"]
    if _period_contribution_pence(doc, date.fromisoformat(live_key)) is not None:
        raise HTTPException(409, "Change this period from your plan")
    update_filter = {"_id": doc["_id"], "user_id": uid}
    update_filter.update(_contribution_snapshot(doc))
    result = await allocations_col.update_one(
        update_filter, {"$unset": {f"period_overrides.{live_key}": ""}},
    )
    if result.matched_count == 0:
        raise HTTPException(409, "Allocation changed while you were editing. Refresh and try again.")
    doc["period_overrides"] = {k: v for k, v in (doc.get("period_overrides") or {}).items() if k != live_key}
    await response_cache.ainvalidate(uid)
    return await _serialise(doc, start, end)


@router.delete("/allocations/{allocation_id}")
async def delete_allocation(allocation_id: str, user: dict = Depends(current_user)):
    uid = user["email"]
    doc = await _get_owned(uid, allocation_id)
    await allocations_col.delete_one({"_id": doc["_id"]})
    # G421 (H145): awaited invalidate and warm before returning, same as G399.
    from app.routers.analytics import _refresh_after_override
    await _refresh_after_override(uid)
    return {"id": str(doc["_id"]), "deleted": True}

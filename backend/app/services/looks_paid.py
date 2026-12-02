"""G504 "looks paid": a bill that has already left the account but is not yet
stored as booked or bank-reported pending.

Finexer can return a balance newer than its transactions, so the live balance
can already be lower than the stored transactions explain while the matching
predicted payment is still counted as upcoming and deducted a second time.

Rule (one formula):
  drop = latest booked running_balance - pending debits + pending credits - balance
  (fallback with no running_balance: previous balance + signed new booked
  transactions - balance, and only when no booked debit arrived this pass)

When drop >= MIN_DROP the account stores `looks_paid` {drop, balance,
detected_at, items}. The first cashflow build after that picks the predicted
payments (oldest first, due on or before the detection day) whose sum fits the
drop within max(GBP 2, 15%), and stores them as `items` so a later booked
transaction closing one can never re-aim the drop at another. No clean fit
(partial, overshoot, or a same-day swap that also fits) marks nothing.

A state is active only while it is under LOOKS_PAID_HOURS old and the live
balance has not risen above the balance seen at detection. An ended state is
kept as a tombstone while the same drop persists so it is not re-marked.
Income is never marked. Marked occurrences are removed from `upcoming_bills`
(the one list every money reader uses) and shown separately as
`looks_paid_bills`, display only.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from app.core import timeutil
from app.services import response_cache
from app.db.collections import accounts_col, pending_transactions_col, transactions_col

logger = logging.getLogger(__name__)

LOOKS_PAID_HOURS = 72
MIN_DROP = 1.0
_EPS = 0.005
_MAX_SUBSET_POOL = 14


def tolerance(amount: float) -> float:
    """Same band as the pending match: 15% or GBP 2, whichever is larger."""
    return max(2.0, abs(amount) * 0.15)


def unexplained_drop(running_balance, balance, pending_debits=0.0, pending_credits=0.0) -> float:
    """What the live balance has lost beyond the stored movements (never negative)."""
    expected = float(running_balance) - float(pending_debits) + float(pending_credits)
    return max(0.0, round(expected - float(balance), 2))


def _aware(dt):
    return timeutil.as_utc(dt) if isinstance(dt, datetime) else None


def is_active(state: dict | None, live_balance, now: datetime) -> bool:
    if not state or state.get("ended_at"):
        return False
    detected = _aware(state.get("detected_at"))
    if detected is None or now - detected >= timedelta(hours=LOOKS_PAID_HOURS):
        return False
    try:
        if live_balance is not None and float(live_balance) > float(state.get("balance")) + _EPS:
            return False
    except (TypeError, ValueError):
        return False
    return True


def next_state(prev: dict | None, *, drop: float | None, basis: str, balance: float,
               now: datetime, debit_landed: bool) -> dict | None:
    """The state to store after a sync pass (None clears it). `basis` is
    "running" (a running balance was used) or "fallback"."""
    if prev:
        ended = bool(prev.get("ended_at"))
        if not ended and not is_active(prev, balance, now):
            ended = True
            detected = _aware(prev.get("detected_at"))
            aged = detected is None or now - detected >= timedelta(hours=LOOKS_PAID_HOURS)
            prev = {**prev, "ended_at": now, "ended_reason": "expired" if aged else "balance_rose"}
        if not ended:
            if basis == "running":
                if drop is not None and drop >= MIN_DROP:
                    if abs(drop - float(prev.get("drop") or 0)) <= tolerance(float(prev.get("drop") or 0)):
                        return prev
                    # A materially different drop: start again.
                    return _new(drop, balance, now)
                return None
            return None if debit_landed else prev
        # An ended state is a tombstone while the same drop persists.
        if basis == "running":
            if drop is None or drop < MIN_DROP:
                return None
            if drop > float(prev.get("drop") or 0) + tolerance(float(prev.get("drop") or 0)):
                return _new(drop, balance, now)
            return prev
        return None if debit_landed else prev
    if drop is not None and drop >= MIN_DROP:
        return _new(drop, balance, now)
    return None


def _new(drop: float, balance: float, now: datetime) -> dict:
    return {"drop": round(float(drop), 2), "balance": float(balance), "detected_at": now, "items": None}


def assign(drop: float, candidates: list[dict], detected_day) -> list[dict]:
    """Pick the predicted payments the drop covers, or [] for no clean fit.

    `candidates` carry key, occurrence_id, amount and due (a date). Only those
    due on or before `detected_day` are considered, oldest first."""
    pool = [c for c in candidates if c.get("due") and c["due"] <= detected_day and float(c.get("amount") or 0) > 0]
    pool.sort(key=lambda c: (c["due"], str(c.get("key")), str(c.get("occurrence_id"))))
    if not pool or drop < MIN_DROP or len(pool) > _MAX_SUBSET_POOL:
        return []
    tol = tolerance(drop)
    chosen: list[dict] = []
    total = 0.0
    for c in pool:
        chosen.append(c)
        total += float(c["amount"])
        if abs(total - drop) <= tol:
            break
        if total > drop + tol:
            return []
    else:
        return []
    # A different payment due the same day that would fit equally well makes
    # the choice ambiguous: change nothing.
    chosen_ids = {id(c) for c in chosen}
    for c in chosen:
        for u in pool:
            if id(u) in chosen_ids or u["due"] != c["due"]:
                continue
            if abs(total - float(c["amount"]) + float(u["amount"]) - drop) <= tol:
                return []
    return [{"key": c["key"], "occurrence_id": c["occurrence_id"], "amount": round(float(c["amount"]), 2)}
            for c in chosen]


AMBIGUOUS = object()


def latest_running_row(rows: list[dict]):
    """G507: the booked row to take the running balance from. Stored rows carry
    no bank sequence and their _id is the provider's id (no insertion order),
    so only the date orders them. Rows sharing the latest date must agree on
    running_balance (those without one are ignored); if they disagree the
    order is unknowable and AMBIGUOUS is returned. None when there are no rows."""
    if not rows:
        return None
    top = max((r.get("date") for r in rows if r.get("date") is not None), default=None)
    same = [r for r in rows if r.get("date") == top]
    values = {round(float(r["running_balance"]), 2) for r in same if r.get("running_balance") is not None}
    if len(values) > 1:
        return AMBIGUOUS
    return next((r for r in same if r.get("running_balance") is not None), same[0])


async def refresh_account(account_id: str, user_id: str, *, balance: float, prev_balance,
                          new_booked: list[dict], now: datetime | None = None) -> None:
    """Sync-time hook: recompute and store (or clear) the account's looks_paid
    state from its stored transactions. Never raises into the sync."""
    now = now or datetime.now(timezone.utc)  # naive-ok: persisted UTC instant, not a calendar day
    try:
        doc = await accounts_col.find_one({"_id": account_id}, {"looks_paid": 1})
        prev = (doc or {}).get("looks_paid")
        recent = []
        async for t in transactions_col.find(
            {"user_id": user_id, "account_id": account_id}, {"running_balance": 1, "date": 1},
        ).sort("date", -1).limit(50):
            recent.append(t)
        latest = latest_running_row(recent)
        if latest is AMBIGUOUS:
            return  # G507: same-date rows disagree and cannot be ordered; no running-basis drop, no change
        debit_landed = any(str(t.get("transaction_type")) == "debit" for t in new_booked or [])
        drop = None
        basis = "fallback"
        if latest is not None and latest.get("running_balance") is not None:
            basis = "running"
            debits = credits = 0.0
            async for p in pending_transactions_col.find({"user_id": user_id, "account_id": account_id}):
                amt = abs(float(p.get("amount") or 0))
                if p.get("transaction_type") == "credit":
                    credits += amt
                else:
                    debits += amt
            drop = unexplained_drop(latest["running_balance"], balance, debits, credits)
        elif prev_balance is not None and not debit_landed:
            signed = sum((1 if t.get("transaction_type") == "credit" else -1) * abs(float(t.get("amount") or 0))
                         for t in new_booked or [])
            drop = unexplained_drop(float(prev_balance) + signed, balance)
        state = next_state(prev, drop=drop, basis=basis, balance=balance, now=now, debit_landed=debit_landed)
        if state is prev:  # unchanged
            return
        if state is None:
            await accounts_col.update_one({"_id": account_id}, {"$unset": {"looks_paid": ""}})
        else:
            await accounts_col.update_one({"_id": account_id}, {"$set": {"looks_paid": state}})
        await response_cache.ainvalidate(user_id)  # stored results must reflect the change
    except Exception:
        logger.exception("looks-paid refresh failed for one account; continuing")


async def load_active_states(uid: str, now: datetime | None = None) -> dict[str, dict]:
    """Active looks_paid states by account id, judged against the live balance."""
    now = now or datetime.now(timezone.utc)  # naive-ok: persisted UTC instant, not a calendar day
    out: dict[str, dict] = {}
    async for a in accounts_col.find({"user_id": uid, "looks_paid": {"$exists": True}}, {"looks_paid": 1, "balance": 1}):
        st = a.get("looks_paid")
        if is_active(st, a.get("balance"), now):
            out[str(a["_id"])] = st
    return out


def _due(entry: dict):
    from datetime import date as _d
    raw = entry.get("original_date") or entry.get("expected_date")
    try:
        return _d.fromisoformat(raw)
    except (TypeError, ValueError):
        return None


async def apply_looks_paid(uid: str, bills: list[dict], bill_occ_dates: list, now: datetime | None = None):
    """Split `bills` into (kept, looks_paid). Assigns and stores the marked
    occurrences the first time a state is seen. Bills only: income, card
    accounts, planned and instalment rows have no occurrence_id and are never marked."""
    states = await load_active_states(uid, now)
    if not states:
        return bills, []
    marked: dict[tuple, dict] = {}
    for acct, st in states.items():
        items = st.get("items")
        if items is None:
            detected_day = timeutil.to_user_date(_aware(st.get("detected_at")))
            cands = [
                {"key": b.get("name"), "occurrence_id": b.get("occurrence_id"), "amount": b.get("amount"), "due": _due(b)}
                for b in bills
                if str(b.get("account_id") or "") == acct and b.get("pending") and b.get("occurrence_id")
                and not b.get("is_credit_card") and not b.get("planned") and not b.get("bnpl")
            ]
            items = assign(float(st.get("drop") or 0), cands, detected_day)
            try:
                await accounts_col.update_one(
                    {"_id": acct, "looks_paid.detected_at": st.get("detected_at"), "looks_paid.items": None},
                    {"$set": {"looks_paid.items": items}},
                )
            except Exception:
                logger.exception("looks-paid marks could not be stored")
        for it in items:
            marked[(acct, it["key"], it["occurrence_id"])] = it
    kept, paid = [], []
    for b in bills:
        if (str(b.get("account_id") or ""), b.get("name"), b.get("occurrence_id")) in marked and b.get("occurrence_id"):
            paid.append({**b, "looks_paid": True})
            if not b.get("planned") and b.get("expected_date"):
                from datetime import date as _d
                bill_occ_dates.append((_d.fromisoformat(b["expected_date"]), -b["amount"]))
        else:
            kept.append(b)
    return kept, paid

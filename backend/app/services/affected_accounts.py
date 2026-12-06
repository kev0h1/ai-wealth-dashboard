"""G514: which accounts an Upcoming edit or dismissal can move figures on.

The edit and dismiss routes reply as soon as the override is saved (G510), so
the client cannot wait for a rebuild to learn which By account rows to mark as
updating. This module answers from STORED results only (H145): the stored
cashflow patterns say which account pays a series, and the stored cover plan
says which accounts a suggested move or earmark links to it. Nothing here
builds a cashflow response or a cover plan.

Contract (`affected_account_ids` on every receipt):
  * a sorted list of the caller's own account ids; or
  * null, meaning "every account". null is the fail-safe: it is returned
    whenever the paying account cannot be resolved, the stored cover plan is
    missing or no longer current, or the change could RAISE what the paying
    account needs (a raised need can create a cover move from an account the
    stored plan does not mention). A foreign id is never listed.

A narrow list is only ever returned for a change that can only REDUCE need on a
plain spend series: skip, dismiss, a lower amount, a later date. Why that is
complete: a reduction can shrink or drop a move that already touches the paying
account (those edges are in the list). It can also free the paying account's
own capacity, so it may become the source of a NEW move to some account that is
short; every account the stored plan shows as short is therefore listed too, with
every account linked to a listed one by a stored move or earmark (closure).
It cannot make any other account shorter.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Iterable

from app.db.collections import (
    accounts_col, card_terms_col, cashflow_cache_col, transactions_col, upcoming_overrides_col,
    yapily_accounts_col, yapily_transactions_col,
)
from app.services import data_version, reduce_ledger, response_cache
from app.services.own_account_transfers import saved_key_applies, series_key

logger = logging.getLogger(__name__)

STATEMENT_BILL_PREFIX = "card-statement:"
COVER_PLAN_CACHE = "cover_plan"


def _ids(*values) -> set[str]:
    return {str(v) for v in values if v not in (None, "")}


async def _owned_account_ids(uid: str) -> set[str]:
    out: set[str] = set()
    for col in (accounts_col, yapily_accounts_col):
        rows = await col.find({"user_id": uid}, {"_id": 1}).to_list(None)
        out.update(str(r["_id"]) for r in rows)
    return out


async def _seeds_for_series(uid: str, key: str) -> set[str] | None:
    """The paying account of a plain spend series (plus the card it pays), from
    the stored cashflow patterns. None when none can be named, or when the series
    is income or an own-account movement (reducing those raises need elsewhere)."""
    if key.startswith(STATEMENT_BILL_PREFIX):
        card_id = key[len(STATEMENT_BILL_PREFIX):].split(":", 1)[0]
        return await seeds_for_card(uid, card_id)
    doc = await cashflow_cache_col.find_one({"_id": uid}) or {}
    if any(isinstance(p, dict) and (saved_key_applies(key, p.get("key")) or saved_key_applies(p.get("key"), key))
           for p in doc.get("recurring_income") or []):
        return None
    seeds: set[str] = set()
    found = False
    for p in doc.get("recurring_spend") or []:
        if not isinstance(p, dict) or not p.get("key"):
            continue
        if not (saved_key_applies(key, p["key"]) or saved_key_applies(p["key"], key)):
            continue
        if not p.get("account_id") or p.get("dest_account_id"):
            return None  # no known payer, or an own-account movement: cannot narrow
        found = True
        seeds |= _ids(p.get("account_id"), p.get("card_dest_account_id"))
    return seeds if found else None


async def seeds_for_card(uid: str, card_id: str) -> set[str] | None:
    """A card bill: the card (it can sit on By account), the account its terms
    say pays it, and any account a learned repayment series pays it from."""
    terms = await card_terms_col.find_one({"_id": f"{uid}:{card_id}"}) or {}
    doc = await cashflow_cache_col.find_one({"_id": uid}) or {}
    learned = [p.get("account_id") for p in doc.get("recurring_spend") or []
               if isinstance(p, dict) and str(p.get("card_dest_account_id") or "") == card_id]
    payers = _ids(terms.get("payment_account_id"), *learned)
    if not payers:
        return None  # no known payer: cannot narrow
    return _ids(card_id) | payers


def _plan_edges(plan: dict) -> set[tuple[str, str]]:
    """(from, to) account pairs for every suggested move and earmark in the stored plan."""
    edges: set[tuple[str, str]] = set()
    for item in plan.get("items") or []:
        if not isinstance(item, dict):
            continue
        maps = [m.get("move_map") for m in (item.get("moves") or []) if isinstance(m, dict)]
        maps.append(item.get("move_map"))
        for mm in maps:
            if isinstance(mm, dict):
                src = (mm.get("from") or {}).get("account_id")
                dst = (mm.get("to") or {}).get("account_id")
                if src and dst:
                    edges.add((str(src), str(dst)))
    for aid, entry in (plan.get("account_eligibility") or {}).items():
        if not isinstance(entry, dict):
            continue
        for row in entry.get("earmarks_out") or []:
            if isinstance(row, dict) and row.get("to_account_id"):
                edges.add((str(aid), str(row["to_account_id"])))
        for row in ((entry.get("covered_by_move") or {}).get("from") or []):
            if isinstance(row, dict) and row.get("account_id"):
                edges.add((str(row["account_id"]), str(aid)))
    return edges


async def affected_account_ids(uid: str, seeds: Iterable[str] | None) -> list[str] | None:
    """Expand the paying accounts by the stored cover plan's moves and earmarks.

    Call BEFORE the write bumps the data version: the stored plan is only
    readable while it is current. A missing or stale plan, unresolvable seeds or
    any failure returns None ("every account")."""
    try:
        if not seeds:
            return None
        seeds = {str(s) for s in seeds}
        plan = await response_cache.aget(COVER_PLAN_CACHE, uid)
        if not isinstance(plan, dict):
            plan, extra = await _stale_plan_with_proof(uid)
            if plan is None:
                return None
            seeds |= extra
        out = set(seeds)
        for aid, entry in (plan.get("account_eligibility") or {}).items():
            if isinstance(entry, dict) and (
                (entry.get("short_after_cover") or 0) > 0 or entry.get("covered_by_move")
                or any(isinstance(entry.get(k), (int, float)) and entry[k] < 0 for k in ("after_payments", "low_point"))
            ):
                out.add(str(aid))  # a reduction can free capacity that newly covers an account that is short
        edges = _plan_edges(plan)
        grew = True
        while grew:  # every account linked by a stored move or earmark to one already listed
            grew = False
            for src, dst in edges:
                if (src in out or dst in out) and not {src, dst} <= out:
                    out.update((src, dst))
                    grew = True
        owned = await _owned_account_ids(uid)
        return sorted(out & owned) or None
    except Exception:
        logger.warning("affected accounts unavailable for %s, reporting every account", uid, exc_info=True)
        return None


async def _stale_plan_with_proof(uid: str) -> tuple[dict | None, set[str]]:
    """G518: the stored cover plan from an older version, with the seeds of every
    edit since, but ONLY when each bump since it was stored is recorded as a
    reduce-only edit (reduce_ledger). Anything else (a sync, a raise, an unknown
    bump, a gap, a different day, an error) is (None, set()). No build runs."""
    try:
        stored = await response_cache.astale_versioned(COVER_PLAN_CACHE, uid)
        if stored is None or not isinstance(stored[0], dict):
            return None, set()
        plan, plan_version = stored
        live = await data_version.current_strict(uid)
        if live is None:
            return None, set()
        extra = await reduce_ledger.seeds_between(uid, plan_version, live)
        if extra is None:
            return None, set()
        return plan, extra
    except Exception:
        logger.warning("stale plan proof failed for %s", uid, exc_info=True)
        return None, set()


async def affected_for_series(uid: str, key: str, reduces_need: bool = False) -> list[str] | None:
    """`reduces_need` must be True only for a change that can only lower what the
    paying account needs; anything else is every account (None), without a read."""
    reduce_ledger.disarm()
    if not reduces_need:
        return None
    try:
        seeds = await _seeds_for_series(uid, key)
        if seeds:
            reduce_ledger.arm(seeds)  # G518: bumps this request makes are recorded as reduce-only
        return await affected_account_ids(uid, seeds)
    except Exception:
        logger.warning("affected accounts unavailable for %s, reporting every account", uid, exc_info=True)
        return None


def _prefix_token(key: str) -> str:
    """The merchant prefix the recurring builder's phantom-bill guard compares on
    (same rule as `_prefix_token` inside the cashflow build)."""
    parts = str(key).split()
    if not parts:
        return ""
    return parts[0] if len(parts[0]) >= 6 else " ".join(parts[:2])


async def _removal_reduces_need(uid: str, key: str) -> bool:
    """G517: removing a learned spend series ("Prediction removed") only reduces
    need, unless taking it away can uncover something else. Two cases can:
      * a card repayment series on a card whose terms carry a defined payment
        rule (G413): the defined bill leans on that learned series (its
        provisional amount, its evidence), so the card's need can change;
      * the series was shadowing a same-merchant single charge (the builder's
        prefix plus within-15% guard): removing it lets that charge be predicted,
        possibly from another account.
    Either, or anything unreadable, is False (every account)."""
    try:
        if key.startswith(STATEMENT_BILL_PREFIX):
            return False
        doc = await cashflow_cache_col.find_one({"_id": uid}) or {}
        pats = [p for p in doc.get("recurring_spend") or []
                if isinstance(p, dict) and p.get("key")
                and (saved_key_applies(key, p["key"]) or saved_key_applies(p["key"], key))]
        if not pats:
            return False
        for p in pats:
            card = str(p.get("card_dest_account_id") or "")
            if card:
                terms = await card_terms_col.find_one({"_id": f"{uid}:{card}"}) or {}
                if terms.get("payment_match"):
                    return False
            if p.get("ai_predicted"):
                continue  # never part of the shadowing guard's reference set
            prefix = _prefix_token(p["key"])
            amount = float(p.get("avg_amount") or 0)
            since = datetime.now() - timedelta(days=90)  # naive-ok: matches the stored naive transaction dates
            rows: list[dict] = []
            for col in (transactions_col, yapily_transactions_col):
                rows += await col.find(
                    {"user_id": uid, "date": {"$gte": since}, "transaction_type": "debit"},
                    {"merchant_name": 1, "description": 1, "amount": 1, "date": 1, "account_id": 1,
                     "party_sort_code": 1, "party_number": 1, "own_transfer_match": 1, "category": 1,
                     "custom_category": 1, "transaction_type": 1},
                ).to_list(None)
            for t in rows:
                k = series_key(t)
                if not k or k == p["key"] or _prefix_token(k) != prefix:
                    continue
                a = abs(float(t.get("amount") or 0))
                ref = max(a, amount)
                if a >= 10 and (ref == 0 or abs(a - amount) / ref <= 0.15):
                    return False
        return True
    except Exception:
        logger.warning("removal check unavailable for %s, reporting every account", uid, exc_info=True)
        return False


async def affected_for_removal(uid: str, key: str) -> list[str] | None:
    """Receipt ids for removing a learned spend series (dismiss-recurring): the
    same closure as any reduction, null for income, own-account movements,
    unknown payers, a missing or stale plan, anything that could uncover a
    replaced bill, or any error."""
    return await affected_for_series(uid, key, await _removal_reduces_need(uid, key))


async def edit_reduces_need(uid: str, key: str, date_str: str, new_date: str | None, new_amount) -> bool:
    """True only when an edit provably lowers the occurrence's need: every field
    sent must be a reduction against a baseline we can read from stored results.
    Anything unclear (income, an earlier or unknown baseline, an existing override
    on the series, a card statement amount) is False."""
    try:
        if new_date is None and new_amount is None:
            return False
        existing = [o for o in await upcoming_overrides_col.find({"uid": uid}).to_list(None)
                    if saved_key_applies(o.get("key"), key) or saved_key_applies(key, o.get("key"))]
        if new_amount is not None:
            if key.startswith(STATEMENT_BILL_PREFIX) or any(o.get("new_amount") is not None for o in existing):
                return False
            doc = await cashflow_cache_col.find_one({"_id": uid}) or {}
            pats = [p for p in doc.get("recurring_spend") or [] if isinstance(p, dict) and p.get("key") == key]
            known = [float(p[f]) for p in pats for f in ("avg_amount", "last_amount", "amount") if p.get(f) is not None]
            if not known or not float(new_amount) < min(known):
                return False
        if new_date is not None:
            if any(o.get("new_date") for o in existing):
                return False
            # Display dates roll to the next working day, so only a clear move later counts.
            if not date.fromisoformat(new_date) >= date.fromisoformat(date_str) + timedelta(days=5):
                return False
        return True
    except Exception:
        return False

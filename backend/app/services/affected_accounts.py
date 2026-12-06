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
    whenever the paying account cannot be resolved or the stored cover plan is
    missing or no longer current, so the client over-marks and is never left
    with a list that is too narrow. A foreign id is never listed.
"""
from __future__ import annotations

import logging
from typing import Iterable

from app.db.collections import accounts_col, card_terms_col, cashflow_cache_col, yapily_accounts_col
from app.services import response_cache
from app.services.own_account_transfers import saved_key_applies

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
    """The paying account of the series (plus a learned destination and the card
    it pays), from the stored cashflow patterns. None when none can be named."""
    if key.startswith(STATEMENT_BILL_PREFIX):
        card_id = key[len(STATEMENT_BILL_PREFIX):].split(":", 1)[0]
        return await seeds_for_card(uid, card_id)
    doc = await cashflow_cache_col.find_one({"_id": uid}) or {}
    seeds: set[str] = set()
    found = False
    for p in list(doc.get("recurring_spend") or []) + list(doc.get("recurring_income") or []):
        if not isinstance(p, dict) or not p.get("key"):
            continue
        if not (saved_key_applies(key, p["key"]) or saved_key_applies(p["key"], key)):
            continue
        if not p.get("account_id"):
            return None  # a matching series with no known payer: cannot narrow
        found = True
        seeds |= _ids(p.get("account_id"), p.get("dest_account_id"), p.get("card_dest_account_id"))
    return seeds if found else None


async def seeds_for_card(uid: str, card_id: str, *extra: str | None) -> set[str] | None:
    """A card bill: the card (it can sit on By account) and the account it is paid from."""
    terms = await card_terms_col.find_one({"_id": f"{uid}:{card_id}"}) or {}
    payers = _ids(terms.get("payment_account_id"), *extra)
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
            return None
        out = set(seeds)
        for src, dst in _plan_edges(plan):
            if src in seeds or dst in seeds:
                out.update((src, dst))
        owned = await _owned_account_ids(uid)
        return sorted(out & owned) or None
    except Exception:
        logger.warning("affected accounts unavailable for %s, reporting every account", uid, exc_info=True)
        return None


async def affected_for_series(uid: str, key: str) -> list[str] | None:
    try:
        return await affected_account_ids(uid, await _seeds_for_series(uid, key))
    except Exception:
        logger.warning("affected accounts unavailable for %s, reporting every account", uid, exc_info=True)
        return None


async def affected_for_card(uid: str, card_id: str, *extra: str | None) -> list[str] | None:
    try:
        return await affected_account_ids(uid, await seeds_for_card(uid, card_id, *extra))
    except Exception:
        logger.warning("affected accounts unavailable for %s, reporting every account", uid, exc_info=True)
        return None

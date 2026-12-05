"""A204: recognise the same bank transaction when Finexer re-issues ids.

Finexer sometimes re-fetches an account's history under NEW transaction ids
(a re-pull around 25-26 Nov 2026 doubled 30 Oct to 24 Nov on one account). The
ingest path and the clean-up script share ONE matching rule, defined here.

Rule (two rows are the same bank transaction, same local account only):

1. `bank_txn_id` (A194, the bank's own id from Finexer metadata.id) equal on
   the same account, at ANY date, across consents and re-pulls.
2. Fallback, only when rule 1 cannot decide: same account, same calendar day,
   same amount, same transaction_type (so direction), AND the same long
   payment reference token. A reference token is 16+ letters/digits holding at
   least two digits and two letters (bank payment ids like 17C1F17E...), read from the
   description and the Finexer `reference`. Rows with no such token are NEVER
   fallback-matched (conservative: a missing reference means no match, so two
   genuine same-day same-amount purchases are never merged). Rows that both
   carry a `bank_txn_id` and differ are different transactions, whatever else
   matches. A row present in the same Finexer payload is a distinct row and is
   never a match for another row of that payload.

Pending rows live in their own collection and are never matched; only booked
rows are. The OLDEST row (earliest first_seen, then smallest _id) is kept with
its categories and user edits; the newer one is skipped at ingest (its id is
recorded as an alias on the kept row) or marked `duplicate_of: <kept _id>` by
the clean-up script. Nothing is ever deleted. `transactions_col` hides every
row with `duplicate_of` from every read (app/db/scoped.py).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Iterable, Optional

from app.db.scoped import include_duplicates

_REF_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]{16,}(?![A-Za-z0-9])")


def reference_tokens(*texts) -> set:
    """Long payment-reference tokens found in the given strings (uppercased)."""
    out: set = set()
    for text in texts:
        if not isinstance(text, str):
            continue
        for tok in _REF_RE.findall(text):
            # Two or more digits AND two or more letters: a bank payment id,
            # never a bare number (card or phone number) or a long word.
            if sum(c.isdigit() for c in tok) >= 2 and sum(c.isalpha() for c in tok) >= 2:
                out.add(tok.upper())
    return out


def _day_bounds(when: datetime) -> tuple:
    day = when.replace(hour=0, minute=0, second=0, microsecond=0)
    return day, day + timedelta(days=1)


def _ref_set(doc: dict) -> set:
    refs = reference_tokens(doc.get("description"))
    if doc.get("payment_ref"):
        refs.add(str(doc["payment_ref"]).upper())
    return refs


def same_transaction(a: dict, b: dict) -> Optional[str]:
    """Pure rule: 'bank_txn_id', 'reference' or None for two row dicts that are
    already known to be on the same account."""
    ida, idb = a.get("bank_txn_id"), b.get("bank_txn_id")
    if ida and idb:
        return "bank_txn_id" if ida == idb else None
    da, db_ = a.get("date"), b.get("date")
    if not isinstance(da, datetime) or not isinstance(db_, datetime):
        return None
    if _day_bounds(da)[0] != _day_bounds(db_)[0]:
        return None
    if a.get("amount") != b.get("amount") or a.get("transaction_type") != b.get("transaction_type"):
        return None
    if _ref_set(a) & _ref_set(b):
        return "reference"
    return None


def keeper_order(doc: dict):
    """Oldest first_seen wins, then the smallest _id."""
    return (doc.get("first_seen") or datetime.max, str(doc.get("_id")))


async def find_existing_match(col, account_id: str, tdoc: dict, txn_id: str, payload_ids: Iterable[str]) -> Optional[dict]:
    """The kept row `tdoc` (a booked row about to be inserted under the new id
    `txn_id`) duplicates, or None. Reads only live rows (the collection hides
    `duplicate_of` rows) and never matches a row in `payload_ids`."""
    skip = set(payload_ids) | {txn_id}
    bank_id = tdoc.get("bank_txn_id")
    if bank_id:
        rows = await col.find(
            {"account_id": account_id, "bank_txn_id": bank_id, "_id": {"$nin": list(skip)}}
        ).to_list(5)
        if rows:
            return min(rows, key=keeper_order)
    if not reference_tokens(tdoc.get("description")) and not tdoc.get("payment_ref"):
        return None
    start, end = _day_bounds(tdoc["date"])
    rows = await col.find({
        "account_id": account_id,
        "date": {"$gte": start, "$lt": end},
        "amount": tdoc["amount"],
        "transaction_type": tdoc["transaction_type"],
        "_id": {"$nin": list(skip)},
    }).to_list(50)
    # Claim-once: a kept row that already has an alias is not claimed again by
    # the reference tier, so a second look-alike stays a row of its own.
    hits = [r for r in rows if same_transaction(tdoc, r) == "reference" and not r.get("finexer_aliases")]
    return min(hits, key=keeper_order) if hits else None


async def record_alias(col, kept: dict, txn_id: str, tdoc: dict) -> None:
    """Remember the re-issued id on the kept row and fill gaps only."""
    set_fields = {k: tdoc[k] for k in ("bank_txn_id", "bank_code", "payment_ref") if tdoc.get(k) and not kept.get(k)}
    update: dict = {"$addToSet": {"finexer_aliases": txn_id}}
    if set_fields:
        update["$set"] = set_fields
    await col.update_one({"_id": kept["_id"]}, update)


async def known_ids(col, account_id: str, ids: list) -> tuple:
    """(stored, aliased): ids already stored as a row (live or marked
    duplicate) and ids already recorded as an alias of a kept row."""
    if not ids:
        return set(), set()
    with include_duplicates():
        stored = {r["_id"] for r in await col.find({"_id": {"$in": ids}}, {"_id": 1}).to_list(len(ids))}
        aliased = {a for r in await col.find({"account_id": account_id, "finexer_aliases": {"$in": ids}}, {"finexer_aliases": 1}).to_list(len(ids))
                   for a in r.get("finexer_aliases", [])}
    return stored, aliased & set(ids)


def plan_duplicates(rows: list) -> list:
    """Clean-up planner for ONE account's rows (live and already-marked ones
    alike). Returns [(kept_id, duplicate_id, reason)] for rows not yet marked.
    A row joins a group only through the shared rule; the oldest of each group
    is kept. Pure and deterministic, so a second run plans nothing."""
    ordered = sorted(rows, key=keeper_order)
    kept: list = []
    plan: list = []
    # Claim-once for the reference tier, seeded from the data so a second run
    # plans exactly what the first left: keepers of rows already marked by the
    # reference tier, and kept rows that already carry an ingest alias.
    claimed: set = {r["duplicate_of"] for r in rows if r.get("duplicate_of") and r.get("duplicate_reason") == "reference"}
    claimed |= {r["_id"] for r in rows if r.get("finexer_aliases") and not r.get("duplicate_of")}
    for row in ordered:
        if row.get("duplicate_of"):
            continue
        match = None
        for k in kept:
            reason = same_transaction(k, row)
            if not reason:
                continue
            if reason == "reference":
                # a re-pull is a LATER fetch: rows first seen together are siblings,
                # and a kept row is claimed by one copy only.
                if (k.get("first_seen") or datetime.max) >= (row.get("first_seen") or datetime.max) or k["_id"] in claimed:
                    continue
                claimed.add(k["_id"])
            match = (k, reason)
            break
        if match:
            plan.append((match[0]["_id"], row["_id"], match[1]))
        else:
            kept.append(row)
    return plan

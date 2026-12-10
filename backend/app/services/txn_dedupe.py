"""A204/A207: recognise the same bank transaction when Finexer re-issues ids.

A207 RULE ORDER (same local account, same calendar day, same amount, same
direction; this is the candidate group, every rule below runs inside it):

 1. running_balance (Finexer's bank-supplied `balance`, stored on the row):
    both present and EQUAL means duplicate; both present and DIFFERENT means
    genuine and the pair is never merged, whatever any other rule says (a
    balance disagreement always wins over bank_txn_id and reference matches).
 2. a null running_balance on either row: the A204 bank_txn_id / payment
    reference matches still apply (they cannot contradict a balance, because
    rule 1 already vetoed disagreeing pairs); otherwise Finexer's own count of
    that group per live consent (a plain GET listing, no bank refresh) decides:
    stored live copies beyond the count are marked, keeping the row from the
    newest live consent.
 3. otherwise both rows stay and the group is logged. No user prompt.

The rest of this docstring is A204's original rule text, which still holds for
the bank_txn_id and reference tiers.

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

ROW_FIELDS = {"_id": 1, "account_id": 1, "user_id": 1, "date": 1, "amount": 1, "currency": 1, "transaction_type": 1,
              "description": 1, "bank_txn_id": 1, "payment_ref": 1, "first_seen": 1, "duplicate_of": 1,
              "duplicate_reason": 1, "finexer_aliases": 1, "running_balance": 1, "consent_id": 1}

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


def _rb(doc: dict):
    value = doc.get("running_balance")
    if value is None:
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def same_transaction(a: dict, b: dict) -> Optional[str]:
    """Pure rule: 'running_balance', 'bank_txn_id', 'reference' or None for two
    row dicts already known to be on the same account. A running_balance that
    is present on both rows and differs ALWAYS returns None (genuine)."""
    rba, rbb = _rb(a), _rb(b)
    if rba is not None and rbb is not None and rba != rbb:
        return None
    ida, idb = a.get("bank_txn_id"), b.get("bank_txn_id")
    da, db_ = a.get("date"), b.get("date")
    same_slot = (
        isinstance(da, datetime) and isinstance(db_, datetime)
        and _day_bounds(da)[0] == _day_bounds(db_)[0]
        and a.get("amount") == b.get("amount")
        and a.get("transaction_type") == b.get("transaction_type")
    )
    if rba is not None and rbb is not None and same_slot:
        return "running_balance"  # rule 1: equal balances decide, whatever the bank ids say
    if ida and idb:
        # rule 2 (a balance is null): the bank's own ids decide
        return "bank_txn_id" if ida == idb else None
    if same_slot and (_ref_set(a) & _ref_set(b)):
        return "reference"
    return None


def group_key(doc: dict):
    """(calendar day, amount, direction): the slot a count rule counts in."""
    d = doc.get("date")
    if not isinstance(d, datetime):
        return None
    try:
        amount = round(float(doc.get("amount")), 2)
    except (TypeError, ValueError):
        return None
    return (d.date(), amount, doc.get("transaction_type"))


def keeper_order(doc: dict):
    """Oldest first_seen wins, then the smallest _id."""
    return (doc.get("first_seen") or datetime.max, str(doc.get("_id")))


def decide_incoming(tdoc: dict, bank_rows: list, slot_rows: list) -> Optional[dict]:
    """The pure ingest decision: the kept row the incoming booked row `tdoc`
    duplicates, or None. `bank_rows` are live rows on the account sharing its
    bank_txn_id; `slot_rows` are live rows on the same day, amount and
    direction. Same rule order as the clean-up planner (running_balance, then
    bank_txn_id, then reference), a differing running_balance is genuine."""
    rows = [r for r in bank_rows if same_transaction(tdoc, r)]
    if rows:
        return min(rows, key=keeper_order)
    balanced = [r for r in slot_rows if same_transaction(tdoc, r) == "running_balance"]
    if balanced:
        return min(balanced, key=keeper_order)
    if not reference_tokens(tdoc.get("description")) and not tdoc.get("payment_ref"):
        return None
    # Claim-once: a kept row that already has an alias is not claimed again by
    # the reference tier, so a second look-alike stays a row of its own.
    hits = [r for r in slot_rows if same_transaction(tdoc, r) == "reference" and not r.get("finexer_aliases")]
    return min(hits, key=keeper_order) if hits else None


async def find_existing_match(col, account_id: str, tdoc: dict, txn_id: str, payload_ids: Iterable[str]) -> Optional[dict]:
    """The kept row `tdoc` (a booked row about to be inserted under the new id
    `txn_id`) duplicates, or None. Reads only live rows (the collection hides
    `duplicate_of` rows) and never matches a row in `payload_ids`. A candidate
    whose running_balance differs from tdoc's is genuine and never matches."""
    skip = set(payload_ids) | {txn_id}
    bank_rows: list = []
    bank_id = tdoc.get("bank_txn_id")
    if bank_id:
        bank_rows = await col.find(
            {"account_id": account_id, "bank_txn_id": bank_id, "_id": {"$nin": list(skip)}}
        ).to_list(5)
    start, end = _day_bounds(tdoc["date"])
    slot_rows = await col.find({
        "account_id": account_id,
        "date": {"$gte": start, "$lt": end},
        "amount": tdoc["amount"],
        "transaction_type": tdoc["transaction_type"],
        "_id": {"$nin": list(skip)},
    }).to_list(50)
    return decide_incoming(tdoc, bank_rows, slot_rows)


async def mark_duplicates(col, plan: list, *, reasons: Optional[Iterable[str]] = None, guard=None) -> list:
    """The ONE write that marks duplicates, used by the count rule at ingest,
    the A208 recheck and the clean-up script. `plan` is analyse_account's
    [(kept_id, dup_id, reason)]. Marks `duplicate_of` only on a row not already
    marked (never deletes). `reasons` limits which plan entries are written;
    `guard(dup_id)` adds extra filter keys. Returns the marked duplicate ids."""
    marked: list = []
    for kept_id, dup_id, reason in plan:
        if reasons is not None and reason not in reasons:
            continue
        flt = {"_id": dup_id, "duplicate_of": {"$exists": False}}
        if guard is not None:
            flt.update(guard(dup_id))
        res = await col.update_one(flt, {"$set": {
            "duplicate_of": kept_id, "duplicate_reason": reason,
            "duplicate_marked_at": datetime.utcnow(),  # naive-ok: persisted audit stamp
        }})
        if getattr(res, "modified_count", 0):
            marked.append(dup_id)
    return marked


async def record_alias(col, kept: dict, txn_id: str, tdoc: dict) -> bool:
    """Remember the re-issued id on the kept row and fill gaps only.

    Returns whether an existing row gained A207 identity evidence.
    """
    set_fields = {k: tdoc[k] for k in ("bank_txn_id", "bank_code", "payment_ref") if tdoc.get(k) and not kept.get(k)}
    if tdoc.get("running_balance") is not None and kept.get("running_balance") is None:
        set_fields["running_balance"] = tdoc["running_balance"]
    update: dict = {"$addToSet": {"finexer_aliases": txn_id}}
    if set_fields:
        update["$set"] = set_fields
    await col.update_one({"_id": kept["_id"]}, update)
    return "bank_txn_id" in set_fields or "running_balance" in set_fields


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


def _pair_plan(rows: list) -> list:
    """Clean-up planner for ONE account's rows (live and already-marked ones
    alike). Returns [(kept_id, duplicate_id, reason)] for rows not yet marked.
    A row joins a group only through the shared rule; the oldest of each group
    is kept. Pure and deterministic, so a second run plans nothing."""
    ordered = sorted(rows, key=keeper_order)
    kept: list = []
    # Known balances associated with a keeper, including a child already
    # planned through id/reference evidence. This stops an older null-balance
    # row bridging two genuine events whose balances disagree.
    keeper_balances: dict = {}
    plan: list = []
    # Claim-once for the reference tier, seeded from the data so a second run
    # plans exactly what the first left: keepers of rows already marked by the
    # reference tier, and kept rows that already carry an ingest alias.
    claimed: set = {r["duplicate_of"] for r in rows if r.get("duplicate_of") and r.get("duplicate_reason") == "reference"}
    claimed |= {r["_id"] for r in rows if r.get("finexer_aliases") and not r.get("duplicate_of")}
    for row in ordered:
        balance = _rb(row)
        if row.get("duplicate_of") and row.get("duplicate_reason") != "finexer_count" and balance is not None:
            keeper_balances.setdefault(row["duplicate_of"], set()).add(balance)
    tier = {"running_balance": 0, "bank_txn_id": 1, "reference": 2}
    for row in ordered:
        if row.get("duplicate_of"):
            continue
        balance = _rb(row)
        match = None
        for candidate in kept:
            reason = same_transaction(candidate, row)
            if not reason or (match and tier[reason] >= tier[match[1]]):
                continue
            known = keeper_balances.get(candidate["_id"], ())
            if balance is not None and any(prior != balance for prior in known):
                continue
            if reason == "reference":
                # Rows first seen together are siblings. A reference can
                # claim an earlier keeper only once.
                if (candidate.get("first_seen") or datetime.max) >= (row.get("first_seen") or datetime.max):
                    continue
                if candidate["_id"] in claimed:
                    continue
            match = (candidate, reason)
            if reason == "running_balance":
                break
        if match:
            keeper, reason = match
            plan.append((keeper["_id"], row["_id"], reason))
            if reason == "reference":
                claimed.add(keeper["_id"])
            if balance is not None:
                keeper_balances.setdefault(keeper["_id"], set()).add(balance)
        else:
            kept.append(row)
            if balance is not None:
                keeper_balances.setdefault(row["_id"], set()).add(balance)
    return plan


def plan_duplicates(rows: list) -> list:
    """Pairwise tiers only (running_balance, bank_txn_id, reference)."""
    return _pair_plan(rows)


def _row_rank(row: dict, listing: list) -> int:
    """0 for a row of the newest live consent, 1 for the next, and so on;
    len(listing) for a row no live consent lists (an expired consent's row).
    Uses the row's consent_id when stored, else the ids Finexer lists."""
    ids = {row.get("_id"), *(row.get("finexer_aliases") or [])}
    for i, entry in enumerate(listing):
        if row.get("consent_id") == entry.get("consent_id") or ids & entry.get("ids", set()):
            return i
    return len(listing)


def analyse_account(rows: list, listing: Optional[list] = None) -> dict:
    """The full A207 decision for ONE account's rows.

    `listing` is Finexer's own transaction count, newest live consent first:
    [{"consent_id", "groups": {group_key: n}, "ids": set(ids it lists)}], or
    None when no listing was fetched. Returns
    {"plan": [(kept_id, dup_id, reason)], "near_misses": [...], "undecided": [...]}
    where reason is running_balance, bank_txn_id, reference or finexer_count.
    near_misses are same-slot groups proven genuine (running balances differ);
    undecided groups are left whole and logged (rule 3). Pure, idempotent."""
    plan = _pair_plan(rows)
    marked = {d for _, d, _ in plan} | {r["_id"] for r in rows if r.get("duplicate_of")}
    live = [r for r in rows if r["_id"] not in marked]
    groups: dict = {}
    for r in live:
        key = group_key(r)
        if key is not None:
            groups.setdefault(key, []).append(r)
    row_by_id = {r["_id"]: r for r in rows}
    protected = {kept_id for kept_id, dup_id, _ in plan if _rb(row_by_id[dup_id]) is not None}
    protected |= {
        row["duplicate_of"] for row in rows
        if row.get("duplicate_of") and row.get("duplicate_reason") != "finexer_count" and _rb(row) is not None
    }
    near, undecided = [], []
    for key, members in groups.items():
        if len(members) < 2:
            continue
        nulls = [r for r in members if _rb(r) is None and r["_id"] not in protected]
        if not nulls:
            near.append({"ids": [r["_id"] for r in members], "why": "running balances differ"})
            continue
        counts = [e["groups"][key] for e in (listing or []) if key in e.get("groups", {})]
        if not counts:
            undecided.append({"ids": [r["_id"] for r in members], "why": "running balance null and no Finexer count"})
            continue
        extra = len(members) - max(counts)
        if extra <= 0:
            continue
        ordered_all = sorted(members, key=lambda r: (_row_rank(r, listing), keeper_order(r)))
        kept = ordered_all[0]
        # worst-ranked, then newest, null rows go first; never a row with a balance
        victims = sorted(nulls, key=lambda r: (-_row_rank(r, listing), _inv(keeper_order(r))))
        victims = [v for v in victims if v is not kept][:extra]
        if len(victims) < extra:
            undecided.append({"ids": [r["_id"] for r in members], "why": "more copies than Finexer lists but not enough unbalanced rows to mark"})
        for v in victims:
            plan.append((kept["_id"], v["_id"], "finexer_count"))
    return {"plan": plan, "near_misses": near, "undecided": undecided}


class _inv:
    """Reverse ordering wrapper so the newest sorts first."""
    def __init__(self, v):
        self.v = v

    def __lt__(self, other):
        return self.v > other.v

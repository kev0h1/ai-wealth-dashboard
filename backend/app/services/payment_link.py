"""G540: payment_link step 1, a shadow record per transaction. NOTHING READS IT.

Design: docs/engine/payment-link-design-2026-12.md (step 1). One record per
stored transaction says what the payment is, written at sync beside the logic
that already decides it, and derived ONLY from the stamps and categories that
exist today. This module adds no matching logic of its own: no pairing, no
tolerance, no text matching. If today's stamps do not say, the kind is
`unresolved`, which is the honest answer.

Record (collection `payment_links`, `_id` "{user_id}::{txn_id}")::

    user_id, txn_id, account_id,
    kind: duplicate | own_move | card_repayment | loan_proceeds | refund |
          income | obligation | spend | unresolved
    target: {account_id | card_account_id | obligation_id | duplicate_of | None}
    evidence: [short machine codes]
    confidence: decided | likely | asked
    source: bank | rule | learned | model | user
    conflicts: [codes where two existing stamps disagree]   (report only)
    version: PAYMENT_LINK_VERSION

Source of each kind (first that fires wins; the order mirrors the design's 2.3
over the stamps that exist today):

* duplicate       `duplicate_of` (A204/A207/A208)
* card_repayment  `own_transfer_match.card_repayment` (G381/G403),
                  `card_repayment_rule`, `card_repayment_evidence` (G531),
                  `card_repayment_taught`
* own_move        `own_transfer_match` without a card link (G438-G443)
* loan_proceeds   a credit filed under the `Loan proceeds` category (G532)
* obligation      a G537 `payment_checks` decision with verdict `paid`
* income / refund / spend by category kind and direction, as `classify_flow`
* unresolved      a movement category with no stamp, a Debt debit with no stamp
                  (loan repayment or card repayment is only decided at read time
                  today), or an Income category on a debit

The write is idempotent (only changed records are written, `decided_at` moves
only with a change), scoped by user, and runs once per sync. Failures are
logged and never raised into the sync.

G542: each record also stores `live_disagrees` (does the link's kind disagree
with what `spending.classify_flow` says today for the same row, None when the
kind is not comparable: duplicate, obligation, unresolved), and `refresh`
stores one summary per user (collection `payment_link_summaries`, `_id` the
user id) computed here at sync time, so /ops/health only reads it (H145).
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from pymongo import DeleteMany, ReplaceOne

from app.db.collections import payment_checks_col, payment_link_summaries_col, payment_links_col, transactions_col
from app.db.scoped import include_duplicates
from app.services.categories import (
    DEBT_CATEGORY, INCOME, LOAN_PROCEEDS_CATEGORY, MOVEMENT, get_category_kinds, kind_of, normalise_name,
)
from app.services.spending import INCOME_FLOW, MOVED, REFUND, SPEND, classify_flow

logger = logging.getLogger(__name__)

PAYMENT_LINK_VERSION = 1

KINDS = (
    "duplicate", "own_move", "card_repayment", "loan_proceeds", "refund",
    "income", "obligation", "spend", "unresolved",
)

_PROJECTION = {
    "user_id": 1, "account_id": 1, "amount": 1, "transaction_type": 1, "category": 1, "custom_category": 1,
    "duplicate_of": 1, "duplicate_reason": 1, "own_transfer_match": 1, "card_repayment_rule": 1,
    "card_repayment_evidence": 1, "card_repayment_taught": 1, "correction_scope": 1,
}


def _effective_category(doc: dict) -> str:
    return doc.get("custom_category") or doc.get("category") or "Other"


def _is_debit(doc: dict) -> bool:
    return doc.get("transaction_type") == "debit"


def _is_loan_proceeds(doc: dict) -> bool:
    return normalise_name(_effective_category(doc)) == normalise_name(LOAN_PROCEEDS_CATEGORY)


def _card_stamps(doc: dict) -> list[str]:
    """Evidence codes for every card repayment stamp the row carries."""
    marker = doc.get("own_transfer_match")
    out = []
    if isinstance(marker, dict) and isinstance(marker.get("card_repayment"), dict):
        out.append("own_transfer_card_link")
    if doc.get("card_repayment_rule"):
        out.append("card_repayment_rule")
    if doc.get("card_repayment_evidence"):
        out.append("card_repayment_evidence")
    if doc.get("card_repayment_taught"):
        out.append("card_repayment_taught")
    return out


def _own_move_stamp(doc: dict) -> dict | None:
    """The own-transfer marker when it states an own-account move rather than a card link."""
    marker = doc.get("own_transfer_match")
    if isinstance(marker, dict) and marker and not isinstance(marker.get("card_repayment"), dict):
        return marker
    return None


def conflicts_of(doc: dict, kinds=None, *, decided_bill: str | None = None) -> list[str]:
    """Where two existing stamps on one row say different things. Pure; reads
    only the row's own fields (and the category kind map when given)."""
    out: list[str] = []
    cards = _card_stamps(doc)
    own = _own_move_stamp(doc)
    dup = bool(doc.get("duplicate_of"))
    kind = kind_of(kinds, _effective_category(doc)) if kinds is not None else None
    if dup and cards:
        out.append("duplicate_and_card_repayment")
    if dup and own:
        out.append("duplicate_and_own_move")
    if dup and decided_bill:
        out.append("duplicate_and_obligation")
    if cards and own:
        out.append("card_repayment_and_own_move")
    if kind == INCOME and own:
        out.append("own_move_and_income")
    if kind == INCOME and cards:
        out.append("card_repayment_and_income")
    if _is_loan_proceeds(doc) and (own or cards):
        out.append("loan_proceeds_and_own_move" if own else "loan_proceeds_and_card_repayment")
    if _is_loan_proceeds(doc) and _is_debit(doc):
        out.append("loan_proceeds_on_debit")
    return out


def derive_link(doc: dict, kinds, decided_bills: dict[str, str] | None = None) -> dict:
    """The payment_link fields for one transaction document, from its stamps.

    `kinds` is the user's category kind map; `decided_bills` maps txn id to the
    G537 bill key that paid decision names. Returns everything except
    ids and timestamps."""
    tid = str(doc.get("_id"))
    bill = (decided_bills or {}).get(tid)
    marker = doc.get("own_transfer_match") if isinstance(doc.get("own_transfer_match"), dict) else {}
    user_answered = bool(
        marker.get("confirmed") or marker.get("source") == "user" or doc.get("card_repayment_taught")
        or doc.get("correction_scope") or doc.get("custom_category")
    )

    def make(kind, target=None, evidence=(), confidence="decided", source="rule"):
        return {
            "kind": kind,
            "target": {"account_id": None, "card_account_id": None, "obligation_id": None, "duplicate_of": None,
                       **(target or {})},
            "evidence": list(evidence),
            "confidence": confidence,
            "source": "user" if user_answered and kind != "duplicate" else source,
            "conflicts": conflicts_of(doc, kinds, decided_bill=bill),
        }

    if doc.get("duplicate_of"):
        return make("duplicate", {"duplicate_of": str(doc["duplicate_of"])},
                    [f"duplicate_{doc.get('duplicate_reason') or 'unspecified'}"], source="bank")

    cards = _card_stamps(doc)
    if cards:
        link = marker.get("card_repayment") if isinstance(marker.get("card_repayment"), dict) else {}
        card_id = link.get("card_account_id")
        taught = bool(doc.get("card_repayment_taught"))
        return make("card_repayment", {"card_account_id": str(card_id) if card_id else None}, cards,
                    confidence="decided" if card_id or taught else "likely",
                    source="learned" if taught else "rule")

    own = _own_move_stamp(doc)
    if own:
        ev = ["series_single"] if own.get("series_single") else ["own_transfer_marker"]
        if own.get("confirmed"):
            ev.append("confirmed_pair")
        src = "user" if own.get("confirmed") else {"ai": "model", "series": "learned", "user": "user"}.get(own.get("source"), "rule")
        counterpart = own.get("counterpart_account_id")
        conf = "decided" if own.get("confirmed") or counterpart else "likely"
        return make("own_move", {"account_id": str(counterpart) if counterpart else None}, ev, conf, src)

    category = _effective_category(doc)
    kind_name = kind_of(kinds, category)
    debit = _is_debit(doc)

    if not debit and _is_loan_proceeds(doc):
        return make("loan_proceeds", None, ["loan_proceeds_category"])

    if bill:
        return make("obligation", {"obligation_id": bill}, ["payment_check_paid"], source="rule")

    if kind_name == MOVEMENT:
        if debit and normalise_name(category) == normalise_name(DEBT_CATEGORY):
            return make("unresolved", None, ["debt_debit_no_stamp"], "asked")
        return make("unresolved", None, ["movement_category_no_stamp"], "asked")
    if kind_name == INCOME:
        if debit:
            return make("unresolved", None, ["income_category_on_debit"], "asked")
        return make("income", None, ["income_category"], "likely")
    return make("spend" if debit else "refund", None, ["category_kind"], "likely")


async def _decided_bills(uid: str) -> dict[str, str]:
    out: dict[str, str] = {}
    async for d in payment_checks_col.find({"user_id": uid, "kind": "decision", "verdict": "paid"}):
        if d.get("txn_id"):
            out[str(d["txn_id"])] = str(d.get("bill_key"))
    return out


# Link kind -> the flow kind `classify_flow` should give the same row. Kinds
# absent here (duplicate, obligation, unresolved) have no live equivalent.
_EXPECTED_FLOW = {
    "own_move": MOVED, "card_repayment": MOVED, "loan_proceeds": MOVED,
    "income": INCOME_FLOW, "refund": REFUND, "spend": SPEND,
}


def live_disagrees(doc: dict, kinds, link_kind: str) -> bool | None:
    """True when the link's kind disagrees with today's `classify_flow` verdict
    for the same row, False when they agree, None when not comparable. Pure."""
    expected = _EXPECTED_FLOW.get(link_kind)
    if expected is None:
        return None
    flow = classify_flow(
        kinds, _effective_category(doc), _is_debit(doc),
        own_move=_own_move_stamp(doc) is not None, card_repayment=bool(_card_stamps(doc)),
    )
    return flow.kind != expected


def _same(old: dict, new: dict) -> bool:
    return all(old.get(k) == new.get(k) for k in
               ("kind", "target", "evidence", "confidence", "source", "conflicts", "version", "account_id", "live_disagrees"))


def _summary(total: int, unresolved: int, disagree: int, compared: int) -> dict:
    return {"total": total, "unresolved": unresolved, "disagree": disagree, "compared": compared}


async def refresh(uid: str) -> dict:
    """Rewrite the user's payment_link records from today's stamps. Idempotent:
    unchanged records are not written. Never raises. Nothing reads the result."""
    try:
        kinds = await get_category_kinds(uid)
        decided = await _decided_bills(uid)
        existing = {d["txn_id"]: d async for d in payment_links_col.find({"user_id": uid})}
        now = datetime.now(timezone.utc)  # naive-ok: persisted UTC instant, not a calendar day
        ops: list = []
        seen: set[str] = set()
        written = 0
        total = unresolved = disagree = compared = 0
        with include_duplicates():
            cursor = transactions_col.find({"user_id": uid}, _PROJECTION)
            async for doc in cursor:
                tid = str(doc["_id"])
                seen.add(tid)
                link = derive_link(doc, kinds, decided)
                link.update(user_id=uid, txn_id=tid, account_id=str(doc.get("account_id") or ""), version=PAYMENT_LINK_VERSION,
                            live_disagrees=live_disagrees(doc, kinds, link["kind"]))
                total += 1
                unresolved += link["kind"] == "unresolved"
                if link["live_disagrees"] is not None:
                    compared += 1
                    disagree += bool(link["live_disagrees"])
                old = existing.get(tid)
                if old is not None and _same(old, link):
                    continue
                link["decided_at"] = now
                ops.append(ReplaceOne({"_id": f"{uid}::{tid}"}, {**link}, upsert=True))
        gone = [t for t in existing if t not in seen]
        if gone:
            ops.append(DeleteMany({"user_id": uid, "txn_id": {"$in": gone}}))
        if ops:
            await payment_links_col.bulk_write(ops, ordered=False)
            written = len(ops) - (1 if gone else 0)
        # G542: the per-user summary /ops/health reads, stored at sync time.
        await payment_link_summaries_col.replace_one(
            {"_id": uid},
            {"_id": uid, "user_id": uid, "computed_at": now, "version": PAYMENT_LINK_VERSION,
             **_summary(total, unresolved, disagree, compared)},
            upsert=True,
        )
        return {"written": written, "removed": len(gone), "total": len(seen)}
    except Exception:
        logger.exception("payment_link.refresh failed for %s", uid)
        return {"error": True}


async def report(uid: str) -> dict:
    """Counts per kind, the unresolved rows and the stamp disagreements for one
    user. Owner-only callers (api_docs) pass the session's own uid."""
    counts: dict[str, int] = {k: 0 for k in KINDS}
    conflicts: dict[str, int] = {}
    unresolved: list[dict] = []
    conflict_rows: list[dict] = []
    async for d in payment_links_col.find({"user_id": uid}):
        counts[d.get("kind")] = counts.get(d.get("kind"), 0) + 1
        if d.get("kind") == "unresolved" and len(unresolved) < 50:
            unresolved.append({"txn_id": d["txn_id"], "account_id": d.get("account_id"), "evidence": d.get("evidence")})
        for c in d.get("conflicts") or []:
            conflicts[c] = conflicts.get(c, 0) + 1
            if len(conflict_rows) < 50:
                conflict_rows.append({"txn_id": d["txn_id"], "account_id": d.get("account_id"), "kind": d.get("kind"), "conflict": c})
    return {"version": PAYMENT_LINK_VERSION, "counts": counts, "conflicts": conflicts,
            "unresolved": unresolved, "conflict_rows": conflict_rows}


async def health_summary() -> dict:
    """G542: what /ops/health shows. Reads the stored per-user summaries only,
    no recomputation. Users appear as "User 1", "User 2" (largest first), never
    by id or email. Never raises."""
    try:
        docs = await payment_link_summaries_col.find({}).to_list(None)
    except Exception:
        return {"ok": False}
    docs.sort(key=lambda d: (-int(d.get("total") or 0), str(d.get("_id"))))

    def share(n: int, d: int) -> float | None:
        return round(100 * n / d, 1) if d else None

    def view(d: dict, label: str | None) -> dict:
        total, unres = int(d.get("total") or 0), int(d.get("unresolved") or 0)
        dis, cmp_ = int(d.get("disagree") or 0), int(d.get("compared") or 0)
        at = d.get("computed_at")
        out = {"total": total, "unresolved": unres, "unresolved_pct": share(unres, total),
               "disagree": dis, "compared": cmp_, "disagree_pct": share(dis, cmp_),
               "computed_at": at.isoformat() if isinstance(at, datetime) else None}
        if label is not None:
            out["label"] = label
        return out

    totals = {k: sum(int(d.get(k) or 0) for d in docs) for k in ("total", "unresolved", "disagree", "compared")}
    stamps = [d["computed_at"] for d in docs if isinstance(d.get("computed_at"), datetime)]
    overall = view({**totals, "computed_at": max(stamps) if stamps else None}, None)
    return {"ok": True, "users": len(docs), "overall": overall,
            "per_user": [view(d, f"User {i}") for i, d in enumerate(docs, 1)]}

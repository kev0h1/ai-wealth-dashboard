"""G508: one card repayment is never deducted twice.

For each card and period the repayment that counts is the FIRST that exists:
1. the card plan, 2. the statement bill, 3. a planned one-off attributed to that
card, 4. the learned prediction. Only that one is deducted. Plans and statement
bills already replace by card elsewhere (`replace_planned_card_bills`,
`apply_statement_bills`); this module adds the two missing pieces:

* `attribute_card_bills` gives a learned repayment series or a planned one-off a
  `card_dest_account_id` when its payee NAME resolves to exactly one card;
* `replace_learned_by_oneoffs` is rule 3 over rule 4.

Attribution is conservative. A name that fits more than one card of an issuer
(two Amex cards, a bare "Amex pay off") is left unattributed and marked
`card_attribution: "ambiguous"` with `card_candidates`; nothing is replaced, so
the forecast over-reserves rather than under-reserves. Amount feasibility is the
one piece of evidence that narrows candidates: a repayment cannot exceed what a
card owes, so a card owing less than the payment is not a candidate.
"""
from __future__ import annotations

import re
from datetime import date

from app.services.account_kinds import is_credit_card_account
from app.services.card_issuers import CARD_ISSUERS

# A one-off or learned occurrence is the same repayment cycle when within this.
SAME_CYCLE_DAYS = 14

_GENERIC = {
    "pay", "paying", "paid", "off", "payment", "payments", "repayment", "card", "cards", "credit", "the", "and",
    "direct", "debit", "bill", "bills", "from", "for", "account", "acc", "my", "our", "monthly", "balance",
    "statement", "full", "minimum", "min", "ddr", "dd",
}


def _norm(text) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _issuer_of(text: str) -> str | None:
    for key, spec in CARD_ISSUERS.items():
        if any(re.search(rf"\b{p}\b", text, re.I) for p in spec["printed"]):
            return key
    return None


def _card_issuer(card: dict) -> str | None:
    blob = " ".join(_norm(card.get(f)) for f in ("nickname", "name", "provider"))
    issuer = _issuer_of(blob)
    if issuer:
        return issuer
    squashed = blob.replace(" ", "")
    for key, spec in CARD_ISSUERS.items():
        if any(code in squashed for code in spec["codes"]):
            return key
    return None


def _issuer_words(issuer: str) -> set[str]:
    words = set(_norm(CARD_ISSUERS[issuer]["label"]).split())
    for code in CARD_ISSUERS[issuer]["codes"]:
        words.add(code)
    return words


def _owed(card: dict) -> float | None:
    from app.services.card_repayment_plans import signed_card_balance

    bal = signed_card_balance(card)
    return max(0.0, -bal) if bal is not None else None


def resolve_card(text, cards: list[dict], *, amount: float | None = None,
                 currency: str | None = None) -> tuple[str | None, str, list[str]]:
    """Resolve a payee name to one credit card.

    Returns (card_id or None, status, candidate ids) where status is "unique",
    "ambiguous" or "none". Only an issuer named in `text` can resolve; a
    distinguishing word ("corporate") narrows between cards of that issuer; a
    card that owes less than `amount` is not a candidate; G531: nor is a card in a
    different currency from `currency` (an unknown currency is compatible)."""
    norm = _norm(text)
    issuer = _issuer_of(norm)
    if not issuer:
        return None, "none", []
    candidates = [c for c in cards if is_credit_card_account(c) and _card_issuer(c) == issuer]
    if currency:
        from app.services.card_repayment import currencies_compatible

        cur = str(currency).upper()
        candidates = [c for c in candidates
                      if currencies_compatible(cur, str(c.get("currency") or "").upper() or None)]
    if amount is not None:
        feasible = [c for c in candidates if (o := _owed(c)) is None or o + 0.01 >= amount]
        candidates = feasible
    if not candidates:
        return None, "none", []
    if len(candidates) > 1:
        skip = _issuer_words(issuer) | _GENERIC
        tokens = {t for t in norm.split() if len(t) >= 4 and not t.isdigit() and t not in skip}
        named = [c for c in candidates
                 if tokens & {t for f in ("nickname", "name") for t in _norm(c.get(f)).split()}]
        if len(named) == 1:
            candidates = named
    ids = [str(c["_id"]) for c in candidates]
    return (ids[0], "unique", ids) if len(ids) == 1 else (None, "ambiguous", ids)


def _day(bill: dict) -> date | None:
    try:
        return date.fromisoformat(str(bill.get("expected_date"))[:10])
    except ValueError:
        return None


_CUES = {"off", "repay", "repayment", "clear"}


# Words that mark a payment as something other than a card repayment. Any of them
# anywhere in the name blocks attribution outright.
NON_CARD_WORDS = frozenset({
    "mortgage", "loan", "loans", "overdraft", "car", "finance", "hp", "rent", "isa", "lisa", "savings", "saving",
    "saver", "pot", "pots", "pension", "invest", "investment", "insurance", "tax", "lease", "bnpl", "union", "builder",
})

# Issuers that only issue cards. A name of any other issuer (NatWest, Barclays,
# HSBC, Lloyds, Chase) also runs current accounts and loans, so it needs a card
# term in the name before it can mean a card.
CARD_ONLY_ISSUERS = frozenset({"american_express", "barclaycard"})


def _leftover_known(norm: str, issuer: str, cards: list[dict]) -> bool:
    """Every word of the name is the issuer, a generic or repayment word, a number,
    or a word of one of that issuer's card names ("Amex repay mum" fails)."""
    known = _issuer_words(issuer) | _GENERIC | _CUES
    for c in cards:
        if is_credit_card_account(c) and _card_issuer(c) == issuer:
            known |= {t for f in ("nickname", "name") for t in _norm(c.get(f)).split()}
    return all(w.isdigit() or w in known for w in norm.split())


def _card_identified(norm: str, issuer: str, cards: list[dict]) -> bool:
    """The CARD is identifiable from the name: a card-only issuer, a card term
    ("card", "credit"), or a word or 4+ digit run that appears in one of the
    issuer's card names (a nickname or last digits)."""
    words = set(norm.split())
    if issuer in CARD_ONLY_ISSUERS or {"card", "cards", "credit"} & words:
        return True
    skip = _issuer_words(issuer) | _GENERIC | _CUES
    named = {w for w in words if w not in skip and (len(w) >= 4 or w.isdigit() and len(w) >= 4)}
    for c in cards:
        if is_credit_card_account(c) and _card_issuer(c) == issuer:
            if named & {t for f in ("nickname", "name") for t in _norm(c.get(f)).split()}:
                return True
    return False


def _repayment_shaped(bill: dict, text: str) -> bool:
    """An issuer's name alone is not proof of a card payment ("NatWest mortgage").
    A planned one-off needs a repayment word next to the issuer; a learned series
    must be the issuer's own name (optionally with a card tail), nothing else."""
    norm = _norm(text)
    issuer = _issuer_of(norm)
    if not issuer:
        return False
    words = set(norm.split())
    if words & NON_CARD_WORDS:
        return False
    if bill.get("planned"):
        return bool(words & _CUES) or ({"pay", "paying"} & words and "card" in words)
    leftover = {w for w in words if not w.isdigit() and w not in _issuer_words(issuer) and w not in _GENERIC}
    return not leftover


def _candidate_bill(bill: dict) -> bool:
    """A planned one-off, or a learned movement/debt series, with no card yet."""
    if bill.get("card_dest_account_id") or bill.get("is_credit_card"):
        return False
    if str(bill.get("name") or "").startswith("card-statement:"):
        return False
    if bill.get("planned"):
        return True
    return bill.get("kind") == "movement" or bill.get("category") in ("Transfer", "Debt")


def card_issuer_for_bill(bill: dict, cards: list[dict]) -> str | None:
    """Identify the issuer named by a repayment-shaped bill."""
    text = f"{bill.get('display_name') or ''} {bill.get('name') or ''}"
    norm = _norm(text)
    issuer = _issuer_of(norm)
    if not issuer or not _repayment_shaped(bill, text) or not _card_identified(norm, issuer, cards):
        return None
    if bill.get("planned") and not _leftover_known(norm, issuer, cards):
        return None
    return issuer


def resolve_card_for_bill(bill: dict, cards: list[dict]) -> tuple[str | None, str, list[str]]:
    """Resolve a repayment-shaped learned series or planned one-off to a card."""
    if not card_issuer_for_bill(bill, cards):
        return None, "none", []
    try:
        amount = abs(float(bill.get("amount")))
    except (TypeError, ValueError):
        amount = None
    text = f"{bill.get('display_name') or ''} {bill.get('name') or ''}"
    return resolve_card(text, cards, amount=amount, currency=bill.get("currency"))


def attribute_card_bills(bills: list[dict], cards: list[dict]) -> list[dict]:
    """Return `bills` with `card_dest_account_id` (and the card's display fields)
    set on every learned repayment or planned one-off whose name resolves to one
    card. Ambiguous ones carry `card_attribution` and `card_candidates` only."""
    by_id = {str(c["_id"]): c for c in cards}
    out: list[dict] = []
    for bill in bills:
        if not _candidate_bill(bill):
            out.append(bill)
            continue
        cid, status, ids = resolve_card_for_bill(bill, cards)
        if status == "unique" and cid:
            card = by_id[cid]
            from app.services.account_names import display_account_name

            nb = {**bill, "card_dest_account_id": cid, "card_attribution": "name",
                  "card_dest_account_name": display_account_name(card.get("nickname") or card.get("name") or "Card"),
                  "card_dest_account_bank": card.get("provider")}
            if not bill.get("planned"):
                nb["is_card_repayment"] = True
            out.append(nb)
        elif status == "ambiguous":
            out.append({**bill, "card_attribution": "ambiguous", "card_candidates": ids})
        else:
            out.append(bill)
    return out


def replace_learned_by_oneoffs(bills: list[dict]) -> tuple[list[dict], list[dict]]:
    """Rule 3 over rule 4: a learned repayment is dropped when a planned one-off
    for the same card falls in the same cycle. Returns (kept, dropped)."""
    oneoffs: dict[str, list[date]] = {}
    for b in bills:
        card = str(b.get("card_dest_account_id") or "")
        if b.get("planned") and card and (d := _day(b)):
            oneoffs.setdefault(card, []).append(d)
    if not oneoffs:
        return list(bills), []
    kept: list[dict] = []
    dropped: list[dict] = []
    for b in bills:
        card = str(b.get("card_dest_account_id") or "")
        d = _day(b)
        if (not b.get("planned") and card in oneoffs and d is not None
                and not str(b.get("name") or "").startswith("card-statement:")
                and any(abs((d - o).days) <= SAME_CYCLE_DAYS for o in oneoffs[card])):
            dropped.append(b)
        else:
            kept.append(b)
    return kept, dropped

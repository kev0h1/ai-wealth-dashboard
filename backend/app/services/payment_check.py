"""G537 payment check: a due bill whose payment wording changed must not keep
driving shortfalls and cover moves.

G504 ("looks paid") covers a payment the balance shows but no stored
transaction explains. This is its sibling for a payment that IS stored but did
not match the bill's rule exactly (a card statement bill, a planned payment or
a predicted bill), for example "AMERICAN EXPRESS ...32000 DDR" paid on 10 Dec
for a statement the rule did not name, or a Corporate payment of 708.93 on 9 Dec.

WHERE IT RUNS (H145): at sync. `run_for_user` is called from
`compute_and_cache_cashflow` (the worker) after the forecast is stored, so the
verdicts exist before any period walk, shortfall or cover move reads them. The
cashflow build only calls `apply_payment_check`, which READS stored decisions
and never calls the model. Nothing here runs on screen load.

TIERS, for a bill still due or overdue and not matched by its own rule:
  1. exactly one debit of the exact amount from the bill's account within the
     window: paid, no AI.
  2. exactly one debit within 1% (right account, window), with a card-like or
     merchant-like payee: paid, no AI.
  3. G538: otherwise ONE Haiku 4.5 call per ACCOUNT with that account's
     unmatched bills and recent unmatched debits. It proposes pairs with a
     confidence and a reason; strict JSON, validated. The engine's hard checks run
     on every pair before anything is applied. Confident (0.8+) and verified
     pairs are "Looks paid"; plausible ones (0.5+), and any pair for a payment
     that cannot be told from a sibling same-issuer card's, become a "Check this"
     flag that changes no figure until the user answers yes or no.

SAFETY: a candidate carrying ANOTHER card's PAN tail, one already claimed as
another card's or another bill's payment, one an earlier decision used, or one
that two bills both want, is excluded at every tier and the model never sees it.
A payment satisfies at most one bill.

MINIMISING CALLS: the verdict is cached per bill occurrence plus a hash of the
candidate set and re-asked only when a new candidate appears; at most
DAILY_CAP calls per user per day; the user's "Not this one" stores the payment
as excluded for that bill and it is never offered again.

LEARNING: a confirmed statement match adds the payment's description form to
the card's match rule (`also`), so next month it resolves through the rule; any
other bill stores an alias, so next month it resolves at tier 1.

Never moves money and never changes a category. Every decision is logged with
its reason.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone

import httpx
from pymongo.errors import DuplicateKeyError

from app.core import timeutil
from app.core.config import OPENROUTER_API_KEY, mask_email
from app.core.llm import openrouter_chat
from app.db.collections import accounts_col, card_terms_col, cashflow_cache_col, payment_checks_col, transactions_col
from app.services import recurring_judge, response_cache
from app.services.card_issuers import CARD_ISSUERS

logger = logging.getLogger(__name__)

MODEL = "anthropic/claude-haiku-4-5"
TIMEOUT_S = 15
DAILY_CAP = 6                  # model calls per user per day
MIN_CONFIDENCE = 0.8           # confident: Looks paid
CHECK_MIN_CONFIDENCE = 0.5     # plausible: a "Check this" flag, no figure changes
MAX_BILLS = 10                 # unmatched bills the model sees per account
MAX_DEBITS = 20                # recent unmatched debits the model sees per account
WINDOW_BEFORE_DAYS = 5         # a payment may leave a few days before the due date
DUE_AHEAD_DAYS = 2             # bills due within this many days are already checkable
GIVE_UP_DAYS = 10              # same grace as an unmatched bill stays visible past due
TIER2_TOLERANCE = 0.01
EXACT_EPS = 0.005
STATEMENT_TOLERANCE = 0.25     # a statement bill is an estimate
GENERAL_TOLERANCE = 0.15
GENERAL_FLOOR = 2.0
_ALSO_MAX = 5

_STOP = frozenset({"payment", "payments", "direct", "debit", "the", "and", "for", "ltd", "limited", "bill", "ddr", "dd", "card"})


# ── small helpers ─────────────────────────────────────────────────────────

def _money(value) -> float:
    return round(float(value), 2)


def _day(value) -> date | None:
    if isinstance(value, datetime):
        return timeutil.to_user_date(value)
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def bill_key(b: dict) -> str:
    """One bill occurrence: its name plus the planned id, occurrence id or date."""
    return f"{b.get('name')}|{b.get('planned_id') or b.get('occurrence_id') or b.get('expected_date')}"


def bill_due(b: dict) -> date | None:
    return _day(b.get("original_date") or b.get("expected_date"))


def is_statement_bill(b: dict) -> bool:
    return bool(b.get("is_card_repayment") and b.get("card_dest_account_id") and str(b.get("name") or "").startswith("card-statement:"))


def is_checkable(b: dict, today: date) -> bool:
    """A bill the check may look at: due or overdue (or due within two days),
    paid from a bank account, not already marked, not income, not a card charge."""
    if b.get("looks_paid") or b.get("is_credit_card") or b.get("bnpl") or b.get("observed_pending"):
        return False
    if not b.get("account_id") or not b.get("name"):
        return False
    try:
        amount = float(b.get("amount") or 0)
    except (TypeError, ValueError):
        return False
    if amount <= 0:
        return False
    due = bill_due(b)
    if due is None or due > today + timedelta(days=DUE_AHEAD_DAYS):
        return False
    return (today - due).days <= GIVE_UP_DAYS


def _tolerance(b: dict) -> float:
    amount = abs(float(b.get("amount") or 0))
    if is_statement_bill(b):
        return amount * STATEMENT_TOLERANCE
    return max(GENERAL_FLOOR, amount * GENERAL_TOLERANCE)


def _row_amount(r: dict) -> float:
    return abs(float(r.get("amount") or 0))


def _row_text(r: dict) -> str:
    return f"{r.get('merchant_name') or ''} {r.get('description') or ''}".strip()


def _tokens(text: str) -> set[str]:
    return {t for t in re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).split() if len(t) >= 3 and t not in _STOP and not t.isdigit()}


# ── exclusions: another card's payment, another bill's payment ────────────

def _names_other_issuer(text: str, card: dict) -> bool:
    from app.services.card_repayment import _names_issuer, card_issuer_key
    mine = card_issuer_key(card)
    return any(_names_issuer(text, key) for key in CARD_ISSUERS if key != mine)


def foreign_card_evidence(row: dict, my_card: dict | None, cards: list[dict], *, own_rule_hit: bool = False) -> bool:
    """True when the row looks like ANOTHER card's payment (or, for a bill that
    is not a card's, like any card's payment). Conservative: when a PAN
    fragment cannot be placed on this card and another card could own it, the
    row is excluded."""
    from app.services.card_repayment import _card_tail, _fragment_matches_card, _names_issuer, _pan_fragments
    text = _row_text(row)
    fragments = _pan_fragments(text)
    others = [c for c in cards if not my_card or str(c.get("_id")) != str(my_card.get("_id"))]
    if my_card is None:
        # A card payment belongs to a card bill, never to a merchant bill.
        if any(_fragment_matches_card(f, c) for f in fragments for c in cards):
            return True
        return any(_names_issuer(text, key) for key in CARD_ISSUERS) and bool(fragments)
    mine_matches = own_rule_hit or any(_fragment_matches_card(f, my_card) for f in fragments)
    if _names_other_issuer(text, my_card):
        return True
    if own_rule_hit:
        return False  # the user's own rule for this card names it
    if fragments and not mine_matches:
        # Another card's number, or a number nobody can place: exclude unless
        # this card has no sibling that could own it.
        if any(_fragment_matches_card(f, c) for f in fragments for c in others):
            return True
        if others:
            return True
    runs = re.findall(r"(?<!\d)\d{4,11}(?!\d)", text)
    my_tail = _card_tail(my_card)
    for other in others:
        tail = _card_tail(other)
        if tail and tail != my_tail and any(run.endswith(tail) for run in runs) and not (my_tail and any(run.endswith(my_tail) for run in runs)):
            return True
    return False


class Context:
    """Everything a check needs about the user, loaded once per run."""

    def __init__(self, accounts: dict[str, dict], rows: list[dict], terms: list[dict], recurring: list[dict],
                 decisions: dict[str, dict], aliases: dict[str, list[str]], bill_names: set[str]):
        self.accounts = accounts
        self.rows = rows
        self.terms = terms
        self.recurring = recurring
        self.decisions = decisions
        self.aliases = aliases
        self.bill_names = bill_names
        from app.services.account_kinds import is_credit_card_account
        self.cards = [a for a in accounts.values() if is_credit_card_account(a)]
        self.series_cards = {p["key"]: str(p["card_dest_account_id"]) for p in recurring
                             if isinstance(p, dict) and p.get("key") and p.get("card_dest_account_id")}
        self.recurring_keys = {p["key"] for p in recurring if isinstance(p, dict) and p.get("key")}

    def used_by_other(self, key: str) -> set[str]:
        """Payments an earlier decision already gave to a different bill."""
        return {str(d.get("txn_id")) for k, d in self.decisions.items()
                if k != key and d.get("verdict") == "paid" and d.get("txn_id")}


def _claimed_elsewhere(row: dict, bill: dict, ctx: Context) -> bool:
    """Is this payment already another card's or another bill's?"""
    from app.services.card_statements import normalise_match_rule, row_matches_rule
    from app.services.own_account_transfers import series_key_forms
    my_card = str(bill.get("card_dest_account_id") or "") if is_statement_bill(bill) else ""
    for t in ctx.terms:
        rule = normalise_match_rule(t.get("payment_match"))
        card_id = str(t.get("account_id") or "")
        if rule is None or card_id == my_card:
            continue
        if str(t.get("payment_account_id") or "") == str(row.get("account_id")) and row_matches_rule(row, rule):
            return True
    for form in series_key_forms(row):
        if form == bill.get("name"):
            continue
        owner = ctx.series_cards.get(form)
        if owner and owner != my_card:
            return True
        if form in ctx.bill_names and not (owner and owner == my_card):
            return True  # another bill's own series
        if not my_card and form in ctx.recurring_keys:
            return True
    return False


def _own_rule_hit(row: dict, bill: dict, ctx: Context) -> bool:
    """Does the user's saved rule for THIS statement bill's card name the row?"""
    if not is_statement_bill(bill):
        return False
    from app.services.card_statements import normalise_match_rule, row_matches_rule
    card_id = str(bill.get("card_dest_account_id"))
    for t in ctx.terms:
        if str(t.get("account_id")) == card_id:
            rule = normalise_match_rule(t.get("payment_match"))
            return rule is not None and row_matches_rule(row, rule)
    return False


def _payee_like(row: dict, bill: dict, card: dict | None, ctx: Context) -> bool:
    """Card-like (names the issuer or this card's number) for a statement bill,
    merchant-like (some real payee text, not a bare own-account move) otherwise."""
    text = _row_text(row)
    if len(re.sub(r"[^A-Za-z]", "", text)) < 3:
        return False
    if card is not None:
        from app.services.card_repayment import _fragment_matches_card, _names_issuer, _pan_fragments, card_issuer_key
        issuer = card_issuer_key(card)
        if issuer and _names_issuer(text, issuer):
            return True
        return any(_fragment_matches_card(f, card) for f in _pan_fragments(text))
    if str(row.get("category") or "") == "Transfer" and bill.get("kind") != "movement" and not bill.get("planned"):
        return False
    return True


def _related(row: dict, bill: dict, ctx: Context) -> bool:
    """A non-card bill's tier 2 also needs the payee to look like the bill."""
    wanted = _tokens(f"{bill.get('name')} {bill.get('display_name') or ''}")
    for alias in ctx.aliases.get(str(bill.get("name")), []):
        wanted |= _tokens(alias)
    if wanted & _tokens(_row_text(row)):
        return True
    cat = str(bill.get("category") or "")
    return bool(cat) and cat == str(row.get("category") or "") and cat not in ("Transfer", "Other", "Uncategorised")


def _alias_hit(row: dict, bill: dict, ctx: Context) -> bool:
    squashed = re.sub(r"[^a-z0-9]", "", _row_text(row).lower())
    return any(a and re.sub(r"[^a-z0-9]", "", a.lower()) in squashed for a in ctx.aliases.get(str(bill.get("name")), []))


def _row_eligible(row: dict, bill: dict, ctx: Context, today: date, card: dict | None, taken: set[str]) -> bool:
    """The engine's hard checks that do not involve the amount: same payment
    account, a booked row inside the date window, nobody else's (another card's
    PAN tail, another bill's or card's payment, an earlier decision's, the
    user's own exclusion). Credits never reach here: only debits are loaded."""
    due = bill_due(bill)
    if due is None or str(row.get("account_id")) != str(bill.get("account_id")) or str(row.get("_id")) in taken:
        return False
    when = _day(row.get("date"))
    if when is None or not due - timedelta(days=WINDOW_BEFORE_DAYS) <= when <= today:
        return False
    return not (foreign_card_evidence(row, card, ctx.cards, own_rule_hit=_own_rule_hit(row, bill, ctx)) or _claimed_elsewhere(row, bill, ctx))


def _amount_ok(row: dict, bill: dict) -> bool:
    return abs(_row_amount(row) - abs(float(bill["amount"]))) <= _tolerance(bill) + EXACT_EPS


def _bill_card(bill: dict, ctx: Context) -> dict | None:
    return ctx.accounts.get(str(bill.get("card_dest_account_id"))) if is_statement_bill(bill) else None


def candidates_for(bill: dict, ctx: Context, today: date, *, excluded: set[str]) -> list[dict]:
    """The deterministic candidate rows for one bill: a booked GBP debit from
    its own account inside the window, within the amount tolerance, that is
    nobody else's. Closest amount first."""
    due = bill_due(bill)
    if due is None:
        return []
    card = _bill_card(bill, ctx)
    amount = abs(float(bill["amount"]))
    taken = ctx.used_by_other(bill_key(bill)) | excluded
    out = [r for r in ctx.rows if _row_eligible(r, bill, ctx, today, card, taken) and _amount_ok(r, bill)]
    out.sort(key=lambda r: (abs(_row_amount(r) - amount), abs(((_day(r.get("date")) or due) - due).days), str(r.get("_id"))))
    return out


def verify_pair(bill: dict, row: dict, ctx: Context, today: date, extra_taken: set[str] = frozenset()) -> bool:
    """Every hard check on one proposed pair. A pair that fails any of them is never applied."""
    excluded = {str(x) for x in (ctx.decisions.get(bill_key(bill)) or {}).get("excluded_txn_ids") or []}
    taken = ctx.used_by_other(bill_key(bill)) | excluded | set(extra_taken)
    return _row_eligible(row, bill, ctx, today, _bill_card(bill, ctx), taken) and _amount_ok(row, bill)


def pair_is_strong(bill: dict, row: dict, ctx: Context) -> bool:
    """False when the payment cannot be told apart from a sibling card's: a card
    bill whose issuer has another card on file and a payment carrying no number
    this card owns and no rule of the user's naming it. Such a pair is never
    applied on the model's word; the user is asked."""
    card = _bill_card(bill, ctx)
    if card is None:
        return True
    from app.services.card_repayment import _fragment_matches_card, _pan_fragments
    from app.services.card_statements import _other_issuer_cards
    if not _other_issuer_cards(card, ctx.accounts):
        return True
    return _own_rule_hit(row, bill, ctx) or any(_fragment_matches_card(f, card) for f in _pan_fragments(_row_text(row)))


def _tier12(bill: dict, cands: list[dict], ctx: Context) -> tuple[int, dict] | None:
    amount = abs(float(bill["amount"]))
    card = _bill_card(bill, ctx)
    exact = [r for r in cands if abs(_row_amount(r) - amount) <= EXACT_EPS and _payee_like(r, bill, card, ctx)]
    if len(exact) == 1:
        return 1, exact[0]
    aliased = [r for r in cands if _alias_hit(r, bill, ctx)]
    if len(aliased) == 1:
        return 1, aliased[0]
    near = [r for r in cands if abs(_row_amount(r) - amount) <= max(amount * TIER2_TOLERANCE, EXACT_EPS)]
    if len(near) == 1 and _payee_like(near[0], bill, card, ctx) and (card is not None or _related(near[0], bill, ctx)):
        return 2, near[0]
    return None


def resolve_deterministic(bills: list[dict], ctx: Context, today: date) -> tuple[dict[str, tuple[int, dict]], dict[str, list[dict]], set[str]]:
    """Tiers 1 and 2 for every bill at once, so one payment never settles two.

    Returns ({bill_key: (tier, row)}, {bill_key: remaining candidates}, contested
    row ids). A row two bills both want (at tier 1 or 2) is given to neither and
    removed from every candidate list, and the model never sees it."""
    cands: dict[str, list[dict]] = {}
    for b in bills:
        key = bill_key(b)
        excluded = set(str(x) for x in (ctx.decisions.get(key) or {}).get("excluded_txn_ids") or [])
        cands[key] = candidates_for(b, ctx, today, excluded=excluded)
    wants: dict[str, set[str]] = {}
    picks: dict[str, tuple[int, dict]] = {}
    for b in bills:
        key = bill_key(b)
        hit = _tier12(b, cands[key], ctx)
        if hit:
            picks[key] = hit
            wants.setdefault(str(hit[1].get("_id")), set()).add(key)
    contested = {rid for rid, keys in wants.items() if len(keys) > 1}
    resolved = {k: v for k, v in picks.items() if str(v[1].get("_id")) not in contested}
    taken = {str(v[1].get("_id")) for v in resolved.values()} | contested
    for key in cands:
        cands[key] = [r for r in cands[key] if str(r.get("_id")) not in taken or (key in resolved and r is resolved[key][1])]
    return resolved, cands, contested


# ── tier 3: the reconciliation pass (one model call per account) ──────────

def candidate_hash(cands: list[dict]) -> str:
    ids = sorted((str(r.get("_id")), _money(_row_amount(r))) for r in cands)
    return hashlib.sha1(json.dumps(ids).encode()).hexdigest()[:16]


def reconcile_hash(bills: list[dict], debits: list[dict]) -> str:
    """The candidate set of one account: its unmatched bills and its unmatched debits."""
    payload = {"bills": sorted((bill_key(b), _money(b["amount"]), (bill_due(b) or date.min).isoformat()) for b in bills),
               "debits": sorted((str(r.get("_id")), _money(_row_amount(r))) for r in debits)}
    return hashlib.sha1(json.dumps(payload).encode()).hexdigest()[:16]


def _mask(text: str) -> str:
    from app.services.card_statements import mask_long_digits
    return mask_long_digits(" ".join(str(text or "").split()))[:90]


def build_prompt(bills: list[dict], debits: list[dict]) -> str:
    """One prompt per account. Bills are b1.., payments p1..; card numbers are masked."""
    payload = {
        "unmatched_bills": [{"id": f"b{i + 1}", "name": str(b.get("display_name") or b.get("name") or "")[:80],
                             "amount": _money(b["amount"]), "due": (bill_due(b) or date.min).isoformat(),
                             "estimated_amount": is_statement_bill(b),
                             "kind": "card statement payment" if is_statement_bill(b) else "bill"} for i, b in enumerate(bills)],
        "recent_unmatched_payments": [{"id": f"p{i + 1}", "date": (_day(r.get("date")) or date.min).isoformat(),
                                       "amount": _money(_row_amount(r)), "description": _mask(_row_text(r))} for i, r in enumerate(debits)],
    }
    return (
        "These bills are due or overdue and none has been matched to a payment yet. The payments are recent debits "
        "from the SAME bank account that no bill has claimed. A payment's wording may differ from the bill's name, "
        "and card statement amounts are estimates.\n\n"
        "Propose pairs (one bill, one payment) where the payment is plausibly that bill's payment. Use each bill at "
        "most once and each payment at most once. Say how sure you are and give a one-line reason a person would "
        "accept, such as \"1,200.00 left on 10 Dec; the card bill was 1,200.00 due 9 Dec\". Do not pair a payment "
        "that looks like another card, another bill or an unrelated purchase. Propose nothing if unsure.\n\n"
        f"{json.dumps(payload, indent=2, ensure_ascii=False)}\n\n"
        'Reply with STRICT JSON only, no other text: {"pairs": [{"bill": "<bill id>", "payment": "<payment id>", '
        '"confidence": 0 to 1, "reason": "<one short plain sentence, no em dashes>"}]}'
    )


def parse_pairs(content: str, n_bills: int, n_payments: int) -> list[dict] | None:
    """The validated pairs, or None when the reply is unusable. Strict: one
    object with only a "pairs" list, every pair carrying exactly the four keys,
    ids only from the sets that were offered, a confidence from 0 to 1."""
    m = re.search(r"\{.*\}", str(content or ""), re.DOTALL)
    if not m:
        return None
    try:
        raw = json.loads(m.group(0))
    except ValueError:
        return None
    if not isinstance(raw, dict) or set(raw) != {"pairs"} or not isinstance(raw["pairs"], list) or len(raw["pairs"]) > MAX_BILLS:
        return None
    bills = {f"b{i + 1}": i for i in range(n_bills)}
    pays = {f"p{i + 1}": i for i in range(n_payments)}
    out = []
    for p in raw["pairs"]:
        if not isinstance(p, dict) or set(p) != {"bill", "payment", "confidence", "reason"}:
            return None
        conf = p["confidence"]
        if isinstance(conf, bool) or not isinstance(conf, (int, float)) or not 0.0 <= float(conf) <= 1.0:
            return None
        if not isinstance(p["bill"], str) or p["bill"] not in bills or not isinstance(p["payment"], str) or p["payment"] not in pays:
            return None
        reason = str(p["reason"] or "").replace("\u2014", ",").replace("\u2013", "-").strip()[:200]
        out.append({"bill": bills[p["bill"]], "payment": pays[p["payment"]], "confidence": float(conf), "reason": reason})
    return out


def allocate_pairs(verified: list[tuple[float, float, str, dict, str]]) -> list[tuple[float, float, str, dict, str]]:
    """One payment pays one bill and one bill takes one payment. Items are
    (confidence, amount gap, bill key, row, reason). The most confident then
    closest pair wins each payment or bill; a tie for the same payment or bill
    applies neither, because the model cannot tell them apart."""
    def rank(item):
        return (-item[0], round(item[1], 2))
    contested: set[int] = set()
    for pick in (lambda it: str(it[3].get("_id")), lambda it: it[2]):
        groups: dict[str, list[tuple[float, float, str, dict, str]]] = {}
        for it in verified:
            groups.setdefault(pick(it), []).append(it)
        for items in groups.values():
            items.sort(key=rank)
            if len(items) > 1 and rank(items[0]) == rank(items[1]):
                contested |= {id(it) for it in items if rank(it) == rank(items[0])}
    used_rows: set[str] = set()
    used_bills: set[str] = set()
    out = []
    for it in sorted((i for i in verified if id(i) not in contested), key=rank):
        rid = str(it[3].get("_id"))
        if rid in used_rows or it[2] in used_bills:
            continue
        used_rows.add(rid)
        used_bills.add(it[2])
        out.append(it)
    return out


async def _call_model(uid: str, prompt: str) -> str | None:
    """The one model call. Tests replace this."""
    async with httpx.AsyncClient(timeout=TIMEOUT_S) as client:
        r = await openrouter_chat(
            {"model": MODEL, "max_tokens": 900, "messages": [{"role": "user", "content": prompt}]},
            user_id=uid, pipeline="payment_check", client=client,
        )
    if r.status_code != 200:
        return None
    return r.json()["choices"][0]["message"]["content"].strip()


async def _reserve_call(uid: str, today: date) -> bool:
    """Take one of today's DAILY_CAP calls, or say the cap is reached."""
    cid = f"{uid}::cap::{today.isoformat()}"
    doc = await payment_checks_col.find_one({"_id": cid})
    if doc and int(doc.get("calls") or 0) >= DAILY_CAP:
        return False
    await payment_checks_col.update_one(
        {"_id": cid}, {"$inc": {"calls": 1}, "$set": {"user_id": uid, "kind": "cap", "day": today.isoformat()}}, upsert=True)
    return True


# ── storing, learning, undoing ────────────────────────────────────────────

def _decision_id(uid: str, key: str) -> str:
    return f"{uid}::d::{key}"


async def load_decisions(uid: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    async for d in payment_checks_col.find({"user_id": uid, "kind": "decision"}):
        out[str(d.get("bill_key"))] = d
    return out


async def load_aliases(uid: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    async for d in payment_checks_col.find({"user_id": uid, "kind": "alias"}):
        out[str(d.get("bill_name"))] = [str(t) for t in d.get("texts") or []]
    return out


def learn_text(row: dict, card: dict | None, ctx: Context) -> str | None:
    """The description form to teach the rule: the card's own number tail when
    the payment names it, otherwise the payment's own wording. None when that
    wording is too generic to be safe (a bare issuer name another card shares)."""
    from app.services.card_repayment import _fragment_matches_card, _pan_fragments
    text = _row_text(row)
    if card is not None:
        for f in _pan_fragments(text):
            if _fragment_matches_card(f, card):
                return f[-5:]
    # The wording without references: words only, so next month's reference
    # number does not stop it matching.
    words = [w for w in re.findall(r"[A-Za-z]{3,}", str(row.get("merchant_name") or "") or text) if w.lower() not in _STOP | {"ref", "ltd"}]
    cleaned = " ".join(words[:4])[:80]
    if len(re.sub(r"[^A-Za-z]", "", cleaned)) < 6:
        return None
    if card is not None:
        from app.services.card_statements import _other_issuer_cards
        bare = re.sub(r"[^a-z]", "", cleaned.lower())
        issuers = {re.sub(r"[^a-z]", "", p.lower()) for spec in CARD_ISSUERS.values() for p in spec["printed"]}
        if bare in issuers and _other_issuer_cards(card, ctx.accounts):
            return None
    return cleaned


def _collides(text: str, bill: dict, card: dict | None, ctx: Context) -> bool:
    """Would this text also catch a payment that belongs to another card or bill?"""
    from app.services.card_statements import _squash
    needle = _squash(text)
    for r in ctx.rows:
        if str(r.get("account_id")) != str(bill.get("account_id")) or needle not in _squash(_row_text(r)):
            continue
        if foreign_card_evidence(r, card, ctx.cards, own_rule_hit=_own_rule_hit(r, bill, ctx)) or _claimed_elsewhere(r, bill, ctx):
            return True
    return False


async def learn(uid: str, bill: dict, row: dict, ctx: Context) -> dict | None:
    """Teach the bill's match rule (statement bills) or alias (other bills) the
    payment's wording. Returns what was learned, for the undo, or None."""
    from app.services.card_statements import MATCH_FIELD, normalise_match_rule, row_matches_rule
    card = ctx.accounts.get(str(bill.get("card_dest_account_id"))) if is_statement_bill(bill) else None
    text = learn_text(row, card, ctx)
    if not text or _collides(text, bill, card, ctx):
        return None
    if card is not None:
        card_id = str(card["_id"])
        terms = next((t for t in ctx.terms if str(t.get("account_id")) == card_id), None)
        if terms is None:
            return None
        rule = normalise_match_rule(terms.get(MATCH_FIELD))
        if rule is None:
            new = {"kind": "contains", "text": text}
        else:
            if row_matches_rule(row, rule):
                return None
            also = [*(rule.get("also") or [])]
            if text in also or len(also) >= _ALSO_MAX:
                return None
            new = {**rule, "also": [*also, text]}
        await card_terms_col.update_one({"user_id": uid, "account_id": card_id}, {"$set": {MATCH_FIELD: new}})
        terms[MATCH_FIELD] = new
        return {"kind": "rule", "card_id": card_id, "text": text, "had_rule": rule is not None}
    name = str(bill.get("name"))
    known = ctx.aliases.get(name, [])
    if text in known or len(known) >= _ALSO_MAX:
        return None
    await payment_checks_col.update_one(
        {"_id": f"{uid}::alias::{name}"},
        {"$set": {"user_id": uid, "kind": "alias", "bill_name": name}, "$addToSet": {"texts": text}}, upsert=True)
    ctx.aliases[name] = [*known, text]
    return {"kind": "alias", "bill_name": name, "text": text}


async def _unlearn(uid: str, learned: dict | None) -> None:
    from app.services.card_statements import MATCH_FIELD, normalise_match_rule
    if not learned:
        return
    if learned.get("kind") == "rule":
        card_id = str(learned["card_id"])
        doc = await card_terms_col.find_one({"user_id": uid, "account_id": card_id}) or {}
        rule = normalise_match_rule(doc.get(MATCH_FIELD))
        if rule is None:
            return
        if not learned.get("had_rule") and rule.get("kind") == "contains" and rule.get("text") == learned["text"] and not rule.get("also"):
            await card_terms_col.update_one({"user_id": uid, "account_id": card_id}, {"$set": {MATCH_FIELD: None}})
        else:
            also = [t for t in rule.get("also") or [] if t != learned["text"]]
            new = {k: v for k, v in rule.items() if k != "also"}
            if also:
                new["also"] = also
            await card_terms_col.update_one({"user_id": uid, "account_id": card_id}, {"$set": {MATCH_FIELD: new}})
    elif learned.get("kind") == "alias":
        await payment_checks_col.update_one(
            {"_id": f"{uid}::alias::{learned['bill_name']}"}, {"$pull": {"texts": learned["text"]}})


def _claim_id(uid: str, txn_id: str) -> str:
    return f"{uid}::claim::{txn_id}"


async def _claim_payment(uid: str, txn_id: str, key: str) -> bool:
    """Compare-and-set at the filter level: the claim's _id is unique, so the
    insert succeeds for exactly one bill. The same bill claiming again is fine."""
    try:
        await payment_checks_col.insert_one({"_id": _claim_id(uid, txn_id), "user_id": uid, "kind": "claim", "txn_id": txn_id, "claimed_by": key})
        return True
    except DuplicateKeyError:
        doc = await payment_checks_col.find_one({"_id": _claim_id(uid, txn_id)})
        return bool(doc and doc.get("claimed_by") == key)


async def _release_claim(uid: str, txn_id: str, key: str) -> None:
    await payment_checks_col.delete_one({"_id": _claim_id(uid, txn_id), "user_id": uid, "claimed_by": key})


async def _store_decision(uid: str, bill: dict, *, verdict: str, tier: int | None, row: dict | None, reason: str,
                          cand_hash: str, prior: dict | None, ctx: Context, learned: dict | None = None,
                          cand_ids: list[str] | None = None, confidence: float | None = None) -> bool:
    """Store one decision. A paid decision first CLAIMS its payment (a unique
    document per payment, so two bills can never both take it, even concurrently);
    False when another bill already holds the claim and nothing is stored."""
    key = bill_key(bill)
    if verdict == "paid" and row is not None:
        if not await _claim_payment(uid, str(row.get("_id")), key):
            logger.info("payment_check uid=%s bill=%s payment already claimed by another bill", mask_email(uid), key)
            return False
        old = (prior or {}).get("txn_id")
        if old and str(old) != str(row.get("_id")):
            await _release_claim(uid, str(old), key)
    account = ctx.accounts.get(str(bill.get("account_id"))) or {}
    from app.services.account_names import display_account_name
    doc = {
        "user_id": uid, "kind": "decision", "bill_key": key, "bill_name": bill.get("name"),
        "bill_amount": _money(bill["amount"]), "due": (bill_due(bill) or date.min).isoformat(),
        "account_id": str(bill.get("account_id")), "verdict": verdict, "tier": tier, "reason": reason[:200],
        "cand_hash": cand_hash, "cand_ids": cand_ids, "excluded_txn_ids": list((prior or {}).get("excluded_txn_ids") or []),
        "decided_at": datetime.now(timezone.utc),  # naive-ok: persisted UTC instant, not a calendar day
        "txn_id": str(row.get("_id")) if row is not None else None,
        "paid_amount": _money(_row_amount(row)) if row is not None else None,
        "paid_date": (_day(row.get("date")) or date.min).isoformat() if row is not None else None,
        "paid_account_name": display_account_name(account.get("nickname") or account.get("name") or "Account") if row is not None else None,
        "learned": learned, "confidence": confidence,
        # What the user's yes needs to rebuild this bill: nothing else is trusted from the request.
        "bill_ref": {k: bill.get(k) for k in ("name", "display_name", "account_id", "card_dest_account_id", "is_card_repayment",
                                                "kind", "category", "amount", "expected_date", "original_date", "occurrence_id", "planned_id", "planned")},
    }
    await payment_checks_col.update_one({"_id": _decision_id(uid, key)}, {"$set": doc}, upsert=True)
    ctx.decisions[key] = {**(prior or {}), **doc}
    logger.info("payment_check uid=%s bill=%s tier=%s verdict=%s reason=%s", mask_email(uid), key, tier, verdict, reason[:120])
    return True


# ── the sync-time run ─────────────────────────────────────────────────────

async def _load_context(uid: str, bills: list[dict], today: date) -> Context:
    accounts = {str(a["_id"]): a async for a in accounts_col.find({"user_id": uid})}
    ids = list({str(b.get("account_id")) for b in bills})
    earliest = min((bill_due(b) or today for b in bills), default=today) - timedelta(days=WINDOW_BEFORE_DAYS + 1)
    cutoff = datetime.combine(earliest, datetime.min.time(), tzinfo=timezone.utc)
    from app.services.card_statements import is_settled_payment
    rows = [r async for r in transactions_col.find(
        {"user_id": uid, "account_id": {"$in": ids}, "date": {"$gte": cutoff}, "transaction_type": "debit"})
        if is_settled_payment(r) and not r.get("duplicate_of")]
    terms = [t async for t in card_terms_col.find({"user_id": uid})]
    doc = await cashflow_cache_col.find_one({"_id": uid}) or {}
    return Context(accounts, rows, terms, list(doc.get("recurring_spend") or []), await load_decisions(uid),
                   await load_aliases(uid), {str(b.get("name")) for b in bills})


def _excluded_for(ctx: Context, bill: dict) -> set[str]:
    return {str(x) for x in (ctx.decisions.get(bill_key(bill)) or {}).get("excluded_txn_ids") or []}


def _check_candidate_rows(ctx: Context, group: list[dict], today: date, taken: set[str]) -> list[dict]:
    """The recent unmatched debits the model may see for one account: every booked
    debit inside some bill's window that is nobody's by the engine's own tests,
    closest to a bill's amount first, then most recent, capped."""
    out = [r for r in ctx.rows if any(
        _row_eligible(r, b, ctx, today, _bill_card(b, ctx), ctx.used_by_other(bill_key(b)) | _excluded_for(ctx, b) | taken) for b in group)]

    def gap(r):
        return min(abs(_row_amount(r) - abs(float(b["amount"]))) for b in group)
    out.sort(key=lambda r: (round(gap(r), 2), -(_day(r.get("date")) or date.min).toordinal(), str(r.get("_id"))))
    return out[:MAX_DEBITS]


def _pending_check_rows(ctx: Context, key: str) -> set[str]:
    """Payments another bill's open "Check this" is waiting on."""
    return {str(d.get("txn_id")) for k, d in ctx.decisions.items() if k != key and d.get("verdict") == "check" and d.get("txn_id")}


async def _reconcile_account(uid: str, account_id: str, group: list[dict], ctx: Context, today: date,
                             taken_rows: set[str], summary: dict, allow_model: bool) -> None:
    debits = _check_candidate_rows(ctx, group, today, taken_rows)
    # Nothing to ask unless some bill has a payment that could pass every hard check.
    if not any(str(r.get("_id")) not in taken_rows for b in group for r in candidates_for(b, ctx, today, excluded=_excluded_for(ctx, b))):
        return
    if not debits:
        return
    digest = reconcile_hash(group, debits)
    recon_id = f"{uid}::recon::{account_id}"
    prior = await payment_checks_col.find_one({"_id": recon_id})
    bills_sig = sorted(f"{bill_key(b)}|{_money(b['amount'])}" for b in group)
    debit_ids = sorted(str(r.get("_id")) for r in debits)
    if prior and (prior.get("cand_hash") == digest or (
            prior.get("bills_sig") == bills_sig and set(debit_ids) <= set(prior.get("debit_ids") or []))):
        return  # cached: no new bill or payment since the last ask (a payment falling away is not new)
    if not recurring_judge.model_calls_allowed():
        # E18: the API process never calls the model; the worker's recompute does.
        recurring_judge.note_model_work_pending(uid)
        summary["owed"] = True
        return
    if not allow_model or not OPENROUTER_API_KEY:
        return
    if not await _reserve_call(uid, today):
        logger.info("payment_check uid=%s account=%s skipped: daily cap of %d reached", mask_email(uid), account_id, DAILY_CAP)
        return
    summary["model_calls"] += 1
    try:
        content = await _call_model(uid, build_prompt(group, debits))
    except Exception as e:  # a failed call is no change, and is asked again next time
        logger.info("payment_check uid=%s account=%s model call failed: %s", mask_email(uid), account_id, e)
        return
    pairs = parse_pairs(content, len(group), len(debits)) if content else None
    # A reply the model gave but we cannot use is cached too: the same set would only get the same answer.
    await payment_checks_col.update_one(
        {"_id": recon_id}, {"$set": {"user_id": uid, "kind": "recon", "account_id": account_id, "cand_hash": digest, "bills_sig": bills_sig, "debit_ids": debit_ids,
                                     "day": today.isoformat(), "usable": pairs is not None}}, upsert=True)
    if not pairs:
        logger.info("payment_check uid=%s account=%s no usable pair from the model", mask_email(uid), account_id)
        return
    verified = []
    for p in pairs:
        bill, row = group[p["bill"]], debits[p["payment"]]
        key = bill_key(bill)
        if p["confidence"] < CHECK_MIN_CONFIDENCE:
            continue
        if not verify_pair(bill, row, ctx, today, taken_rows | _pending_check_rows(ctx, key)):
            logger.info("payment_check uid=%s bill=%s pair refused by the hard checks", mask_email(uid), key)
            continue
        verified.append((p["confidence"], abs(_row_amount(row) - abs(float(bill["amount"]))), key, row, p["reason"]))
    by_key = {bill_key(b): b for b in group}
    for conf, _gap, key, row, reason in allocate_pairs(verified):
        bill = by_key[key]
        prior_decision = ctx.decisions.get(key)
        digest_row = candidate_hash([row])
        if conf >= MIN_CONFIDENCE and pair_is_strong(bill, row, ctx):
            if await _store_decision(uid, bill, verdict="paid", tier=3, row=row, reason=reason or "model match", cand_hash=digest_row,
                                     prior=prior_decision, ctx=ctx, cand_ids=[str(row.get("_id"))], confidence=conf):
                learned = await learn(uid, bill, row, ctx)
                await payment_checks_col.update_one({"_id": _decision_id(uid, key)}, {"$set": {"learned": learned}})
                ctx.decisions[key]["learned"] = learned
                taken_rows.add(str(row.get("_id")))
                summary["paid"] += 1
        else:
            # Plausible, or a payment we cannot tell from a sibling card's: ask, change nothing.
            await _store_decision(uid, bill, verdict="check", tier=3, row=row, reason=reason or "possible match", cand_hash=digest_row,
                                  prior=prior_decision, ctx=ctx, cand_ids=[str(row.get("_id"))], confidence=conf)
            summary["check"] += 1


async def check_bills(uid: str, bills: list[dict], today: date | None = None, *, allow_model: bool = True) -> dict:
    """Run the tiers over the checkable bills and store each decision.
    Returns counts. Never raises into the caller."""
    today = today or timeutil.user_today()
    summary = {"paid": 0, "check": 0, "model_calls": 0, "checked": 0, "owed": False}
    due_bills = [b for b in bills if is_checkable(b, today)]
    if not due_bills:
        return summary
    ctx = await _load_context(uid, due_bills, today)
    summary["checked"] = len(due_bills)
    resolved, _cands, contested = resolve_deterministic(due_bills, ctx, today)
    by_key = {bill_key(b): b for b in due_bills}
    for key, (tier, row) in resolved.items():
        bill = by_key[key]
        if not await _store_decision(uid, bill, verdict="paid", tier=tier, row=row, cand_hash=candidate_hash([row]),
                                     reason=("exact amount" if tier == 1 else "one payment within 1%"), prior=ctx.decisions.get(key),
                                     ctx=ctx, cand_ids=[str(row.get("_id"))]):
            continue
        learned = await learn(uid, bill, row, ctx)
        await payment_checks_col.update_one({"_id": _decision_id(uid, key)}, {"$set": {"learned": learned}})
        ctx.decisions[key]["learned"] = learned
        summary["paid"] += 1
    # Tier 3: ONE model call per account that still has an unmatched bill.
    taken_rows = {str(v[1].get("_id")) for v in resolved.values()} | contested
    by_account: dict[str, list[dict]] = {}
    for key, bill in by_key.items():
        if key not in resolved:
            by_account.setdefault(str(bill.get("account_id")), []).append(bill)
    for account_id, group in by_account.items():
        await _reconcile_account(uid, account_id, group[:MAX_BILLS], ctx, today, taken_rows, summary, allow_model)
    return summary


async def run_for_user(uid: str, *, today: date | None = None, allow_model: bool = True) -> dict:
    """The sync-time step: build the user's bills from the stored forecast, check
    the unmatched due ones, and refresh the response caches if anything was
    decided. Never raises."""
    summary = {"paid": 0, "check": 0, "model_calls": 0, "checked": 0, "owed": False}
    try:
        from app.routers.analytics import _build_cashflow_response
        cached = await cashflow_cache_col.find_one({"_id": uid})
        if not cached:
            return summary
        resp = await _build_cashflow_response(cached, uid=uid)
        summary = await check_bills(uid, list(resp.get("upcoming_bills") or []), today, allow_model=allow_model)
        if summary["paid"] or summary["check"]:
            await response_cache.ainvalidate(uid)
    except Exception:
        logger.exception("payment check failed for %s; continuing", mask_email(uid))
    return summary


# ── the read path used by the cashflow build ──────────────────────────────

async def apply_payment_check(uid: str, bills: list[dict], bill_occ_dates: list, today: date | None = None):
    """Split `bills` into (kept, paid) from STORED decisions only. A paid bill
    leaves every walk, shortfall and cover move (it is no longer in the one list
    they read) and is shown as "Looks paid". No model call, no scan of transactions."""
    decisions = {}
    asks = {}
    async for d in payment_checks_col.find({"user_id": uid, "kind": "decision", "verdict": {"$in": ["paid", "check"]}}):
        (decisions if d.get("verdict") == "paid" else asks)[str(d.get("bill_key"))] = d
    if not decisions and not asks:
        return bills, []
    kept, paid = [], []
    for b in bills:
        key = bill_key(b)
        d = decisions.get(key)
        if d is None or b.get("looks_paid") or b.get("is_credit_card"):
            ask = asks.get(key)
            if ask is not None and not b.get("looks_paid") and not b.get("is_credit_card"):
                # "Check this": the bill stays due and every figure is unchanged until the user answers.
                kept.append({**b, "payment_suggestion": {
                    "bill_key": ask["bill_key"], "amount": ask.get("paid_amount"), "date": ask.get("paid_date"),
                    "account_name": ask.get("paid_account_name"), "reason": ask.get("reason")}})
            else:
                kept.append(b)
            continue
        paid.append({**b, "looks_paid": True, "payment_check": {
            "bill_key": d["bill_key"], "tier": d.get("tier"), "amount": d.get("paid_amount"),
            "date": d.get("paid_date"), "account_name": d.get("paid_account_name"), "reason": d.get("reason"),
        }})
        if not b.get("planned") and b.get("expected_date"):
            bill_occ_dates.append((date.fromisoformat(b["expected_date"]), -b["amount"]))
    return kept, paid


async def _live_bills(uid: str) -> list[dict]:
    """The upcoming bills as the forecast builds them right now (tests replace this)."""
    try:
        from app.routers.analytics import _build_cashflow_response
        cached = await cashflow_cache_col.find_one({"_id": uid})
        if cached:
            return list((await _build_cashflow_response(cached, uid=uid)).get("upcoming_bills") or [])
    except Exception:
        logger.exception("payment_check could not load the live bills for %s", mask_email(uid))
    return []


async def _close_check(uid: str, doc: dict) -> None:
    """The check no longer holds (the payment or the bill changed): close it. No figure changes."""
    await payment_checks_col.update_one(
        {"_id": doc["_id"], "verdict": "check"},
        {"$set": {"verdict": "stale", "txn_id": None, "reason": "no longer applies", "decided_at": datetime.now(timezone.utc)}})  # naive-ok: persisted UTC instant
    await response_cache.ainvalidate(uid)


async def answer_check(uid: str, key: str, yes: bool, today: date | None = None) -> str:
    """The user's one-tap answer to "Check this". Yes: the payment counts as this
    bill's (it leaves every walk, like any Looks paid) and the rule or alias learns
    its wording. No: the payment is excluded for this bill for good. Only the
    caller's own open check, and only a payment of theirs on the bill's own account,
    ever counts. Returns "ok", "stale" (a yes that fails any hard check against the LIVE bill
    and payment, or loses the claim race: the check is closed and nothing changes) or "missing"."""
    doc = await payment_checks_col.find_one({"_id": _decision_id(uid, key), "user_id": uid})
    if not doc or doc.get("verdict") != "check" or not doc.get("txn_id"):
        return "missing"
    excluded = list(doc.get("excluded_txn_ids") or [])
    if not yes:
        if doc["txn_id"] not in excluded:
            excluded.append(doc["txn_id"])
        await payment_checks_col.update_one(
            {"_id": doc["_id"]},
            {"$set": {"verdict": "rejected", "excluded_txn_ids": excluded, "txn_id": None, "reason": "Not this one",
                      "decided_at": datetime.now(timezone.utc)}})  # naive-ok: persisted UTC instant
        logger.info("payment_check uid=%s bill=%s check answered no", mask_email(uid), key)
        await response_cache.ainvalidate(uid)
        return "ok"
    today = today or timeutil.user_today()
    # The LIVE bill, as the forecast builds it now (it may have been edited since the check was raised).
    bill = next((b for b in await _live_bills(uid) if bill_key(b) == key), None)
    row = None
    if bill is not None:
        ctx = await _load_context(uid, [bill], today)
        ctx.decisions = await load_decisions(uid)
        row = next((r for r in ctx.rows if str(r.get("_id")) == str(doc["txn_id"])), None)
    # Every hard check again, on the live bill and the live row: same account, amount, date window,
    # another card's number, claimed elsewhere, and used once (tier 1/2 and other yeses are paid decisions).
    if bill is None or row is None or not verify_pair(bill, row, ctx, today):
        await _close_check(uid, doc)
        return "stale"
    learned = await learn(uid, bill, row, ctx)
    if not await _store_decision(uid, bill, verdict="paid", tier=3, row=row, reason="You confirmed this payment", cand_hash=doc.get("cand_hash") or "",
                                 prior=ctx.decisions.get(key), ctx=ctx, learned=learned, cand_ids=doc.get("cand_ids"), confidence=1.0):
        await _unlearn(uid, learned)
        await _close_check(uid, doc)
        return "stale"
    logger.info("payment_check uid=%s bill=%s check answered yes", mask_email(uid), key)
    await response_cache.ainvalidate(uid)
    return "ok"


async def not_this_one(uid: str, key: str) -> bool:
    """The user's "Not this one": the payment is excluded for this bill for good,
    anything it taught the rule or alias is undone, and the bill counts again.
    False when there is no such paid decision."""
    doc = await payment_checks_col.find_one({"_id": _decision_id(uid, key), "user_id": uid})
    if not doc or doc.get("verdict") != "paid":
        return False
    excluded = list(doc.get("excluded_txn_ids") or [])
    if doc.get("txn_id") and doc["txn_id"] not in excluded:
        excluded.append(doc["txn_id"])
    await _unlearn(uid, doc.get("learned"))
    if doc.get("txn_id"):
        await _release_claim(uid, str(doc["txn_id"]), key)
    await payment_checks_col.update_one(
        {"_id": doc["_id"]},
        {"$set": {"verdict": "rejected", "excluded_txn_ids": excluded, "learned": None, "txn_id": None,
                  "reason": "Not this one", "decided_at": datetime.now(timezone.utc)}})  # naive-ok: persisted UTC instant
    logger.info("payment_check uid=%s bill=%s rejected by the user", mask_email(uid), key)
    await response_cache.ainvalidate(uid)
    return True
